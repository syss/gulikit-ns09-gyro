"""Select NS09 CPU1 firmware and profile functions from a vendor updater download.

  python3 firmware.py           installed version (pad in upgrade mode); writes nothing
  python3 firmware.py UPDATER   also read GuliKit's image from UPDATER, the .exe or the downloaded
                                .zip, select profiles and offer to write it
  python3 firmware.py UPDATER --output IMAGE.fot   select and save without a connected pad

Upgrade mode: pad off, USB cable in, hold Set + A. Needs `sudo modprobe sg` and access to the
pad's /dev/sgN. Factory selections reproduce the original image exactly.
"""
import argparse
import os
import sys
from hashlib import sha256

from cpu1 import FACTORY, container, profiles
from loader import F1, find, scsi, version, write

# The four slots of GuliKit's firmware, for reference.
SLOTS = (("Switch", "057e:2009", "Switch Pro Controller"), ("X", "045e:028e", "Xbox 360 (XInput)"),
         ("A", "0079:181c", "Android"), ("D", "0079:0122", "Windows"))


def select_profiles(image):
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
    while True:
        revision = input("Custom build revision [1-99]: ").strip()
        if revision.isdecimal() and 1 <= int(revision) <= 99:
            break
        print("Choose a new revision from 1 to 99 for each changed build.")
    image = profiles(image, choices, int(revision))
    for slot, (protocol, motion) in choices.items():
        kind = "native gyro" if protocol == "Switch" else "private USB gyro" if motion else "private gyro off"
        print(f"  {slot}  {protocol}  {kind}")
    return image


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("updater", nargs="?")
    parser.add_argument("--output", help="Save a new FOT file without connecting to a pad")
    args = parser.parse_args(argv)
    if args.output and not args.updater:
        parser.error("--output requires an updater")
    image = None
    if args.updater:
        image = container(args.updater)
        print(f"{args.updater}: GuliKit image {version(image[0x70:0x84])}, all checksums OK, "
              f"sha256 {sha256(image).hexdigest()}")
        image = select_profiles(image)
        print(f"Selected image {version(image[0x70:0x84])}, sha256 {sha256(image).hexdigest()}")
        if args.output:
            with open(args.output, "xb") as output:
                output.write(image)
            return print(f"Saved {args.output}.")
    path = find()
    if not os.access(path, os.R_OK | os.W_OK):
        sys.exit(f"No access to {path}. Run: sudo chown $USER {path}")
    fd = os.open(path, os.O_RDWR)
    try:
        installed = scsi(fd, F1)
    finally:
        os.close(fd)
    print(f"Pad {path}: installed {version(installed)}")
    if image is None:
        print("Factory slots (installed custom mappings cannot be read back):")
        for slot, ids, name in SLOTS:
            print(f"  {slot:6} {ids}  {name}")
        return
    if installed[:16] != image[0x70:0x80]:
        sys.exit("The image ID differs from the pad's: this updater is for another product. Nothing written.")
    if installed[16:18] == image[0x80:0x82]:
        print("Same version as installed: if the image is identical, the pad answers 'no update' and keeps it.")
    if input(f"Write {version(image[0x70:0x84])} to the pad? [y/N] ").strip().lower() != "y":
        return print("Nothing written.")
    write(image)
    print("Done. Run `python3 firmware.py` in upgrade mode again to see the installed version.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, EOFError) as error:
        sys.exit(str(error))
