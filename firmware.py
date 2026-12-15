"""Show the NS09's CPU1 firmware version and write GuliKit's own firmware from an updater download.

  python3 firmware.py           installed version (pad in upgrade mode); writes nothing
  python3 firmware.py UPDATER   also read GuliKit's image from UPDATER, the .exe or the downloaded
                                .zip of any version, check it and offer to write it

Upgrade mode: pad off, USB cable in, hold Set + A. Needs `sudo modprobe sg` and access to the
pad's /dev/sgN. The image is written exactly as it is in GuliKit's updater.
"""
import os
import sys
from hashlib import sha256

from cpu1 import container
from loader import F1, find, scsi, version, write

# The four slots of GuliKit's firmware, for reference.
SLOTS = (("Switch", "057e:2009", "Switch Pro Controller"), ("X", "045e:028e", "Xbox 360 (XInput)"),
         ("A", "0079:181c", "Android"), ("D", "0079:0122", "Windows"))


def main(argv):
    if len(argv) > 1 or argv[:1] in (["-h"], ["--help"]):
        sys.exit(__doc__)
    image = None
    if argv:
        image = container(argv[0])  # raises unless every checksum of the container holds
        print(f"{argv[0]}: GuliKit image {version(image[0x70:0x84])}, all checksums OK, "
              f"sha256 {sha256(image).hexdigest()}")
    path = find()
    if not os.access(path, os.R_OK | os.W_OK):
        sys.exit(f"No access to {path}. Run: sudo chown $USER {path}")
    fd = os.open(path, os.O_RDWR)
    installed = scsi(fd, F1)
    os.close(fd)
    print(f"Pad {path}: installed {version(installed)}")
    print("Slots in GuliKit's firmware:")
    for slot, ids, name in SLOTS:
        print(f"  {slot:6} {ids}  {name}")
    if image is None:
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
    main(sys.argv[1:])
