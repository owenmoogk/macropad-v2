# macropad-v2 firmware (KMK on CircuitPython, RP2040)
#
# This file is the shared hardware setup. Per-board keybinds live in
# keymap.py, which comes from variants/<name>/keymap.py at build time.
#
# Pins (from pcb/macropad.kicad_pcb): SWn -> GPIOn, every switch shorts to GND.
#   ENC1 (SW13, left):  A=GPIO14, B=GPIO15, push=GPIO13
#   ENC2 (SW14, right): A=GPIO17, B=GPIO18, push=GPIO16
#   Key LEDs: GPIO25 drives Q1, all 12 LEDs switch together (PWM).
#   GPIO25 is also CircuitPython's status LED, so the key LEDs blink an error
#   code if this file crashes.

import microcontroller
import pwmio

import build_info

from kmk.keys import KC
from kmk.kmk_keyboard import KMKKeyboard
from kmk.scanners.keypad import KeysScanner
from kmk.modules.encoder import EncoderHandler
from kmk.extensions.media_keys import MediaKeys

print("macropad-v2 variant=%s build=%s" % (build_info.VARIANT, build_info.BUILD))

# MediaKeys() is what defines KC.MUTE, KC.VOLU, KC.MPLY, KC.BRIU, ... Any
# lookup before this silently returns KC.NO, so keymap must be imported after.
media_keys = MediaKeys()
import keymap  # noqa: E402

P = microcontroller.pin

# ---- Key LEDs ----------------------------------------------------------------
# Capped at 0.7 so average current per LED stays under ~10 mA.
key_leds = pwmio.PWMOut(P.GPIO25, frequency=1000,
                        duty_cycle=int(65535 * max(0.0, min(keymap.LED_BRIGHTNESS, 0.7))))

# ---- Keyboard ----------------------------------------------------------------
keyboard = KMKKeyboard()
keyboard.extensions.append(media_keys)

# One pin per key. List order = key index = order of entries in keymap.KEYS.
keyboard.matrix = KeysScanner(
    pins=[
        P.GPIO1, P.GPIO4, P.GPIO7, P.GPIO10,   # top row
        P.GPIO2, P.GPIO5, P.GPIO8, P.GPIO11,   # middle row
        P.GPIO3, P.GPIO6, P.GPIO9, P.GPIO12,   # bottom row
        P.GPIO13,                              # ENC1 push
        P.GPIO16,                              # ENC2 push
    ],
    value_when_pressed=False,
    pull=True,
)

keyboard.keymap = [list(keymap.KEYS)]

# ---- Encoders ----------------------------------------------------------------
# Tuple: (pin_a, pin_b, button_pin, is_inverted, divisor). divisor=2: these
# encoders give 2 quadrature steps per click. Push buttons are in the scanner.
encoders = EncoderHandler()
encoders.pins = (
    (P.GPIO14, P.GPIO15, None, keymap.ENC1_INVERTED, 2),
    (P.GPIO17, P.GPIO18, None, keymap.ENC2_INVERTED, 2),
)
encoders.map = [
    (
        (keymap.ENC1_LEFT, keymap.ENC1_RIGHT, KC.NO),
        (keymap.ENC2_LEFT, keymap.ENC2_RIGHT, KC.NO),
    )
]
keyboard.modules.append(encoders)

if __name__ == '__main__':
    keyboard.go()
