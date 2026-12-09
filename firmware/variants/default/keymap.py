# Keybinds for the "default" variant.
#
# Copy this folder to variants/<new-name>/ to make another variant, edit it,
# then run:  python tools/build.py <new-name>
# Key names: https://github.com/KMKfw/kmk_firmware/blob/main/docs/en/keycodes.md
# (media keys like MUTE/VOLU/MPLY/BRIU are enabled in src/code.py).
#
# Board layout, component side up, encoders at the top:
#
#   [ENC1]                     [ENC2]
#   SW1   SW4   SW7   SW10
#   SW2   SW5   SW8   SW11
#   SW3   SW6   SW9   SW12

from kmk.keys import KC

# 12 keys in reading order (top row first), then the two encoder push buttons.
KEYS = [
    KC.F13, KC.F14, KC.F15, KC.F16,   # top row
    KC.F17, KC.F18, KC.F19, KC.F20,   # middle row
    KC.F21, KC.F22, KC.F23, KC.F24,   # bottom row
    KC.MUTE,                          # ENC1 push
    KC.MPLY,                          # ENC2 push (play/pause)
]

# Encoder turns: LEFT = counter-clockwise, RIGHT = clockwise.
ENC1_LEFT, ENC1_RIGHT = KC.VOLD, KC.VOLU     # volume
ENC2_LEFT, ENC2_RIGHT = KC.BRID, KC.BRIU     # screen brightness

# Set to True if a knob turns the wrong way.
ENC1_INVERTED = False
ENC2_INVERTED = False

# Key LED brightness, 0.0 (off) to 0.7 (max allowed).
LED_BRIGHTNESS = 0.3
