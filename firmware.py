"""Select NS09 CPU1 firmware and profile functions from a vendor updater download.

  python3 firmware.py           newest updater from updaters/, select profiles, flash automatically
  python3 firmware.py UPDATER   select profiles from this .exe or .zip and flash automatically
  python3 firmware.py --info    show the installed version only
  python3 firmware.py UPDATER --output IMAGE.fot   select and save without a connected controller

Upgrade mode: controller off, USB cable in, hold Set + A. Sudo is requested when needed.
Factory selections reproduce the original image exactly.
"""
import argparse
import curses
import os
import re
import stat
import subprocess
import sys
import zipfile
import zlib
from hashlib import sha256
from pathlib import Path

from cpu1 import FACTORY, REVISIONS, check, container, numbered, profiles
from loader import F1, find, scsi, version, write

# The four slots of GuliKit's firmware, for reference.
SLOTS = (("Switch", "057e:2009", "Switch Pro Controller"), ("X", "045e:028e", "Xbox 360 (XInput)"),
         ("A", "0079:181c", "Android"), ("D", "0079:0122", "Windows"))
STOCK_IMAGES = {
    "a8c554511f5e8bf923f5f8fadb51ca30f6f10bc12e901f6ae04c1d15530ebb2f",
    "77892b54d15fcfdd128e6026a1299a14ed4aab0933636b1378bb9e8a173f89d3",
}
UPDATER_FILES = {
    "4c4e21fe3e41b49d8acfb83e0344741928328c0a1bc876e5db6665b52b8723c8",
    "18e3875f5ce99c05ac665bfd6696e888bb43bd9119b5499a0699b7c257fd618e",
}
OPTIONS = [(protocol, gyro) for protocol in FACTORY for gyro in (True, False)]
NAMES = {"Switch": "Switch Pro", "X": "Xbox 360", "A": "Android", "D": "DirectInput"}
UPDATERS = Path(__file__).with_name("updaters")  # GuliKit downloads, kept out of git


def load_updater(path):
    path = Path(path).expanduser()
    if path.suffix.lower() not in (".exe", ".zip"):
        raise ValueError("Select a verified vendor EXE or ZIP. Raw firmware and sparse overlays cannot be flashed here")
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            members = [m for m in archive.infolist() if Path(m.filename).suffix.lower() == ".exe"]
            if len(members) != 1 or members[0].file_size != 2245632:
                raise ValueError("Select an archive containing one verified vendor updater EXE")
            executable = archive.read(members[0])
    else:
        if path.stat().st_size != 2245632:
            raise ValueError("The file is not a verified vendor updater EXE")
        executable = path.read_bytes()
    if sha256(executable).hexdigest() not in UPDATER_FILES:
        raise ValueError("Unverified updater EXE")
    # Both pinned vendor EXEs carry the full container at this verified offset.
    image = executable[0x1712f0:0x1712f0 + 0x59400]
    check(image)
    if sha256(image).hexdigest() not in STOCK_IMAGES:
        raise ValueError("Unverified firmware source. Only verified stock V1.18 and V1.19 updaters are accepted")
    return image


def newest_updater():
    """The verified updater in updaters/ with the highest version, or None."""
    found = []
    for path in sorted(UPDATERS.glob("*")):
        try:
            image = load_updater(path)
        except (OSError, ValueError, zipfile.BadZipFile, zlib.error):
            continue
        found.append((int.from_bytes(image[0x80:0x84], "little"), path.name, path))
    return max(found)[2] if found else None


def validate_image(source, image):
    original, resources = check(source)
    code, new_resources = check(image)
    if sha256(source).hexdigest() not in STOCK_IMAGES:
        raise ValueError("Unverified firmware source")
    if image == source:
        return
    if source[0x80:0x84] != (119).to_bytes(4, "little") or len(code) != len(original):
        raise ValueError("Custom firmware requires the verified V1.19 source")
    if int.from_bytes(image[0x80:0x84], "little") not in REVISIONS or new_resources != resources:
        raise ValueError("Invalid custom version or changed resources")
    expected = bytearray(original)
    ranges = [(0x7474, 0x747c), (0xfa50, 0xfa54), (0x15b04, 0x15b06),
              (0x15b10, 0x15b14), (0x15b48, 0x15b4c), (0x15b76, 0x15b7a),
              (0x15b94, 0x15b98), (0x16bdc, 0x16be2), (0x44040, 0x44200)]
    for start, end in ranges:
        expected[start:end] = code[start:end]
    if bytes(expected) != code:
        raise ValueError("Generated firmware changes code outside the profile hooks")
    settings = bytearray(source[0x58400:])
    settings[0xe4:0xe8] = image[0x584e4:0x584e8]
    settings[0xff] = image[0x584ff]
    if image[0x70:0x80] != source[0x70:0x80] or image[0x58400:] != settings:
        raise ValueError("Generated firmware changes the product ID or unrelated settings")
    revision = int.from_bytes(image[0x80:0x84], "little") - 11900
    if image != numbered(source, code, revision):
        raise ValueError("Generated firmware contains unexpected container changes")


