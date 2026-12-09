"""Build one flashable UF2 per variant: CircuitPython + KMK + this firmware.

    python tools/build.py                  build every variant in variants/
    python tools/build.py default          build only variants/default
    python tools/build.py --list           list variants
    python tools/build.py --refresh        re-download dependencies first
    python tools/build.py --update-hashes  print hashes for the pinned versions

Dependencies (CircuitPython, KMK) are not stored in the repo. They are
downloaded on the first build, checked against the SHA-256 hashes pinned
below and cached in .cache/ (gitignored), so later builds work offline.

Output: dist/macropad-v2-<variant>.uf2 (flash this), plus
dist/<variant>/ (the exact files that end up on CIRCUITPY) and
dist/macropad-v2-<variant>.json (manifest used by tools/flash.py to verify).
"""

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fat16  # noqa: E402
import uf2    # noqa: E402

ROOT = os.path.dirname(HERE)                      # firmware/
SRC = os.path.join(ROOT, "src")
VARIANTS = os.path.join(ROOT, "variants")
DIST = os.path.join(ROOT, "dist")
CACHE = os.path.join(ROOT, ".cache")

# ---- Pinned dependencies -------------------------------------------------------
# To update: change the version/commit, run `python tools/build.py --update-hashes`
# and paste the printed hashes here.
CIRCUITPY = {
    "version": "11.0.0",
    "url": "https://downloads.circuitpython.org/bin/raspberry_pi_pico/en_US/"
           "adafruit-circuitpython-raspberry_pi_pico-en_US-{version}.uf2",
    # SHA-256 of the .uf2 file
    "sha256": "d6e78f12c2d1be4454a6d794d745274286a42e335644eba30632fbf6dcb395c5",
}
KMK = {
    "commit": "8afe56905af4df3b9e4dcb0a21b670a1bd3aab18",
    "url": "https://github.com/KMKfw/kmk_firmware/archive/{commit}.zip",
    # SHA-256 over the extracted kmk/ files (see tree_hash). GitHub regenerates
    # archive zips, so the zip's own bytes are not stable; its contents are.
    "tree_sha256": "6d7fcd83fccf9d8c519c17e0e0ff87c682dbb92d196bdebfb479ac83041def86",
}

# (file inside kmk/, old text, new text), applied at build time.
KMK_PATCHES = [
    # CircuitPython 11 rejects a *arg after a keyword argument
    # ("SyntaxError: * arg after kwarg"). Same behavior, different order.
    ("keys.py",
     "return make_key(names=names, *args, **kwargs)",
     "return make_key(*args, names=names, **kwargs)"),
]

# Flash layout (CircuitPython ports/raspberrypi): firmware, 4 KiB NVM, then
# CIRCUITPY from 1 MiB to the end of flash. The board has a 16 MiB W25Q128.
XIP_BASE = 0x10000000
FLASH_SIZE = 16 * 1024 * 1024
FS_OFFSET = 0x100000

SKIP_DIRS = {"__pycache__", ".git"}


# ---- Dependency download / cache -----------------------------------------------

