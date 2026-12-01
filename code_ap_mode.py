"""
ROV Battery Monitor - WiFi AP Mode

Triggered by magnet, creates a WiFi Access Point that serves sensor data:
- Temperature, Pressure, Humidity (from BME280)
- Battery Voltage (from voltage divider)
- Current reading (from ACS770 current sensor)

Only activates the AP when the Pi is NOT drawing current (current sensor below threshold).

Hardware:
- ESP32-S2 running CircuitPython
- BME280 Environmental Sensor on I2C (0x77)
- ACS770KCB-150U Current Sensor: analog input (1k/2k voltage divider)
- 160kohm/40.2kohm voltage divider for battery voltage
- Reed switch on D12 for magnet wake trigger

Behavior:
1. Deep sleep until magnet detected
2. Wake on magnet trigger
3. Check if Pi is drawing current (current sensor)
4. If Pi is idle: start WiFi AP, serve webpage for 120 seconds
5. If Pi is active: skip AP, return to sleep
6. Repeat

Copyright (c) 2025
Created by Christopher Holm
holmch@oregonstate.edu

License: GNU General Public License v3.0
"""

import time
import board
import digitalio
import analogio
import alarm
import gc
import json
import wifi
import socketpool
import os

try:
    from adafruit_bme280 import basic as adafruit_bme280
    _bme_available = True
except ImportError:
    _bme_available = False
    print("WARNING: BME280 library not found")

def log(msg):
    """Timestamped serial print for debugging."""
    print(f"[{time.monotonic():8.1f}] {msg}")

log("=== code_ap_mode.py starting ===")
log(f"wake_alarm = {alarm.wake_alarm}")

# ============================================================================
# CONFIGURATION
# ============================================================================

# WiFi AP Configuration
AP_SSID = "ROV-Battery"
AP_PASSWORD = "sensor123"  # Change this!
AP_TIMEOUT_SECONDS = 120   # How long to keep AP active

# Current Sensor Configuration
# ACS770 output: 2.5V at 0A, 1 mV per A. With 1k/2k divider, we read half.
# So: 1.25V at 0A, 0.5mV per A
CURRENT_SENSOR_PIN = board.A0
CURRENT_THRESHOLD_MA = 100  # Only activate AP if current < 100mA
CURRENT_SAMPLE_COUNT = 10
CURRENT_SAMPLE_DELAY_MS = 50

# Battery Voltage Configuration
# 160kohm/40.2kohm divider: Vout = Vin * (40.2 / (160 + 40.2)) = Vin * 0.201
# Max battery: 20V, Vout at max = 20 * 0.201 = 4.02V (safe for 3.3V ADC)
BATTERY_VOLTAGE_PIN = board.A1
BATTERY_DIVIDER_RATIO = (160 + 40.2) / 40.2  # 4.978

# Reed Switch Configuration
REED_PIN = board.D12
REED_ACTIVE_HIGH = True
DEBOUNCE_MS = 50

# ============================================================================
# HARDWARE SETUP
# ============================================================================

# Current sensor (analog)
current_sensor = None
try:
    current_sensor = analogio.AnalogIn(CURRENT_SENSOR_PIN)
    log("Current sensor initialized")
except Exception as e:
    log(f"Current sensor init FAILED: {e}")

# Battery voltage sensor (analog)
battery_sensor = None
try:
    battery_sensor = analogio.AnalogIn(BATTERY_VOLTAGE_PIN)
    log("Battery voltage sensor initialized")
except Exception as e:
    log(f"Battery voltage sensor init FAILED: {e}")

# Reed switch (digital)
reed = None
try:
    reed = digitalio.DigitalInOut(REED_PIN)
    reed.direction = digitalio.Direction.INPUT
    reed.pull = digitalio.Pull.DOWN if REED_ACTIVE_HIGH else digitalio.Pull.UP
    log("Reed switch initialized on D12")
except Exception as e:
    log(f"Reed switch init FAILED: {e}")

# BME280 Sensor
bme280 = None
i2c = None
if _bme_available:
    try:
        i2c = board.I2C()
        bme280 = adafruit_bme280.Adafruit_BME280_I2C(i2c)
        bme280.sea_level_pressure = 1013.25
        log("BME280 sensor initialized")
    except Exception as e:
        log(f"BME280 init FAILED: {e}")