def choose_profile(slot, default):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("Arrow-key selection requires an interactive terminal")

    def menu(screen):
        selected = OPTIONS.index(default)
        screen.keypad(True)
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        while True:
            screen.erase()
            height, width = screen.getmaxyx()
            if height < 14 or width < 50:
                screen.addnstr(0, 0, "Resize terminal to at least 50 x 14", max(width - 1, 0))
            else:
                title = f"Slot {list(FACTORY).index(slot) + 1}/4: {slot} - factory {NAMES[FACTORY[slot][0]]}"
                screen.addnstr(0, 0, title, width - 1)
                for index, (protocol, gyro) in enumerate(OPTIONS):
                    label = f"{'> ' if index == selected else '  '}{NAMES[protocol]} - gyro {'on' if gyro else 'off'}"
                    if gyro and protocol != "Switch":
                        label += " (USB helper)"
                    screen.addnstr(index + 2, 0, label, width - 1,
                                   curses.A_REVERSE if index == selected else curses.A_NORMAL)
                screen.addstr(11, 0, "Up/Down: move   Enter: select   q: cancel")
                note = "Switch gyro off keeps acceleration and gyro capability."
                screen.addnstr(12, 0, note, width - 1)
            screen.refresh()
            key = screen.getch()
            if key == 27:
                screen.timeout(100)
                try:
                    prefix = screen.getch()
                    direction = screen.getch() if prefix in (ord("["), ord("O")) else -1
                finally:
                    screen.timeout(-1)
                key = {ord("A"): curses.KEY_UP, ord("B"): curses.KEY_DOWN}.get(direction, 27)
            if key in (ord("q"), 27):
                raise KeyboardInterrupt
            if height < 14 or width < 50:
                continue
            if key == curses.KEY_UP:
                selected = (selected - 1) % len(OPTIONS)
            elif key == curses.KEY_DOWN:
                selected = (selected + 1) % len(OPTIONS)
            elif key in (10, 13, curses.KEY_ENTER):
                return OPTIONS[selected]

    return curses.wrapper(menu)


def choose_all(image):
    """Menus for all four slots. A V1.18 updater offers factory firmware only."""
    if image[0x80:0x84] != (119).to_bytes(4, "little"):
        print("This updater is V1.18 and gives factory firmware only. "
              "Profiles need the V1.19 updater in updaters/.")
        if input("Use factory V1.18? [y/N]: ").strip().lower() != "y":
            raise SystemExit("Cancelled.")
        return dict(FACTORY)
    print("Choose a protocol and gyro on/off for each slot using Up/Down and Enter.")
    print("Private USB gyro on other protocols requires a helper. Standard testers may not show it.")
    return {slot: choose_profile(slot, FACTORY[slot]) for slot in FACTORY}


def select_profiles(image, installed=None, choices=None):
    if choices is None:
        choices = choose_all(image)
    if choices == FACTORY:
        print("Factory selection. Original firmware bytes and version preserved.")
        return profiles(image, choices, None)
    current = int.from_bytes(installed[16:18], "little") if installed else 0
    revision = current - 11900 + 1 if current in REVISIONS else 1
    if revision > 99:
        raise ValueError("Custom revision 99 is installed. No further revision is available in this series")
    print(f"Custom build version 1.19.{revision}")
    image = profiles(image, choices, revision)
    for slot, (protocol, motion) in choices.items():
        kind = ("native gyro on" if motion else "native gyro off") if protocol == "Switch" else ("private USB gyro" if motion else "private gyro off")
        print(f"  {slot}  {protocol}  {kind}")
    return image


def privileged(command):
    subprocess.run((["sudo"] if os.geteuid() else []) + command, check=True)


SG_MAJOR = 21  # SCSI generic character devices, <linux/major.h>


class LoaderChanged(Exception):
    """The loader vanished or its node changed while being prepared. Ask, then look again."""


def loader_path():
    try:
        path = find()
    except SystemExit as error:  # only find()'s own "no loader" exit, nothing else
        raise LoaderChanged(error) from None
    if not re.fullmatch(r"/dev/sg[0-9]+", path):
        raise ValueError("Unexpected loader device path")
    return path


