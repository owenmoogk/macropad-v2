# Runs once at power-up, before code.py. Hides the CIRCUITPY drive so the
# macropad shows up as just a keyboard.
#
# The drive is shown instead when either:
#   - the left knob (ENC1, GPIO13) is held down while plugging the board in, or
#   - tools/flash.py asked for it over USB serial (one boot only), so it can
#     verify the files after flashing or --pull edits back into the repo.
#
# The USB serial port stays enabled either way; flash.py needs it.

import board
import digitalio
import microcontroller
import storage

SHOW_DRIVE_PIN = board.GP13   # ENC1 push button, shorts to GND when pressed
SHOW_ONCE = 0x5A              # nvm[0] value flash.py writes for "show it next boot"

btn = digitalio.DigitalInOut(SHOW_DRIVE_PIN)
btn.switch_to_input(pull=digitalio.Pull.UP)
held = not btn.value
btn.deinit()                  # free the pin for KMK

requested = False
try:
    requested = microcontroller.nvm[0] == SHOW_ONCE
    if requested:
        microcontroller.nvm[0] = 0
except (AttributeError, IndexError):
    pass                      # no nvm on this build: only the button works

if held or requested:
    print("boot.py: CIRCUITPY drive shown (%s)" % ("button" if held else "flash.py"))
else:
    storage.disable_usb_drive()