# ============================================================================
# SENSOR READING FUNCTIONS
# ============================================================================

def read_current_ma():
    """
    Read current sensor in milliamps.
    Returns None if sensor unavailable.
    """
    if current_sensor is None:
        return None
    
    try:
        # Take multiple samples and average
        samples = []
        for _ in range(CURRENT_SAMPLE_COUNT):
            # ADC value 0-65535, converts to 0-3.3V
            voltage = (current_sensor.value / 65535.0) * 3.3
            samples.append(voltage)
            time.sleep(CURRENT_SAMPLE_DELAY_MS / 1000.0)
        
        avg_voltage = sum(samples) / len(samples)
        
        # ACS770 with 1k/2k divider:
        # Vout = 1.25V at 0A, 0.5mV per A
        # So: I(A) = (Vout - 1.25) / 0.0005
        offset_voltage = 1.25
        sensitivity_v_per_a = 0.0005
        
        current_a = (avg_voltage - offset_voltage) / sensitivity_v_per_a
        current_ma = current_a * 1000.0
        
        # Clamp to 0 if below noise floor
        if current_ma < 0:
            current_ma = 0
        
        return current_ma
    except Exception as e:
        log(f"Current sensor read error: {e}")
        return None

def read_battery_voltage():
    """
    Read battery voltage.
    Returns None if sensor unavailable.
    """
    if battery_sensor is None:
        return None
    
    try:
        # ADC value 0-65535, converts to 0-3.3V
        adc_voltage = (battery_sensor.value / 65535.0) * 3.3
        
        # Apply voltage divider ratio to get actual battery voltage
        battery_voltage = adc_voltage * BATTERY_DIVIDER_RATIO
        
        return battery_voltage
    except Exception as e:
        log(f"Battery voltage read error: {e}")
        return None

def read_bme280():
    """
    Read BME280 sensor data.
    Returns dict with temp, humidity, pressure, or None if unavailable.
    """
    if bme280 is None:
        return None
    
    try:
        return {
            "temperature_c": bme280.temperature,
            "humidity_percent": bme280.humidity,
            "pressure_hpa": bme280.pressure,
        }
    except Exception as e:
        log(f"BME280 read error: {e}")
        return None

def get_all_sensor_data():
    """Read all sensor data and return as dict."""
    data = {
        "timestamp": time.monotonic(),
        "battery_voltage_v": read_battery_voltage(),
        "current_ma": read_current_ma(),
    }
    
    bme_data = read_bme280()
    if bme_data:
        data.update(bme_data)
    
    return data

# ============================================================================
# WiFi AP FUNCTIONS
# ============================================================================

def start_wifi_ap():
    """
    Start WiFi AP.
    Returns True if successful, False otherwise.
    """
    try:
        log(f"Starting WiFi AP: SSID='{AP_SSID}'")
        wifi.radio.start_ap(
            ssid=AP_SSID,
            password=AP_PASSWORD,
            channel=6,  # 2.4GHz channel 6 (less interference)
        )
        log("WiFi AP started successfully")
        log(f"  SSID: {AP_SSID}")
        log(f"  IP: {wifi.radio.ipv4_address_ap}")
        return True
    except Exception as e:
        log(f"Failed to start WiFi AP: {e}")
        return False

def stop_wifi_ap():
    """Stop WiFi AP."""
    try:
        wifi.radio.stop_ap()
        log("WiFi AP stopped")
    except Exception as e:
        log(f"Failed to stop WiFi AP: {e}")

