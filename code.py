"""
RDML_Battery.py

Collects Battery Bottle Data on ESP32-S2 with CircuitPython, including:
- ACS770KCB-150U Current Sensor (unidirectional) with 1k / 2k Voltage Divider
- 160kohm / 40.2kohm Voltage Divider for Battery Voltage
- BME280 Environmental Sensor: read locally when idle, polled directly by the
  Pi over I2C once it's connected
- Releases the I2C bus while the Pi is connected so the Pi is the sole
  controller and can read the BME280 directly; the ESP32 just accumulates
  the total mAh drawn during that time
- Deep sleep whenever the Pi isn't connected; wakes on a timer (to re-check
  for the Pi) or a magnet swipe
- SD Card history of the last 3 wake-time readings (current + 2 prior)
- 2.9" Monochrome Flexible E-ink Display from Adafruit, updated on wake
- Cumulative mAh drawn since the last charge, reset once battery voltage
  recovers above 16.5V

Copyright (c) 2025
Created by Christopher Holm
holmch@oregonstate.edu

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation, either version 3 of the License, or
(at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program.  If not, see <https://www.gnu.org/licenses/>.

Revision History
#####################################################################################
2025/12/01 CEH Initial Version
2026/09/28 CEH Updated I2C target handling
2026/10/19 CEH Removed broken/unsupported I2C target interface (espressif
                i2ctarget is disabled in CircuitPython); ESP32 now just
                releases the bus and tracks mAh while the Pi is connected


####################################################################################
"""

import time
import struct
import alarm
import board
import displayio
from fourwire import FourWire
import adafruit_uc8151d
from adafruit_bme280 import basic as adafruit_bme280
import terminalio
from adafruit_display_text import label
import analogio
import digitalio
import json

def log(msg):
    """Timestamped serial print for following along on the REPL/serial console."""
    print(f"[{time.monotonic():8.1f}] {msg}")

log("=== code.py starting ===")
log(f"wake_alarm = {alarm.wake_alarm}")

# Shared I2C bus (board.SCL/board.SDA) carries the BME280 (0x77). This board
# can only be one of controller or "released" on that bus at a time, so it
# toggles roles: controller when idle (reads the BME280 itself), released
# when current is flowing, so the Pi can take over as sole bus controller and
# read the BME280 directly without contending with this board.
i2c = None
bme280 = None
bus_mode = None  # "controller" or "released"

def use_i2c_controller():
    global i2c, bme280, bus_mode
    if bus_mode == "controller":
        return
    try:
        i2c = board.I2C()
        bme280 = adafruit_bme280.Adafruit_BME280_I2C(i2c)
        bus_mode = "controller"
        log("I2C bus: now controller (ESP32 reads BME280)")
    except Exception as e:
        log(f"I2C bus: FAILED to become controller: {e}")

def release_i2c_bus():
    global i2c, bme280, bus_mode
    if bus_mode == "released":
        return
    if i2c is not None:
        i2c.deinit()
        i2c = None
    bme280 = None
    bus_mode = "released"
    log("I2C bus: released (Pi can be sole controller)")

use_i2c_controller()  # default at boot: no current draw yet, so read BME280 ourselves

# E-ink display is only powered up when a wake event actually needs to render something.
display = None

def ensure_display():
    global display
    if display is not None:
        return display
    log("display: releasing any existing displays")
    displayio.release_displays()
    spi = board.SPI()  # Uses SCK and MOSI
    epd_cs = board.D9
    epd_dc = board.D10
    log("display: creating FourWire bus (cs=D9, dc=D10)")
    display_bus = FourWire(spi, command=epd_dc, chip_select=epd_cs, reset=None, baudrate=1000000)
    time.sleep(1)
    log("display: creating UC8151D driver (296x128, rotation=90)")
    display = adafruit_uc8151d.UC8151D(display_bus, width=296, height=128, rotation=90, busy_pin=None)
    log("display: driver ready")
    return display

