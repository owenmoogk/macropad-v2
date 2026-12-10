"""Flash and verify macropad-v2 boards.

    python tools/flash.py                 flash dist/macropad-v2-default.uf2 to one board
    python tools/flash.py work            flash the "work" variant
    python tools/flash.py --loop          flash board after board (Ctrl+C to stop)
    python tools/flash.py path/to/x.uf2   flash a specific UF2 (no file check)
    python tools/flash.py --pull          copy files edited on the board's CIRCUITPY
                                          drive back into variants/<its variant>/

A board is accepted in either state:
  - blank / BOOT held: shows up as the RPI-RP2 drive -> flashed directly
  - already running CircuitPython: rebooted into the bootloader over USB serial

After flashing it checks that every file on CIRCUITPY matches the build
manifest, that the drive is hidden on a normal boot (src/boot.py), and that
code.py starts and reports the expected variant and build. CIRCUITPY is hidden
by boot.py, so this script reboots the board with it shown for one boot
whenever it needs the drive.
Build first with:  python tools/build.py
"""

import argparse
import hashlib
import json
import os
import shutil
import string
import sys
import time

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    sys.exit("pyserial missing. Activate the venv:  .\\.venv\\Scripts\\Activate.ps1")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist")
ADAFRUIT_VID = 0x239A   # CircuitPython
RPI_VID = 0x2E8A        # MicroPython / RP2040 bootloader


# ---------------------------------------------------------------- drives

def find_drive(label):
    if os.name == "nt":
        import ctypes
        buf = ctypes.create_unicode_buffer(64)
        for letter in string.ascii_uppercase:
            root = letter + ":\\"
            if not os.path.exists(root):
                continue
            ok = ctypes.windll.kernel32.GetVolumeInformationW(
                ctypes.c_wchar_p(root), buf, 64, None, None, None, None, 0)
            if ok and buf.value == label:
                return root
        return None
    for base in ("/Volumes", "/media/" + os.environ.get("USER", ""), "/run/media/" + os.environ.get("USER", "")):
        p = os.path.join(base, label)
        if os.path.isdir(p):
            return p
    return None


def wait_for(fn, timeout, what):
    end = time.time() + timeout
    while time.time() < end:
        r = fn()
        if r:
            return r
        time.sleep(0.25)
    raise TimeoutError("timed out waiting for " + what)


# ---------------------------------------------------------------- serial

def cp_port():
    for p in list_ports.comports():
        if p.vid == ADAFRUIT_VID:
            return p.device
    return None


def any_board_port():
    for p in list_ports.comports():
        if p.vid in (ADAFRUIT_VID, RPI_VID):
            return p.device
    return None


def enter_repl(s):
    """Stop code.py and reach the >>> prompt."""
    seen = b""
    for _ in range(20):
        s.write(b"\x03")
        time.sleep(0.3)
        s.write(b"\r\n")                       # leaves the "press any key" prompt
        time.sleep(0.4)
        seen += s.read(65536)
        if seen.rstrip().endswith(b">>>"):
            return True
    return False


def repl_line(s, line, timeout=3.0):
    """Send one REPL line and wait for the next >>> prompt."""
    s.reset_input_buffer()
    s.write(line + b"\r\n")
    seen = b""
    end = time.time() + timeout
    while time.time() < end:
        seen += s.read(4096)
        if seen.rstrip().endswith(b">>>"):
            return seen
    return seen


def reset_board(port, show_drive):
    """Hard-reset a running board over serial. With show_drive, boot.py leaves
    CIRCUITPY visible for that one boot (see src/boot.py). Returns the serial
    port once CircuitPython is back."""
    try:
        s = serial.Serial(port, 115200, timeout=0.2, write_timeout=2)
        enter_repl(s)
        # One line at a time, waiting for the prompt: lines sent back to back
        # get dropped (the nvm write stalls the board while it erases flash).
        repl_line(s, b"import microcontroller")
        if show_drive:
            repl_line(s, b"microcontroller.nvm[0] = 0x5A")
        s.write(b"microcontroller.reset()\r\n")
        time.sleep(0.5)
        s.close()
    except (serial.SerialException, OSError):
        pass                                  # port vanishing mid-write is expected
    try:
        wait_for(lambda: not cp_port(), 5, "board to reset")
    except TimeoutError:
        pass                                  # reset was quick enough to miss
    return wait_for(cp_port, 30, "CircuitPython serial port")


