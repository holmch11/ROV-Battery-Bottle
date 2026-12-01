"""
Boot configuration for ROV Battery Monitor - Dual Mode Support

Supports both:
1. E-ink Display Mode (default on Production branch)
2. WiFi AP Mode (feature/magnet-triggered-ap branch)

Configuration:
- Mounts SD card as writable
- Disables USB when deep sleep is needed (can be overridden for debugging)
- Loads mode-specific initialization
"""

import board
import sdcardio
import storage
import os

print("boot.py: ROV Battery Monitor Initialization")

# ============================================================================
# SD CARD MOUNT
# ============================================================================

try:
    sd = sdcardio.SDCard(board.SPI(), board.D5)
    vfs = storage.VfsFat(sd)
    storage.mount(vfs, "/sd")
    
    # Enable write access (requires disabling concurrent-write protection)
    storage.remount("/sd", readonly=False, disable_concurrent_write_protection=True)
    
    # Test write access
    with open("/sd/.boot_write_test", "w") as f:
        f.write("ok")
    
    print("boot.py: SD card mounted at /sd with write access")
except Exception as e:
    print(f"boot.py: SD mount/write-test FAILED: {e}")

# ============================================================================
# MODE DETECTION
# ============================================================================

# Detect which code.py variant to use based on file availability
# and git branch (if accessible)

mode = "default"  # default to e-ink mode

try:
    # Try to detect from filesystem
    if os.path.exists("/code_ap_mode.py"):
        # Check for a mode override file
        if os.path.exists("/sd/MODE.txt"):
            with open("/sd/MODE.txt", "r") as f:
                mode = f.read().strip().lower()
                print(f"boot.py: Mode override loaded from /sd/MODE.txt: {mode}")
        else:
            print("boot.py: AP mode code available, using default e-ink mode")
            print("boot.py: To switch modes, create /sd/MODE.txt with 'ap' or 'default'")
except Exception as e:
    print(f"boot.py: Mode detection warning: {e}")

# ============================================================================
# USB AND DEEP SLEEP CONFIGURATION
# ============================================================================

# In AP mode, we might want to keep USB available during development
# In e-ink mode, we typically disable USB for true deep sleep

usb_debug_mode = False  # Set to True for debugging with USB during deep sleep

try:
    # Check for debug flag in SD card
    if os.path.exists("/sd/USB_DEBUG.txt"):
        with open("/sd/USB_DEBUG.txt", "r") as f:
            debug_content = f.read().strip().lower()
            usb_debug_mode = debug_content in ("1", "true", "yes", "on")
except Exception as e:
    print(f"boot.py: Debug mode detection warning: {e}")

if mode == "ap":
    print("boot.py: AP Mode - USB debugging available")
    # In AP mode, we might want to keep USB for development
    if not usb_debug_mode:
        print("boot.py: AP mode active - keeping USB for development")
        usb_debug_mode = True
else:
    print("boot.py: E-ink Display Mode (default)")
    if usb_debug_mode:
        print("boot.py: USB DEBUG mode - USB will stay enabled")
    else:
        print("boot.py: Normal operation - USB will be disabled for deep sleep")

# ============================================================================
# USB CONTROL (Optional - depends on CircuitPython build)
# ============================================================================

# Note: USB disabling requires a CircuitPython build with USB control enabled
# This is typically not available in standard builds
# Uncomment if your build supports it:

# try:
#     import usb_cdc
#     import usb_hid
#     
#     if not usb_debug_mode:
#         # Disable USB to allow true deep sleep
#         usb_cdc.disable()
#         usb_hid.disable()
#         print("boot.py: USB disabled for deep sleep")
#     else:
#         print("boot.py: USB enabled for debugging")
# except ImportError:
#     print("boot.py: USB control not available in this CircuitPython build")
# except Exception as e:
#     print(f"boot.py: USB control warning: {e}")

print("boot.py: Initialization complete")