# Electrical measurement constants (matching test harness)
VOLTAGE_DIVIDER_A0 = (1000 + 2000) / 2000  # current sensor output divider
VOLTAGE_DIVIDER_A1 = (160000 + 40200) / 40200  # battery voltage divider
BATTERY_VOLTAGE_CAL = 14.15 / 13.08  # multimeter (14.15V) vs measured (13.08V)
ACS770_SENSITIVITY = 0.0133  # V/A
ACS770_ZERO_CURRENT = 0.620  # V at zero current, measured idle baseline on this board
                              # (datasheet/divider math suggested ~0.5V, but logged idle
                              # readings with the Pi off were consistently ~0.618-0.624V)
PI_CONNECTED_VOLTAGE_THRESHOLD = 0.627  # sensor-side volts; midpoint between idle
                                          # (~0.620V avg, logged 0.618-0.624V) and
                                          # Pi-connected (~0.635V avg, logged 0.631-0.638V)
BATTERY_RECHARGE_RESET_VOLTAGE = 16.5  # mAh-since-last-charge resets above this pack voltage

# ADC pins
current_pin = analogio.AnalogIn(board.A0)
battery_pin = analogio.AnalogIn(board.A1)

REED_PIN = board.D12
REED_ACTIVE_HIGH = True
reed = digitalio.DigitalInOut(REED_PIN)
reed.direction = digitalio.Direction.INPUT
reed.pull = digitalio.Pull.DOWN if REED_ACTIVE_HIGH else digitalio.Pull.UP

# Rolling snapshot history on the SD card: current reading + last two historical wakes
READINGS_PATH = "/sd/readings.txt"
MAX_SAVED_READINGS = 3
SAMPLE_INTERVAL_SECONDS = 1
PI_CHECK_INTERVAL_SECONDS = 20  # how often deep sleep wakes just to re-check for the Pi

def load_draw_total():
    try:
        return struct.unpack("<f", bytes(alarm.sleep_memory[0:4]))[0]
    except Exception:
        return 0.0

def save_draw_total(value):
    try:
        alarm.sleep_memory[0:4] = struct.pack("<f", value)
    except Exception:
        pass

draw_total_mAh = 0.0 if alarm.wake_alarm is None else load_draw_total()
if alarm.wake_alarm is None:
    save_draw_total(draw_total_mAh)

def load_last_readings(n=MAX_SAVED_READINGS):
    out = []
    try:
        with open(READINGS_PATH, "r") as f:
            lines = [ln.strip() for ln in f if ln.strip()]
        for ln in reversed(lines):
            try:
                out.insert(0, json.loads(ln))
            except Exception as e:
                log(f"SD: skipping unparsable line in {READINGS_PATH}: {e}")
                continue
            if len(out) >= n:
                break
    except Exception as e:
        log(f"SD: could not read {READINGS_PATH}: {e}")
    log(f"SD: loaded {len(out)} saved reading(s)")
    return out

def append_reading_to_sd(entry):
    readings = load_last_readings(MAX_SAVED_READINGS)
    readings.append(entry)
    readings = readings[-MAX_SAVED_READINGS:]
    try:
        with open(READINGS_PATH, "w") as f:
            for reading in readings:
                f.write(json.dumps(reading) + "\n")
        log(f"SD: wrote {len(readings)} reading(s) to {READINGS_PATH}")
    except Exception as e:
        log(f"SD: FAILED to write {READINGS_PATH}: {e}")

def read_adc_average(pin, samples=16):
    """Average several quick ADC reads to shrink noise - important here since the
    idle vs. Pi-connected voltage gap is only ~14mV, comparable to single-sample noise."""
    total = 0
    for _ in range(samples):
        total += pin.value
    return total / samples

def read_current_sensor_voltage(pin):
    raw = read_adc_average(pin)
    return (raw / 65535) * 3.3 * VOLTAGE_DIVIDER_A0

def read_current(pin):
    v = read_current_sensor_voltage(pin)
    amps = (v - ACS770_ZERO_CURRENT) / ACS770_SENSITIVITY
    return max(0.0, amps)