def show_drive(port):
    """Reboot so CIRCUITPY is visible for one boot; returns its path."""
    drive = find_drive("CIRCUITPY")
    if drive:
        return drive
    print("  rebooting the board with its CIRCUITPY drive shown...")
    reset_board(port, show_drive=True)
    return wait_for(lambda: find_drive("CIRCUITPY"), 30, "CIRCUITPY drive")


def reboot_to_bootloader(port):
    """Ask a running CircuitPython (or MicroPython) board to enter the UF2 bootloader."""
    print("  board is running firmware on %s, rebooting it into the bootloader..." % port)
    try:
        s = serial.Serial(port, 115200, timeout=0.2, write_timeout=2)
        enter_repl(s)
        s.write(b"import microcontroller\r\n")
        s.write(b"microcontroller.on_next_reset(getattr(microcontroller.RunMode, 'UF2', "
                b"microcontroller.RunMode.BOOTLOADER))\r\n")
        time.sleep(0.3)
        s.write(b"microcontroller.reset()\r\n")
        # MicroPython fallback (harmless on CircuitPython, which is already resetting)
        s.write(b"import machine; machine.bootloader()\r\n")
        time.sleep(0.5)
        s.close()
    except (serial.SerialException, OSError):
        pass                                  # port vanishing mid-write is expected


def run_and_capture(port, seconds=8.0):
    """Soft-reload code.py with the port open and return its output."""
    out = b""
    try:
        s = serial.Serial(port, 115200, timeout=0.2, write_timeout=2)
        s.write(b"\x03")
        time.sleep(0.5)
        s.write(b"\x04")
        end = time.time() + seconds
        while time.time() < end:
            out += s.read(4096)
        s.close()                              # no Ctrl+C: leave the keyboard running
    except serial.SerialException as e:
        out += ("\n[serial error: %s - unplug and replug the board]" % e).encode()
    out = out.decode("utf-8", "replace")
    # Ctrl+C interrupts the code.py that was already running and prints a
    # KeyboardInterrupt traceback. Only the fresh run after the reload counts.
    if "soft reboot" in out:
        out = out[out.rindex("soft reboot"):]
    return out


# ---------------------------------------------------------------- flashing