def grant_access(path):
    """chown exactly the sg node verified at path. The O_PATH descriptor, opened without
    privileges, pins that inode; sudo follows it through /proc, so a node replaced after
    the checks is never touched."""
    try:
        held = os.open(path, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        raise LoaderChanged(f"{path} disappeared.") from None
    try:
        node = os.fstat(held)  # a symlink at path is held as the link itself and fails here
        if not stat.S_ISCHR(node.st_mode) or os.major(node.st_rdev) != SG_MAJOR:
            raise ValueError(f"{path} is not a SCSI generic character device")
        if loader_path() != path:
            raise LoaderChanged("The controller reconnected.")
        try:
            current = os.stat(path, follow_symlinks=False)
        except FileNotFoundError:
            raise LoaderChanged(f"{path} disappeared.") from None
        if (current.st_dev, current.st_ino, current.st_rdev) != (node.st_dev, node.st_ino, node.st_rdev):
            raise LoaderChanged(f"{path} was replaced.")
        print(f"Requesting access to {path}. Sudo may ask for your password.")
        privileged(["chown", str(os.getuid()), f"/proc/{os.getpid()}/fd/{held}"])
    finally:
        os.close(held)


def prepare_device():
    if not Path("/sys/module/sg").exists():
        print("Loading the controller's SCSI access module. Sudo may ask for your password.")
        privileged(["modprobe", "sg"])
    while True:
        try:
            path = loader_path()
            if not os.access(path, os.R_OK | os.W_OK):
                grant_access(path)
            if loader_path() != path:
                print("The controller reconnected. Checking its new device.")
                continue
            return path
        except LoaderChanged as error:
            print(error)
            if input("Connect the controller in Set + A upgrade mode, then press Enter (q to cancel): ").strip().lower() == "q":
                raise SystemExit("Cancelled.")


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("updater", nargs="?")
    parser.add_argument("--output", help="Save a new FOT file without connecting to a controller")
    parser.add_argument("--info", action="store_true", help="Show the installed version only")
    args = parser.parse_args(argv)
    if args.info and (args.updater or args.output):
        parser.error("--info cannot be combined with an updater or --output")
    if args.output and Path(args.output).exists():
        raise FileExistsError(f"Output already exists: {args.output}")
    updater = args.updater
    if not args.info and not updater:
        updater = newest_updater()
        if updater is None:
            updater = input(f"No updater in {UPDATERS}. GuliKit updater file (.exe or .zip): ").strip()
            if not updater:
                raise ValueError("An updater file is required")
    image = None
    if updater:
        image = load_updater(updater)
        source = image
        print(f"{updater}: GuliKit image {version(image[0x70:0x84])}, all checksums OK, "
              f"sha256 {sha256(image).hexdigest()}")
        choices = choose_all(image)
        if args.output:
            image = select_profiles(image, None, choices)
            validate_image(source, image)
            print(f"Selected image {version(image[0x70:0x84])}, sha256 {sha256(image).hexdigest()}")
            with open(args.output, "xb") as output:
                output.write(image)
            return print(f"Saved {args.output}.")
        print("Selection done. Flashing starts as soon as the controller is found in upgrade mode "
              "(off, USB cable in, hold Set + A).")
    path = prepare_device()
    fd = os.open(path, os.O_RDWR)
    try:
        installed = scsi(fd, F1)
        if len(installed) != 20:
            raise ValueError("Incomplete installed firmware reply")
        print(f"Controller {path}: installed {version(installed)}")
        if image is None:
            print("Factory slots (installed custom mappings cannot be read back):")
            for slot, ids, name in SLOTS:
                print(f"  {slot:6} {ids}  {name}")
            return
        if installed[:16] != image[0x70:0x80]:
            raise ValueError("The updater's image ID differs from the controller's")
        image = select_profiles(image, installed, choices)
        validate_image(source, image)
        print(f"Flashing {version(image[0x70:0x84])}, sha256 {sha256(image).hexdigest()}")
        try:
            write(image, fd=fd)
        except (KeyboardInterrupt, OSError) as error:
            raise SystemExit("Transfer interrupted and may be incomplete. Check upgrade-mode recovery before using the controller.") from error
    finally:
        os.close(fd)
    print("Transfer finished. Check the controller after it restarts.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, EOFError, curses.error, zipfile.BadZipFile, zlib.error) as error:
        sys.exit(str(error))
    except subprocess.CalledProcessError:
        sys.exit("System access command failed. Flashing did not start.")
    except KeyboardInterrupt:
        sys.exit("\nCancelled.")