def pi_is_connected():
    v = read_current_sensor_voltage(current_pin)
    connected = v >= PI_CONNECTED_VOLTAGE_THRESHOLD
    log(f"pi_is_connected: sensor_v={v:.4f} threshold={PI_CONNECTED_VOLTAGE_THRESHOLD:.4f} -> {connected}")
    return connected

def read_voltage(pin):
    raw = read_adc_average(pin)
    v = (raw / 65535) * 3.3 * VOLTAGE_DIVIDER_A1 * BATTERY_VOLTAGE_CAL
    return v


def read_environment(bme):
    try:
        return bme.temperature, bme.pressure, bme.humidity
    except Exception:
        return None, None, None

def make_timestamp():
    try:
        value = time.localtime()
        return f"{value[0]:04d}-{value[1]:02d}-{value[2]:02d} {value[3]:02d}:{value[4]:02d}:{value[5]:02d}"
    except Exception:
        return "----/-- --:--"

def build_reading(temp, press, hum, amps, volts, mah):
    return {
        "ts": make_timestamp(),
        "amps": round(amps, 3),
        "volts": round(volts, 3),
        "mah": round(mah, 1),
        "press": round(press, 1) if press is not None else None,
        "temp": round(temp, 1) if temp is not None else None,
        "hum": round(hum, 0) if hum is not None else None,
    }

def capture_reading():
    # BME280 is only ours to read when the Pi isn't currently mastering the bus.
    current_amps = read_current(current_pin)
    battery_volts = read_voltage(battery_pin)
    pi_connected = pi_is_connected()
    if pi_connected:
        temperature, pressure, humidity = None, None, None
    else:
        use_i2c_controller()
        temperature, pressure, humidity = read_environment(bme280)
    reading = build_reading(temperature, pressure, humidity, current_amps, battery_volts, draw_total_mAh)
    log(f"capture_reading: pi_connected={pi_connected} reading={reading}")
    return reading

def display_readings(readings):
    log(f"display_readings: rendering {len(readings)} reading(s)")
    display = ensure_display()
    group = displayio.Group()
    background_bitmap = displayio.Bitmap(display.width, display.height, 2)
    background_palette = displayio.Palette(2)
    background_palette[0] = 0xFFFFFF
    background_palette[1] = 0x000000
    group.append(displayio.TileGrid(background_bitmap, pixel_shader=background_palette))
    text_x = 4
    readings = readings[-3:]
    row_height = max(1, int((display.height - 8) / max(1, len(readings))))
    line_height = min(13, max(10, int((row_height - 2) / 3)))
    for index, reading in enumerate(reversed(readings)):
        timestamp = reading.get("ts", "")
        if len(timestamp) >= 16 and timestamp[4] == "-":
            timestamp = timestamp[5:7] + "/" + timestamp[8:10] + " " + timestamp[11:16]
        prefix = ("NOW", "-1", "-2")[index]
        temp = reading.get("temp")
        humidity = reading.get("hum")
        pressure = reading.get("press")
        volts = reading.get("volts")
        amps = reading.get("amps")
        mah = reading.get("mah")
        temp_str = f"{temp:.1f}C" if temp is not None else "--"
        pressure_str = f"{pressure:.1f}hPa" if pressure is not None else "--"
        humidity_str = f"{humidity:.0f}%" if humidity is not None else "--"
        mah_str = f"{mah:.0f}mAh" if mah is not None else "--"
        lines = (
            f"{prefix} {timestamp}",
            f"V {volts:.2f}V  I {amps:.2f}A  {mah_str}" if volts is not None and amps is not None else "V --  I --",
            f"T:{temp_str} P:{pressure_str} H:{humidity_str}",
        )
        start_y = 7 + index * row_height
        for line_index, text in enumerate(lines):
            text_label = label.Label(terminalio.FONT, text=text, color=0x000000)
            text_label.x = text_x
            text_label.y = start_y + line_index * line_height
            group.append(text_label)

    display.root_group = group
    log(f"display_readings: root_group set, calling refresh() (time_to_refresh={getattr(display, 'time_to_refresh', '?')})")
    try:
        display.refresh()
        log("display_readings: refresh() completed OK")
    except Exception as e:
        log(f"display_readings: refresh() FAILED: {e}")