def generate_html_page(sensor_data):
    """
    Generate HTML webpage with sensor data and auto-refresh.
    """
    # Extract sensor data with defaults for missing values
    battery_v = sensor_data.get("battery_voltage_v", "N/A")
    current_ma = sensor_data.get("current_ma", "N/A")
    temp_c = sensor_data.get("temperature_c", "N/A")
    humidity = sensor_data.get("humidity_percent", "N/A")
    pressure = sensor_data.get("pressure_hpa", "N/A")
    
    # Format numbers nicely
    if isinstance(battery_v, (int, float)):
        battery_v = f"{battery_v:.2f} V"
    if isinstance(current_ma, (int, float)):
        current_ma = f"{current_ma:.1f} mA"
    if isinstance(temp_c, (int, float)):
        temp_c = f"{temp_c:.1f} °C"
    if isinstance(humidity, (int, float)):
        humidity = f"{humidity:.1f} %"
    if isinstance(pressure, (int, float)):
        pressure = f"{pressure:.1f} hPa"
    
    html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta http-equiv="refresh" content="5">
    <title>ROV Battery Monitor</title>
    <style>
        body {{
            font-family: Arial, sans-serif;
            max-width: 600px;
            margin: 20px auto;
            padding: 20px;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: #333;
        }}
        .container {{
            background: white;
            border-radius: 10px;
            padding: 20px;
            box-shadow: 0 4px 6px rgba(0,0,0,0.1);
        }}
        h1 {{
            color: #667eea;
            text-align: center;
            margin-top: 0;
        }}
        .sensor-grid {{
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 15px;
            margin-top: 20px;
        }}
        .sensor-box {{
            background: #f5f5f5;
            border-left: 4px solid #667eea;
            padding: 15px;
            border-radius: 5px;
        }}
        .sensor-label {{
            font-size: 12px;
            color: #666;
            text-transform: uppercase;
            letter-spacing: 1px;
            margin-bottom: 5px;
        }}
        .sensor-value {{
            font-size: 24px;
            font-weight: bold;
            color: #333;
        }}
        .last-update {{
            text-align: center;
            color: #999;
            font-size: 12px;
            margin-top: 20px;
        }}
        .critical {{
            border-left-color: #ff6b6b;
        }}
        .critical .sensor-value {{
            color: #ff6b6b;
        }}
        .warning {{
            border-left-color: #ffa500;
        }}
    </style>
</head>
<body>
    <div class="container">
        <h1>🔋 ROV Battery Monitor</h1>
        
        <div class="sensor-grid">
            <div class="sensor-box">
                <div class="sensor-label">Battery Voltage</div>
                <div class="sensor-value">{battery_v}</div>
            </div>
            
            <div class="sensor-box">
                <div class="sensor-label">Current Draw</div>
                <div class="sensor-value">{current_ma}</div>
            </div>
            
            <div class="sensor-box">
                <div class="sensor-label">Temperature</div>
                <div class="sensor-value">{temp_c}</div>
            </div>
            
            <div class="sensor-box">
                <div class="sensor-label">Humidity</div>
                <div class="sensor-value">{humidity}</div>
            </div>
            
            <div class="sensor-box" style="grid-column: 1 / -1;">
                <div class="sensor-label">Pressure</div>
                <div class="sensor-value">{pressure}</div>
            </div>
        </div>
        
        <div class="last-update">
            Page auto-refreshes every 5 seconds
        </div>
    </div>
</body>
</html>"""
    
    return html

def run_web_server(timeout_seconds):
    """
    Run a simple HTTP server for the specified duration.
    Returns after timeout or if error occurs.
    """
    start_time = time.monotonic()
    
    try:
        # Create socket pool
        pool = socketpool.SocketPool(wifi.radio)
        
        # Create a socket
        server_socket = pool.socket(pool.AF_INET, pool.SOCK_STREAM)
        server_socket.setsockopt(0, 4, 1)  # SO_REUSEADDR
        server_socket.bind(("", 80))
        server_socket.listen(5)
        server_socket.settimeout(1.0)
        
        log(f"Web server listening on http://{wifi.radio.ipv4_address_ap}:80/")
        
        while (time.monotonic() - start_time) < timeout_seconds:
            try:
                # Accept connection with timeout
                client_socket, addr = server_socket.accept()
                log(f"Connection from {addr}")
                
                # Read request
                request = client_socket.recv(1024).decode("utf-8", errors="ignore")
                log(f"Request:\n{request[:200]}...")
                
                # Prepare response
                sensor_data = get_all_sensor_data()
                html = generate_html_page(sensor_data)
                
                response = f"""HTTP/1.1 200 OK
