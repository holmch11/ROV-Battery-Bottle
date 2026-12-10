"""Boot configuration - Testing Mode"""
# Simplified boot.py for testing - no deep sleep/USB control
# Mount SD card as writable so code.py can save files

import board
import sdcardio
import storage

# Mount SD card at /sd as writable
try:
    sd = sdcardio.SDCard(board.SPI(), board.D5)
    vfs = storage.VfsFat(sd)
    storage.mount(vfs, "/sd")
    # storage.mount() always enables concurrent-write protection, which makes
    # the card read-only to CircuitPython whenever the host could also see it
    # over USB (e.g. while connected to this REPL/serial session), regardless
    # of readonly=False above. Remounting here (still in boot.py, before USB
    # enumerates) with disable_concurrent_write_protection=True is required
    # to actually get write access.
    storage.remount("/sd", readonly=False, disable_concurrent_write_protection=True)
    # Prove write access right now (not just that mount/remount didn't raise),
    # so boot_out.txt gives an unambiguous, versioned result each boot.
    with open("/sd/.boot_write_test", "w") as f:
        f.write("ok")
    print("boot.py v2: SD card mounted + test write OK at /sd")
except Exception as e:
    print(f"boot.py v2: SD mount/write-test FAILED: {e}")