def record_wake_reading():
    """Capture a full reading, persist it, update the mAh total, and show it."""
    global draw_total_mAh
    log("record_wake_reading: starting")
    reading = capture_reading()
    if reading["volts"] >= BATTERY_RECHARGE_RESET_VOLTAGE:
        log(f"record_wake_reading: volts={reading['volts']} >= {BATTERY_RECHARGE_RESET_VOLTAGE}, resetting mAh total")
        draw_total_mAh = 0.0
        reading["mah"] = 0.0
    save_draw_total(draw_total_mAh)
    append_reading_to_sd(reading)
    display_readings(load_last_readings(MAX_SAVED_READINGS))
    log("record_wake_reading: done")

def enter_active_loop():
    """While the Pi is connected: release the I2C bus (so the Pi can read the
    BME280 itself) and just accumulate mAh drawn. Nothing is saved to SD until
    the Pi disconnects, to minimize SD wear."""
    global draw_total_mAh
    log("enter_active_loop: Pi connected, entering active loop")
    release_i2c_bus()
    last_sample_time = time.monotonic()
    last_status_log = last_sample_time
    while pi_is_connected():
        now = time.monotonic()
        if now - last_sample_time >= SAMPLE_INTERVAL_SECONDS:
            elapsed_hours = (now - last_sample_time) / 3600.0
            current_amps = read_current(current_pin)
            battery_volts = read_voltage(battery_pin)
            draw_total_mAh += current_amps * elapsed_hours * 1000.0
            if battery_volts >= BATTERY_RECHARGE_RESET_VOLTAGE:
                log(f"enter_active_loop: volts={battery_volts} >= {BATTERY_RECHARGE_RESET_VOLTAGE}, resetting mAh total")
                draw_total_mAh = 0.0
            save_draw_total(draw_total_mAh)  # cheap RTC memory write; survives this deep-sleep cycle
            last_sample_time = now
        if now - last_status_log >= 30:
            log(f"enter_active_loop: still active, draw_total_mAh={draw_total_mAh:.2f}")
            last_status_log = now
        time.sleep(SAMPLE_INTERVAL_SECONDS)
    log(f"enter_active_loop: Pi disconnected, final draw_total_mAh={draw_total_mAh:.2f}")
    # Pi has disconnected: log one reading (with the session's mAh total) to the SD card.
    record_wake_reading()

def go_to_sleep():
    log(f"go_to_sleep: arming PinAlarm(D12) + TimeAlarm({PI_CHECK_INTERVAL_SECONDS}s), then deep sleep")
    reed.deinit()  # free the pin so the PinAlarm below can claim it
    # ESP32-S2 deep sleep only supports level-triggered pin wake, not edge
    # (edge=True raises "Cannot wake on pin edge. Only level." on this port).
    pin_alarm = alarm.pin.PinAlarm(REED_PIN, value=REED_ACTIVE_HIGH, pull=True)
    time_alarm = alarm.time.TimeAlarm(monotonic_time=time.monotonic() + PI_CHECK_INTERVAL_SECONDS)
    alarm.exit_and_deep_sleep_until_alarms(pin_alarm, time_alarm)  # does not return

# A magnet swipe (or first boot) always gets a full reading + display update.
# A plain timer wake is just a quiet check for whether the Pi has connected.
if alarm.wake_alarm is None or isinstance(alarm.wake_alarm, alarm.pin.PinAlarm):
    log("main: cold boot or magnet-wake -> recording a full reading")
    record_wake_reading()
else:
    log("main: timer-wake -> skipping full reading, just checking for Pi")

if pi_is_connected():
    enter_active_loop()
else:
    log("main: Pi not connected, skipping active loop")

go_to_sleep()

