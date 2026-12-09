# Macropad bring-up test (MicroPython on RP2040)
#
# Pin map taken from pcb/macropad.kicad_pcb:
#   SW1..SW12  -> GPIO1..GPIO12   (switch shorts the pin to GND)
#   ENC1 (SW13): A=GPIO14, B=GPIO15, push=GPIO13
#   ENC2 (SW14): A=GPIO17, B=GPIO18, push=GPIO16
#   Key LEDs   -> GPIO25 drives Q1 (AO3400A); all 12 LEDs switch together
#
# What it does:
#   - On start, fades the LEDs up and down once (LED + Q1 test).
#   - Prints every key / encoder-button press and release, and counts how
#     many different buttons you have tested.
#   - Turning ENC1 changes LED brightness; turning ENC2 prints its count.

from machine import Pin, PWM
import time

LED_PIN = 25
LED_MAX_DUTY = 0.7   # cap PWM so average LED current stays under ~10 mA each
DEBOUNCE_MS = 20

KEYS = {"SW%d" % n: n for n in range(1, 13)}
KEYS["ENC1 push (SW13)"] = 13
KEYS["ENC2 push (SW14)"] = 16

ENCODERS = {"ENC1 (SW13)": (14, 15), "ENC2 (SW14)": (17, 18)}

# Quadrature transition table: index = (previous_state << 2) | current_state
QUAD = [0, -1, 1, 0, 1, 0, 0, -1, -1, 0, 0, 1, 0, 1, -1, 0]
STEPS_PER_DETENT = 2  # this board's encoders give 2 quadrature steps per click

led = PWM(Pin(LED_PIN))
led.freq(1000)


def set_led(fraction):
    fraction = max(0.0, min(fraction, LED_MAX_DUTY))
    led.duty_u16(int(65535 * fraction))


# --- LED self-test: fade up, then down ---
print("LED test: fading all 12 key LEDs up and down...")
for i in list(range(0, 101, 2)) + list(range(100, -1, -2)):
    set_led(i / 100 * LED_MAX_DUTY)
    time.sleep_ms(15)

level = 2  # 0..10
set_led(level / 10 * LED_MAX_DUTY)
print("LED level", level, "(turn ENC1 to change)")

keys = {name: Pin(gpio, Pin.IN, Pin.PULL_UP) for name, gpio in KEYS.items()}
last_val = {name: p.value() for name, p in keys.items()}
last_change = {name: 0 for name in keys}
seen = set()

encs = {}
for name, (a, b) in ENCODERS.items():
    pa = Pin(a, Pin.IN, Pin.PULL_UP)
    pb = Pin(b, Pin.IN, Pin.PULL_UP)
    encs[name] = {"a": pa, "b": pb, "state": (pa.value() << 1) | pb.value(),
                  "acc": 0, "count": 0}

stuck = [n for n, v in last_val.items() if v == 0]
if stuck:
    print("WARNING: these read as pressed at startup (short to GND?):", stuck)

print("Press every key and encoder button, and turn both encoders.")

while True:
    now = time.ticks_ms()

    for name, p in keys.items():
        v = p.value()
        if v != last_val[name] and time.ticks_diff(now, last_change[name]) > DEBOUNCE_MS:
            last_val[name] = v
            last_change[name] = now
            if v == 0:
                seen.add(name)
                print(name, "pressed   (%d/%d buttons seen)" % (len(seen), len(keys)))
                if len(seen) == len(keys):
                    print("*** All buttons tested OK ***")
            else:
                print(name, "released")

    for name, e in encs.items():
        cur = (e["a"].value() << 1) | e["b"].value()
        if cur != e["state"]:
            e["acc"] += QUAD[(e["state"] << 2) | cur]
            e["state"] = cur
            if abs(e["acc"]) >= STEPS_PER_DETENT:
                step = 1 if e["acc"] > 0 else -1
                e["acc"] = 0
                e["count"] += step
                print(name, "CW " if step > 0 else "CCW", "count", e["count"])
                if name.startswith("ENC1"):
                    level = max(0, min(10, level + step))
                    set_led(level / 10 * LED_MAX_DUTY)
                    print("LED level", level)

    time.sleep_us(500)