def sha256_file(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def tree_hash(directory):
    """Hash of every file's relative path and contents under directory."""
    h = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(directory):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fn in sorted(filenames):
            p = os.path.join(dirpath, fn)
            rel = os.path.relpath(p, directory).replace(os.sep, "/")
            h.update(rel.encode() + b"\0" + hashlib.sha256(open(p, "rb").read()).digest())
    return h.hexdigest()


def download(url):
    print("  downloading %s" % url)
    req = urllib.request.Request(url, headers={"User-Agent": "macropad-firmware-build"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()
    except OSError as e:
        sys.exit("Download failed (%s): %s\nCheck your internet connection, or the URL in build.py." % (e, url))


def mismatch(what, expected, got):
    sys.exit("%s hash mismatch!\n  expected %s\n  got      %s\n"
             "Nothing was cached. If you changed the pinned version on purpose, run\n"
             "  python tools/build.py --update-hashes\n"
             "and paste the new hash into build.py." % (what, expected, got))


def get_circuitpython(check=True):
    url = CIRCUITPY["url"].format(version=CIRCUITPY["version"])
    path = os.path.join(CACHE, "circuitpython-%s.uf2" % CIRCUITPY["version"])
    if os.path.exists(path) and sha256_file(path) == CIRCUITPY["sha256"]:
        return path
    data = download(url)
    got = hashlib.sha256(data).hexdigest()
    if check and got != CIRCUITPY["sha256"]:
        mismatch("CircuitPython %s" % CIRCUITPY["version"], CIRCUITPY["sha256"], got)
    os.makedirs(CACHE, exist_ok=True)
    with open(path + ".tmp", "wb") as f:
        f.write(data)
    os.replace(path + ".tmp", path)
    return path


def get_kmk(check=True):
    """Return path to the kmk/ package folder for the pinned commit."""
    final = os.path.join(CACHE, "kmk-%s" % KMK["commit"][:12])
    kmk_dir = os.path.join(final, "kmk")
    if os.path.isdir(kmk_dir) and tree_hash(kmk_dir) == KMK["tree_sha256"]:
        return kmk_dir
    data = download(KMK["url"].format(commit=KMK["commit"]))
    os.makedirs(CACHE, exist_ok=True)
    tmp = tempfile.mkdtemp(dir=CACHE)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            top = z.namelist()[0].split("/")[0]          # kmk_firmware-<commit>
            prefix = top + "/kmk/"
            for name in z.namelist():
                if name.startswith(prefix) and not name.endswith("/"):
                    rel = name[len(prefix):]
                    out = os.path.join(tmp, "kmk", *rel.split("/"))
                    os.makedirs(os.path.dirname(out), exist_ok=True)
                    with open(out, "wb") as f:
                        f.write(z.read(name))
        got = tree_hash(os.path.join(tmp, "kmk"))
        if check and got != KMK["tree_sha256"]:
            mismatch("KMK %s" % KMK["commit"][:12], KMK["tree_sha256"], got)
        shutil.rmtree(final, ignore_errors=True)
        os.replace(tmp, final)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return kmk_dir


def update_hashes():
    """Download the pinned versions without checking and print their hashes."""
    shutil.rmtree(CACHE, ignore_errors=True)
    cp = sha256_file(get_circuitpython(check=False))
    kmk = tree_hash(get_kmk(check=False))
    print("\nPaste into tools/build.py:")
    print('  CIRCUITPY["sha256"]   = "%s"   (CircuitPython %s)' % (cp, CIRCUITPY["version"]))
    print('  KMK["tree_sha256"]    = "%s"   (KMK %s)' % (kmk, KMK["commit"][:12]))


# ---- Build ---------------------------------------------------------------------

def list_variants():
    return sorted(d for d in os.listdir(VARIANTS)
                  if os.path.isdir(os.path.join(VARIANTS, d)) and not d.startswith("."))


def walk_files(base, prefix=""):
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, base).replace(os.sep, "/")
            yield prefix + rel, full


def git_rev():
    try:
        rev = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "."], cwd=ROOT,
                               capture_output=True, text=True, check=True).stdout.strip()
        return rev + ("-dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "nogit"


def assemble(variant, build_id, kmk_dir):
    """Return {path_on_CIRCUITPY: bytes}."""
    files = {}
    for rel, full in walk_files(kmk_dir, "kmk/"):
        files[rel] = open(full, "rb").read()
    for name, old, new in KMK_PATCHES:
        key = "kmk/" + name
        text = files[key].decode("utf-8")
        if text.count(old) != 1:
            sys.exit("KMK patch for %s no longer matches (found %d times). "
                     "If KMK fixed it upstream, remove it from KMK_PATCHES." % (key, text.count(old)))
        files[key] = text.replace(old, new).encode("utf-8")
    for rel, full in walk_files(SRC):
        files[rel] = open(full, "rb").read()
    vdir = os.path.join(VARIANTS, variant)
    for rel, full in walk_files(vdir):      # variant files override src/
        files[rel] = open(full, "rb").read()
    if "keymap.py" not in files:
        sys.exit("variants/%s has no keymap.py" % variant)
    files["build_info.py"] = ("VARIANT = %r\nBUILD = %r\n" % (variant, build_id)).encode()
    return files


def build(variant, cp_blocks, build_id, kmk_dir):
    files = assemble(variant, build_id, kmk_dir)

    tree = fat16.Dir()
    for path, data in files.items():
        tree.add_file(path, data)
    image, used, info = fat16.build_image(tree, FLASH_SIZE - FS_OFFSET)

    blocks = cp_blocks + uf2.blocks_from_bytes(XIP_BASE + FS_OFFSET, image)
    os.makedirs(DIST, exist_ok=True)
    out = os.path.join(DIST, "macropad-v2-%s.uf2" % variant)
    uf2.write(out, blocks)

    staging = os.path.join(DIST, variant)
    shutil.rmtree(staging, ignore_errors=True)
    for path, data in files.items():
        p = os.path.join(staging, *path.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)

    manifest = {
        "variant": variant,
        "build": build_id,
        "files": {p: hashlib.sha256(d).hexdigest() for p, d in sorted(files.items())},
    }
    with open(os.path.join(DIST, "macropad-v2-%s.json" % variant), "w") as f:
        json.dump(manifest, f, indent=1)

    print("  %-12s -> %s  (%d files, %d KiB of filesystem, %d KiB UF2)" % (
        variant, os.path.relpath(out, ROOT), len(files), used // 1024,
        os.path.getsize(out) // 1024))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("variants", nargs="*", help="variant names (default: all)")
    ap.add_argument("--list", action="store_true", help="list variants and exit")
    ap.add_argument("--refresh", action="store_true", help="clear .cache/ and re-download dependencies")
    ap.add_argument("--update-hashes", action="store_true",
                    help="download the pinned versions and print their hashes")
    args = ap.parse_args()

    if args.update_hashes:
        update_hashes()
        return
    available = list_variants()
    if args.list:
        print("\n".join(available))
        return
    chosen = args.variants or available
    unknown = [v for v in chosen if v not in available]
    if unknown:
        sys.exit("unknown variant(s): %s. Available: %s" % (", ".join(unknown), ", ".join(available)))

    if args.refresh:
        shutil.rmtree(CACHE, ignore_errors=True)
    cp_path = get_circuitpython()
    kmk_dir = get_kmk()

    cp_blocks, families = uf2.read_blocks(cp_path)
    if families != {uf2.RP2040_FAMILY}:
        sys.exit("CircuitPython UF2 is not an RP2040 image")
    cp_end = max(a + len(d) for a, d in cp_blocks)
    if cp_end > XIP_BASE + FS_OFFSET - 4096:
        sys.exit("CircuitPython image (ends 0x%08x) overlaps NVM/CIRCUITPY" % cp_end)

    build_id = git_rev()
    print("Building %s (CircuitPython %s, KMK %s, build %s)" % (
        ", ".join(chosen), CIRCUITPY["version"], KMK["commit"][:7], build_id))
    for v in chosen:
        build(v, cp_blocks, build_id, kmk_dir)


if __name__ == "__main__":
    main()