def flash_one(uf2_path, manifest):
    print("Waiting for a board (plug one in)...")
    drive = None
    while not drive:
        drive = find_drive("RPI-RP2")
        if drive:
            break
        port = any_board_port()
        if port:
            reboot_to_bootloader(port)
            drive = wait_for(lambda: find_drive("RPI-RP2"), 15,
                             "RPI-RP2 drive (hold BOOT while plugging in)")
            break
        time.sleep(0.25)

    print("  RPI-RP2 at %s, copying %s (%d KiB)..." % (drive, os.path.basename(uf2_path),
                                                     os.path.getsize(uf2_path) // 1024))
    t0 = time.time()
    try:
        shutil.copyfile(uf2_path, os.path.join(drive, os.path.basename(uf2_path)))
    except OSError:
        pass   # the drive disconnects as soon as the last block lands
    wait_for(lambda: not find_drive("RPI-RP2"), 60, "bootloader to finish")
    print("  flashed in %.0f s, waiting for CircuitPython to start..." % (time.time() - t0))

    port = wait_for(cp_port, 30, "CircuitPython serial port")
    if manifest is None:
        print("  PASS (flashed; no manifest, so not verified)")
        return True

    ok = True
    # boot.py hides CIRCUITPY, so reboot once with it shown to check the files.
    drive = show_drive(port)
    port = wait_for(cp_port, 30, "CircuitPython serial port")
    bad = []
    for rel, want in manifest["files"].items():
        p = os.path.join(drive, *rel.split("/"))
        try:
            got = hashlib.sha256(open(p, "rb").read()).hexdigest()
        except OSError:
            got = None
        if got != want:
            bad.append(rel)
    if bad:
        ok = False
        print("  FAIL: %d file(s) differ on CIRCUITPY: %s" % (len(bad), ", ".join(bad[:5])))
    else:
        print("  files OK (%d checked on %s)" % (len(manifest["files"]), drive))

    # Reboot normally: the drive must be gone, the keyboard left running.
    port = reset_board(port, show_drive=False)
    time.sleep(2)
    if find_drive("CIRCUITPY"):
        ok = False
        print("  FAIL: CIRCUITPY is still showing after a normal boot (boot.py not hiding it)")
    else:
        print("  CIRCUITPY hidden on normal boot")

    out = run_and_capture(port)
    expect = "macropad-v2 variant=%s build=%s" % (manifest["variant"], manifest["build"])
    if "Traceback" in out:
        ok = False
        print("  FAIL: code.py crashed:\n" + out[out.index("Traceback"):][:1500])
    elif expect not in out:
        ok = False
        print("  FAIL: code.py did not report %r. Output was:\n%s" % (expect, out[-1500:]))
    else:
        print("  firmware OK (%s)" % expect)

    print("  %s" % ("PASS" if ok else "FAIL"))
    return ok


# ---------------------------------------------------------------- pull

PULL_IGNORE_TOP = {"kmk", "build_info.py", "boot_out.txt", "System Volume Information",
                   ".fseventsd", ".Trashes", ".metadata_never_index"}


def pull(variant):
    """Copy files edited on CIRCUITPY back into variants/<variant>/."""
    drive = find_drive("CIRCUITPY")
    if not drive:
        port = cp_port()
        if not port:
            sys.exit("No board found. Plug the board in (running this firmware).")
        drive = show_drive(port)
    if variant is None:
        info = {}
        try:
            exec(open(os.path.join(drive, "build_info.py")).read(), info)
            variant = info["VARIANT"]
        except (OSError, KeyError, SyntaxError):
            sys.exit("Can't tell which variant this board runs. Pass it: --pull <variant>")
    vdir = os.path.join(ROOT, "variants", variant)
    if not os.path.isdir(vdir):
        sys.exit("variants/%s does not exist" % variant)
    print("Pulling changes from %s into variants/%s/" % (drive, variant))

    changed = 0
    for dirpath, dirnames, filenames in os.walk(drive):
        rel_dir = os.path.relpath(dirpath, drive)
        if rel_dir == ".":
            dirnames[:] = [d for d in dirnames if d not in PULL_IGNORE_TOP and not d.startswith(".")]
            filenames = [f for f in filenames if f not in PULL_IGNORE_TOP]
        for fn in filenames:
            if fn.startswith("."):
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, drive)
            data = open(full, "rb").read()
            if rel == "settings.toml" and not data.strip():
                continue                          # empty file CircuitPython creates
            repo_variant = os.path.join(vdir, rel)
            repo_src = os.path.join(ROOT, "src", rel)
            source = repo_variant if os.path.exists(repo_variant) else (
                repo_src if os.path.exists(repo_src) else None)
            if source and open(source, "rb").read().replace(b"\r\n", b"\n") == data.replace(b"\r\n", b"\n"):
                continue
            os.makedirs(os.path.dirname(repo_variant), exist_ok=True)
            with open(repo_variant, "wb") as f:
                f.write(data)
            changed += 1
            if source is None:
                print("  new      %s" % rel)
            elif source == repo_src:
                print("  changed  %s  (saved as a variant override of src/%s)" % (rel, rel))
            else:
                print("  changed  %s" % rel)
    print("No changes." if not changed else
          "%d file(s) pulled. Review with git diff, then rebuild." % changed)


def main():
    # Board output contains characters (the CircuitPython title emoji) that a
    # Windows console code page can't print.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except AttributeError:
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", nargs="?", default=None,
                    help="variant name or .uf2 path (default: default; with --pull: the board's variant)")
    ap.add_argument("--loop", action="store_true", help="keep flashing boards until Ctrl+C")
    ap.add_argument("--pull", action="store_true",
                    help="copy files edited on CIRCUITPY back into variants/<variant>/ (no flashing)")
    args = ap.parse_args()

    if args.pull:
        pull(args.target)
        return
    if args.target is None:
        args.target = "default"

    if args.target.lower().endswith(".uf2"):
        uf2_path, manifest = os.path.abspath(args.target), None
    else:
        uf2_path = os.path.join(DIST, "macropad-v2-%s.uf2" % args.target)
        man_path = os.path.join(DIST, "macropad-v2-%s.json" % args.target)
        if not os.path.exists(uf2_path):
            sys.exit("%s not found. Build it first:  python tools/build.py %s" % (uf2_path, args.target))
        manifest = json.load(open(man_path))
    if not os.path.exists(uf2_path):
        sys.exit("%s not found" % uf2_path)

    passed = failed = 0
    try:
        while True:
            try:
                ok = flash_one(uf2_path, manifest)
            except TimeoutError as e:
                ok = False
                print("  FAIL: %s" % e)
            passed += ok
            failed += not ok
            if not args.loop:
                break
            print("Done: %d passed, %d failed. Unplug this board." % (passed, failed))
            wait_for(lambda: not any_board_port() and not find_drive("RPI-RP2"),
                     3600, "board to be unplugged")
    except KeyboardInterrupt:
        print()
    if args.loop:
        print("Total: %d passed, %d failed" % (passed, failed))
    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
