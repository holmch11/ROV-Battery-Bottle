# ROV Battery Monitor - WiFi AP Mode

An alternative implementation of the ROV Battery Monitor that serves sensor data via a WiFi Access Point instead of using the e-ink display.

## Features

- **Magnet-triggered wake**: Uses the existing reed switch to wake from deep sleep
- **WiFi Access Point**: Creates a local WiFi network when awake
- **Web Dashboard**: Serves an auto-refreshing HTML page with sensor data
- **Low Power Design**: Only activates AP when the Pi is NOT drawing current
- **Sensor Data Published**:
  - Battery Voltage (from voltage divider)
  - Current Draw (from ACS770 current sensor)
  - Temperature (from BME280)
  - Humidity (from BME280)
  - Atmospheric Pressure (from BME280)

## Hardware Requirements

Same as the main project:
- Adafruit Feather ESP32-S2
- BME280 Environmental Sensor (I2C, address 0x77)
- ACS770KCB-150U Current Sensor (analog input with 1k/2k voltage divider)
- 160kohm/40.2kohm Voltage Divider (battery voltage measurement)
- Reed Switch / Magnet trigger (GPIO D12)
- SD Card (optional, for logging)

## Installation

1. **Switch to AP mode branch** (if on a fork):
   ```bash
   git checkout feature/magnet-triggered-ap
   ```

2. **Choose your boot.py**:
   - Use `boot_ap_mode.py` for AP mode specific configuration
   - Or keep the existing `boot.py` and manually manage files

3. **Upload to ESP32-S2**:
   - Replace `code.py` with `code_ap_mode.py` (or rename `code_ap_mode.py` to `code.py`)
   - Update `boot.py` if desired

4. **Install CircuitPython Libraries** (if not already present):
   - `adafruit-circuitpython-bme280`
   - Standard libraries: `wifi`, `socketpool`, `board`, `digitalio`, `analogio`, `alarm`

## Operation

### Workflow

1. **Power On / Wake**: Device starts in deep sleep or wakes from previous sleep
2. **Wait for Magnet**: Waits for magnet/reed switch trigger (debounced, 50ms)
3. **Check Pi Status**: Reads current sensor to determine if Pi is active
   - **Pi is active** (current > 100mA): Skip AP, return to 5-minute sleep
   - **Pi is idle** (current < 100mA): Proceed to start AP
4. **Start WiFi AP**: 
   - SSID: `ROV-Battery`
   - Password: `sensor123` (change in code!)
   - Channel: 6 (2.4 GHz)
5. **Serve Webpage**: Runs web server for 120 seconds
   - Connect to `ROV-Battery` WiFi network
   - Open browser to `http://192.168.4.1/`
   - Page auto-refreshes every 5 seconds
6. **Return to Sleep**: After 120 seconds, AP shuts down and device returns to deep sleep

### Configuration

Edit `code_ap_mode.py` to adjust:

```python
# WiFi AP Configuration
AP_SSID = "ROV-Battery"
AP_PASSWORD = "sensor123"  # Change this!
AP_TIMEOUT_SECONDS = 120   # How long to keep AP active

# Current Sensor Configuration
CURRENT_THRESHOLD_MA = 100  # Only activate AP if current < 100mA

# Pin Assignments
CURRENT_SENSOR_PIN = board.A0
BATTERY_VOLTAGE_PIN = board.A1
REED_PIN = board.D12
```

## Sensor Calibration

### Current Sensor (ACS770KCB-150U)

The ACS770 outputs:
- 2.5V at 0A
- 1mV per 1A (1mV/A)

With the 1k/2k voltage divider (attenuation = 1/3):
- Output at 0A: 1.25V
- Sensitivity: 0.5mV per 1A

The code compensates for this automatically:
```python
offset_voltage = 1.25
sensitivity_v_per_a = 0.0005  # 0.5mV per A
current_a = (avg_voltage - offset_voltage) / sensitivity_v_per_a
```

**To recalibrate**:
1. Measure known load currents (e.g., 500mA, 1A, 2A)
2. Update the offset and sensitivity values
3. Verify with multimeter

### Battery Voltage Divider

The voltage divider ratio:
- Resistors: 160kΩ / 40.2kΩ
- Attenuation: 40.2 / (160 + 40.2) = 0.201
- Maximum input: ~20V
- Maximum output at ESP32-S2: 4.02V (safe for 3.3V ADC)

The code applies the inverse ratio:
```python
BATTERY_DIVIDER_RATIO = (160 + 40.2) / 40.2  # 4.978
battery_voltage = adc_voltage * BATTERY_DIVIDER_RATIO
```

**To recalibrate**:
1. Measure battery voltage directly with multimeter
2. Read the ADC voltage from code output
3. Update the resistor values in `BATTERY_DIVIDER_RATIO`

## Troubleshooting

### AP Won't Start
- Check WiFi radio is available on ESP32-S2
- Verify WiFi libraries are installed
- Check serial output for error messages

### No Sensor Data
- Verify BME280 is detected on I2C (address 0x77)
- Check I2C clock and data lines
- Ensure BME280 library is installed

### Current Sensor Reading High/Low
- Verify 1k/2k voltage divider connections
- Measure actual voltage at CURRENT_SENSOR_PIN
- Recalibrate offset voltage and sensitivity
- Check for loose connections

### Pi Detection Not Working
- Measure voltage at CURRENT_SENSOR_PIN when Pi is idle vs. active
- Adjust `CURRENT_THRESHOLD_MA` threshold as needed
- Verify no noise/oscillation on analog input (add capacitor if needed)

## Switching Between Modes

If you have both branches:

1. **Keep on feature/magnet-triggered-ap**:
   - Rename `code_ap_mode.py` → `code.py`
   - Use `boot_ap_mode.py` or the standard boot.py

2. **Switch to e-ink mode (Production/Development)**:
   ```bash
   git checkout Production
   git checkout code.py
   # Then re-upload to ESP32-S2
   ```

3. **Mode Override File** (if using dual-boot setup):
   - Create `/sd/MODE.txt` with `ap` or `default`
   - Script will auto-select based on this file

## Power Consumption

Typical power draw:
- **Deep Sleep**: < 1mA
- **WiFi AP Active**: ~80-150mA
- **Full System (AP + Sensors)**: ~150-250mA

Expected battery life (with 2000mAh battery):
- Continuous sleep with daily 2-minute AP activations: ~1 week
- Adjust `AP_TIMEOUT_SECONDS` and sleep duration for different profiles

## Security Notes

⚠️ **Important**: This is a demonstration. For production use:
- Use strong WiFi passwords
- Implement HTTPS/TLS if needed
- Add authentication to web interface
- Sanitize sensor data before display
- Consider rate limiting for public access

## Future Enhancements

- [ ] JSON API endpoint (`/api/sensors`)
- [ ] Data logging to SD card
- [ ] Multiple WiFi networks / fallback AP
- [ ] OTA updates over WiFi
- [ ] Scheduled measurement reports via email/webhook
- [ ] Graph/historical data visualization
- [ ] Configuration interface on web dashboard

## License

GNU General Public License v3.0 (same as main project)

## Author

Created by Christopher Holm  
holmch@oregonstate.edu
