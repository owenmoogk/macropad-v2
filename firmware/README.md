# macropad-v2 firmware

KMK on CircuitPython 11 for the RP2040 macropad. One build command produces
**one `.uf2` per variant** that contains everything: CircuitPython, KMK, the
shared code and that variant's keymap. Flashing that single file is all a
board needs, blank or not.

## Quick start

```powershell
cd D:\Projects\macropad-v2\firmware
python tools\build.py                       # -> dist\macropad-v2-<variant>.uf2
.\.venv\Scripts\python.exe tools\flash.py   # flash + verify the "default" variant
```

`build.py` only uses the Python standard library. The first build downloads
CircuitPython and KMK (see [Dependencies](#dependencies)), so it needs
internet access. `flash.py` needs pyserial from the venv. On a fresh clone,
create the venv first:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Flashing

```powershell
.\.venv\Scripts\python.exe tools\flash.py             # default variant, one board
.\.venv\Scripts\python.exe tools\flash.py work        # the "work" variant
.\.venv\Scripts\python.exe tools\flash.py --loop      # board after board, Ctrl+C to stop
```

Plug the board in. Holding BOOT isn't needed:

- **New board (blank flash):** it shows up as `RPI-RP2` and gets flashed directly.
- **Board already running this firmware:** the script reboots it into the
  bootloader over USB serial, then flashes it.

Then it checks that every file on `CIRCUITPY` matches the build, that the
drive is hidden on a normal boot, and that `code.py` starts and reports the
expected variant and build. It prints `PASS` or `FAIL`. Flashing takes about
35 s.

**Without the script:** hold BOOT, plug in, and drag the `.uf2` onto
`RPI-RP2`. That's the same result, minus the verification.

Flashing **replaces everything on CIRCUITPY**. Make changes in this repo, not
on the drive.

## The CIRCUITPY drive is hidden

`src/boot.py` turns the `CIRCUITPY` USB drive off, so plugging the macropad in
shows only a keyboard. To get the drive back for one session, **hold the left
knob (ENC1) down while plugging the board in**. `flash.py` doesn't need this:
it asks the board over USB serial to show the drive for one boot when it
verifies or runs `--pull`. The USB serial port is always on.

## Changing keybinds / adding variants

```
src/code.py                 shared hardware setup (pins, encoders, LEDs)
variants/<name>/keymap.py   per-board keybinds, encoder actions, LED brightness
```

1. Copy `variants/default` to `variants/<new-name>` and edit its `keymap.py`.
2. `python tools\build.py <new-name>` (or no argument to build every variant).
3. `.\.venv\Scripts\python.exe tools\flash.py <new-name>`

Any file in a variant folder overrides or adds to `src/`. For example, a variant
can have its own `code.py` or extra modules. Key names are listed in the
[KMK keycodes docs](https://github.com/KMKfw/kmk_firmware/blob/main/docs/en/keycodes.md).

**Quick experiments without rebuilding:** plug the board in holding the left
knob, then edit `keymap.py` directly on the `CIRCUITPY` drive. It reloads on save. When you're happy with it, pull the
change back into the repo, because the next flash overwrites the drive:

```powershell
.\.venv\Scripts\python.exe tools\flash.py --pull
```

This shows the drive if it's hidden (no knob needed), then copies every file
that differs from the repo into the board's variant folder (`variants/<variant>/`; the variant is read from the board). A changed
`code.py` becomes a variant-specific override, so other variants keep using
`src/code.py`. Review the result with `git diff`.

## How the build works

`tools/build.py`:

1. Gets the pinned CircuitPython and KMK, from `.cache/` or by downloading
   them (see [Dependencies](#dependencies)).
2. Assembles the CIRCUITPY file tree: KMK (with the patches in
   `KMK_PATCHES`), `src/`, the variant folder, and a generated `build_info.py`
   holding the variant name and git revision.
3. Builds a FAT16 image of it (`tools/fat16.py`) in the same format
   CircuitPython uses: 512-byte sectors, 2 KiB clusters, sized for the 16 MiB flash.
4. Merges that image at flash offset 1 MiB, where CircuitPython's filesystem
   lives, with the stock CircuitPython UF2 (`tools/uf2.py`).

Outputs in `dist/` (gitignored):

| File | What |
|---|---|
| `macropad-v2-<variant>.uf2` | flash this |
| `macropad-v2-<variant>.json` | file hashes, used by `flash.py` to verify |
| `<variant>/` | the exact files that end up on CIRCUITPY, for inspection |

The UF2 pads every 4 KiB flash sector to 16 blocks. The RP2040 boot ROM
decides when to erase by block number, not address. Without the padding,
the filesystem's first sector gets erased after it's written and CircuitPython
reformats the drive.

## Hardware test

`tools/bringup_test.py` is a MicroPython script for checking a new board:
every key, both encoders and the LEDs. It needs the MicroPython UF2 on the
board, not this firmware:

```powershell
.\.venv\Scripts\mpremote.exe run tools\bringup_test.py
```

## Troubleshooting

- **The key LEDs blink:** GPIO25 is CircuitPython's status LED, so the LEDs
  blink an error code when `code.py` crashes. Run `flash.py` to see the error,
  or open the serial port (`mpremote connect COMx`).
- **`timed out waiting for RPI-RP2` / serial write timeout:** unplug and
  replug the board and run it again. If it still fails, hold BOOT while
  plugging in.
- **An encoder turns the wrong way:** set `ENC1_INVERTED` / `ENC2_INVERTED` in
  the variant's `keymap.py`.
- **`hash mismatch`:** a downloaded dependency differs from the pinned one.
  Nothing is cached when that happens. See [Dependencies](#dependencies).

## Dependencies

None are stored in the repo. `build.py` pins them at the top of the file:

| Dependency | Pinned version | Source |
|---|---|---|
| CircuitPython | 11.0.0 (`raspberry_pi_pico`, en_US) | downloads.circuitpython.org |
| KMK | commit `8afe569` | github.com/KMKfw/kmk_firmware (archive zip) |

- **First build:** downloads both, checks them against SHA-256 hashes, and
  caches them in `.cache/` (gitignored). Later builds work offline.
  `python tools\build.py --refresh` clears the cache and downloads again.
- **The CircuitPython hash** covers the `.uf2` file. **The KMK hash** covers the
  extracted `kmk/` files, not the zip, because GitHub regenerates archive zips
  and their bytes can change even when the code doesn't.
- **KMK patch:** CircuitPython 11 rejects one line in `kmk/keys.py`
  (`SyntaxError: * arg after kwarg`). The build rewrites it with the same
  behavior (`KMK_PATCHES` in `build.py`). KMK itself is never modified. If a
  newer KMK no longer contains the line, the build stops and says so.

**Updating:**

1. Change `CIRCUITPY["version"]` and/or `KMK["commit"]` in `tools/build.py`.
2. Run `python tools\build.py --update-hashes` and paste the printed hashes
   into `build.py`.
3. Build, flash, test. Remove any `KMK_PATCHES` entry the build reports as no
   longer matching, once you've confirmed upstream fixed it.
