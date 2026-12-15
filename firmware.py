"""Select NS09 CPU1 firmware and profile functions from a vendor updater download.

  python3 firmware.py           choose an updater, select profiles and flash automatically
  python3 firmware.py UPDATER   select profiles from this .exe or .zip and flash automatically
  python3 firmware.py --info    show the installed version only
  python3 firmware.py UPDATER --output IMAGE.fot   select and save without a connected pad

Upgrade mode: pad off, USB cable in, hold Set + A. Sudo is requested when needed.
Factory selections reproduce the original image exactly.
"""
import argparse
import os
import re
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

from cpu1 import FACTORY, REVISIONS, container, profiles
from loader import F1, find, scsi, version, write

# The four slots of GuliKit's firmware, for reference.
SLOTS = (("Switch", "057e:2009", "Switch Pro Controller"), ("X", "045e:028e", "Xbox 360 (XInput)"),
         ("A", "0079:181c", "Android"), ("D", "0079:0122", "Windows"))


def select_profiles(image, installed=None):
    print("Protocols: 1 Switch Pro (native gyro, digital triggers), 2 Xbox 360, 3 Android, 4 DirectInput")
    print("Private USB gyro on other protocols requires a helper. Standard testers may not show it.")
    protocols = list(FACTORY)
    choices = {}
    for slot in FACTORY:
        default = protocols.index(slot) + 1
        while True:
            answer = input(f"{slot} profile protocol [1-4, default {default}]: ").strip() or str(default)
            if answer in ("1", "2", "3", "4"):
                break
            print("Choose 1, 2, 3 or 4.")
        protocol = protocols[int(answer) - 1]
        motion = protocol == "Switch"
        if not motion:
            while True:
                answer = input(f"{slot} private USB gyro? [y/N]: ").strip().lower()
                if answer in ("", "n", "y"):
                    motion = answer == "y"
                    break
                print("Choose y or n.")
        choices[slot] = (protocol, motion)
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
        kind = "native gyro" if protocol == "Switch" else "private USB gyro" if motion else "private gyro off"
        print(f"  {slot}  {protocol}  {kind}")
    return image


def privileged(command):
    subprocess.run((["sudo"] if os.geteuid() else []) + command, check=True)


def prepare_device():
    if not Path("/sys/module/sg").exists():
        print("Loading the controller's SCSI access module. Sudo may ask for your password.")
        privileged(["modprobe", "sg"])
    while True:
        try:
            path = find()
        except SystemExit as error:
            print(error)
            if input("Connect the pad in Set + A upgrade mode, then press Enter (q to cancel): ").strip().lower() == "q":
                raise SystemExit("Cancelled.")
            continue
        if not re.fullmatch(r"/dev/sg[0-9]+", path):
            raise ValueError("Unexpected loader device path")
        if not os.access(path, os.R_OK | os.W_OK):
            print(f"Requesting access to {path}. Sudo may ask for your password.")
            privileged(["chown", str(os.getuid()), path])
        if find() != path:
            print("The controller reconnected. Checking its new device.")
            continue
        return path


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("updater", nargs="?")
    parser.add_argument("--output", help="Save a new FOT file without connecting to a pad")
    parser.add_argument("--info", action="store_true", help="Show the installed version only")
    args = parser.parse_args(argv)
    if args.info and (args.updater or args.output):
        parser.error("--info cannot be combined with an updater or --output")
    updater = args.updater
    if not args.info and not updater:
        updater = input("GuliKit updater file (.exe or .zip): ").strip()
        if not updater:
            raise ValueError("An updater file is required")
    image = None
    if updater:
        image = container(Path(updater).expanduser())
        print(f"{updater}: GuliKit image {version(image[0x70:0x84])}, all checksums OK, "
              f"sha256 {sha256(image).hexdigest()}")
        if args.output:
            image = select_profiles(image)
            print(f"Selected image {version(image[0x70:0x84])}, sha256 {sha256(image).hexdigest()}")
            with open(args.output, "xb") as output:
                output.write(image)
            return print(f"Saved {args.output}.")
    path = prepare_device()
    fd = os.open(path, os.O_RDWR)
    try:
        installed = scsi(fd, F1)
        if len(installed) != 20:
            raise ValueError("Incomplete installed firmware reply")
        print(f"Pad {path}: installed {version(installed)}")
        if image is None:
            print("Factory slots (installed custom mappings cannot be read back):")
            for slot, ids, name in SLOTS:
                print(f"  {slot:6} {ids}  {name}")
            return
        if installed[:16] != image[0x70:0x80]:
            raise ValueError("The updater's image ID differs from the controller's")
        print("Select all four profiles below. Finishing the selection starts flashing automatically.")
        image = select_profiles(image, installed)
        print(f"Flashing {version(image[0x70:0x84])}, sha256 {sha256(image).hexdigest()}")
        write(image, fd=fd)
    finally:
        os.close(fd)
    print("Transfer finished. Check the controller after it restarts.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, EOFError) as error:
        sys.exit(str(error))
    except subprocess.CalledProcessError:
        sys.exit("System access command failed. Flashing did not start.")
    except KeyboardInterrupt:
        sys.exit("\nCancelled.")