Content-Type: text/html; charset=UTF-8
Content-Length: {len(html)}
Connection: close

{html}"""
                
                # Send response
                client_socket.sendall(response.encode("utf-8"))
                client_socket.close()
                log("Response sent")
                
            except TimeoutError:
                # No connection, that's ok
                pass
            except Exception as e:
                log(f"Error handling connection: {e}")
            
            # Allow garbage collection
            gc.collect()
            time.sleep(0.1)
        
        server_socket.close()
        log("Web server stopped")
        return True
        
    except Exception as e:
        log(f"Web server error: {e}")
        return False

# ============================================================================
# MAIN LOGIC
# ============================================================================

def is_pi_drawing_current():
    """
    Check if Pi is drawing significant current.
    Returns True if current > CURRENT_THRESHOLD_MA.
    """
    current_ma = read_current_ma()
    if current_ma is None:
        log("WARNING: Could not read current sensor, assuming Pi is idle")
        return False
    
    is_drawing = current_ma > CURRENT_THRESHOLD_MA
    log(f"Current: {current_ma:.1f} mA (threshold: {CURRENT_THRESHOLD_MA} mA) - Pi {'drawing' if is_drawing else 'idle'}")
    
    return is_drawing

def wait_for_magnet_wake():
    """
    Wait for magnet to trigger reed switch (debounced).
    Returns when magnet is detected.
    """
    if reed is None:
        log("WARNING: Reed switch not available!")
        time.sleep(5)
        return
    
    log("Waiting for magnet trigger...")
    last_raw = reed.value
    last_change = time.monotonic()
    
    while True:
        now = time.monotonic()
        current_raw = reed.value
        
        # Detect state change
        if current_raw != last_raw:
            last_raw = current_raw
            last_change = now
        
        # Check if stable for debounce period
        if (now - last_change) * 1000.0 >= DEBOUNCE_MS:
            is_active = current_raw if REED_ACTIVE_HIGH else (not current_raw)
            if is_active:
                log("✓ Magnet detected (debounced)")
                return
        
        time.sleep(0.05)

def go_to_deep_sleep(duration_seconds=600):
    """
    Enter deep sleep for the specified duration.
    """
    log(f"Entering deep sleep for {duration_seconds} seconds...")
    
    # Clean up
    if reed:
        reed.deinit()
    if current_sensor:
        current_sensor.deinit()
    if battery_sensor:
        battery_sensor.deinit()
    if i2c:
        i2c.deinit()
    
    time.sleep(0.5)
    gc.collect()
    
    # Set alarm and sleep
    time_alarm = alarm.time.TimeAlarm(monotonic_time=time.monotonic() + duration_seconds)
    alarm.exit_and_deep_sleep_until_alarms(time_alarm)

# ============================================================================
# MAIN LOOP
# ============================================================================

def main():
    """Main application loop."""
    
    # Check wake cause
    wake_alarm = alarm.wake_alarm
    if isinstance(wake_alarm, alarm.time.TimeAlarm):
        log("Woke from deep sleep (timer)")
    else:
        log("Cold boot or reset")
    
    # Main loop
    while True:
        try:
            # Wait for magnet trigger
            wait_for_magnet_wake()
            
            # Give system a moment to stabilize
            time.sleep(0.5)
            
            # Check if Pi is drawing current
            if is_pi_drawing_current():
                log("Pi is currently active - skipping AP, returning to sleep")
                go_to_deep_sleep(300)  # 5 minute sleep before next check
                continue
            
            # Pi is idle - start AP
            log("Pi is idle - starting WiFi AP")
            if start_wifi_ap():
                # Run web server for timeout period
                run_web_server(AP_TIMEOUT_SECONDS)
                
                # Stop AP
                stop_wifi_ap()
                
                # Return to deep sleep
                log("AP timeout reached, returning to sleep")
                go_to_deep_sleep(300)
            else:
                # Failed to start AP
                log("Failed to start AP, returning to sleep")
                go_to_deep_sleep(300)
        
        except KeyboardInterrupt:
            log("Interrupted by user")
            break
        except Exception as e:
            log(f"Unexpected error in main loop: {e}")
            time.sleep(5)

if __name__ == "__main__":
    main()
