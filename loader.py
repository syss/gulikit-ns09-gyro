"""Linux client for the NS09 CPU1 upgrade-mode loader (USB 8087:1024, SCSI "Gamepad Updater").

  python3 loader.py info                  read the installed image ID and version; writes nothing
  python3 loader.py build UPDATER OUT     gyro image for V1.18 or V1.19 (make overlays first)
  python3 loader.py build UPDATER OUT --stock    GuliKit's own image, from the V1.18 or V1.19 updater
  python3 loader.py build UPDATER OUT --switch-pro N   all slots Switch Pro, V1.19.N (1–99)
  python3 loader.py write IMAGE --yes     flash a complete FOT image

Upgrade mode: controller off, USB cable in, hold Set + A. The vendor commands need the SCSI
generic node: `sudo modprobe sg`, then read/write access to the controller's /dev/sgN.
The loader is part of the CPU1 firmware it replaces: an image that does not boot also
takes upgrade mode with it.
"""
import ctypes
import errno
import fcntl
import os
import sys
import time
from hashlib import sha256
from pathlib import Path

from cpu1 import BLOCK, check, container, encode, patch, switch_pro

# CDBs exactly as GuliKit's updater sent them. Bytes 6-9 are leftover stack bytes there
# (drive letter, stack cookie); the loader reads only the opcode.
F0 = bytes.fromhex("f00000000000bf00f100")  # OUT: next 512-byte block of the container
F1 = bytes.fromhex("f10000000000808d4600")  # IN 20: image ID (16) + version (u16) of the installed header
F2 = bytes.fromhex("f200000000000000fe4f")  # IN 20: status, byte 0 = error code
SG_IO = 0x2285


class SgIoHdr(ctypes.Structure):  # <scsi/sg.h>, 88 bytes on x86_64
    _fields_ = [("interface_id", ctypes.c_int), ("dxfer_direction", ctypes.c_int),
                ("cmd_len", ctypes.c_ubyte), ("mx_sb_len", ctypes.c_ubyte), ("iovec_count", ctypes.c_ushort),
                ("dxfer_len", ctypes.c_uint), ("dxferp", ctypes.c_void_p), ("cmdp", ctypes.c_void_p),
                ("sbp", ctypes.c_void_p), ("timeout", ctypes.c_uint), ("flags", ctypes.c_uint),
                ("pack_id", ctypes.c_int), ("usr_ptr", ctypes.c_void_p), ("status", ctypes.c_ubyte),
                ("masked_status", ctypes.c_ubyte), ("msg_status", ctypes.c_ubyte), ("sb_len_wr", ctypes.c_ubyte),
                ("host_status", ctypes.c_ushort), ("driver_status", ctypes.c_ushort), ("resid", ctypes.c_int),
                ("duration", ctypes.c_uint), ("info", ctypes.c_uint)]


def commands(image):
    """GuliKit's sequence: version, every block, status after the first and after the last block."""
    yield F1, None
    for at in range(0, len(image), BLOCK):
        yield F0, image[at:at + BLOCK]
        if at == 0:
            yield F2, None
    yield F2, None


def scsi(fd, cdb, data=None, tries=10):
    """One vendor command. Retried like GuliKit's DeviceUsb.dll: up to 10 tries, 20 ms apart."""
    for left in range(tries - 1, -1, -1):
        try:
            return once(fd, cdb, data)
        except OSError as e:
            if not left or e.errno == errno.ENODEV:  # the DLL does not retry a vanished device either
                raise
            time.sleep(0.02)


def once(fd, cdb, data):
    buf = ctypes.create_string_buffer(data, len(data)) if data else ctypes.create_string_buffer(20)
    cmd, sense = ctypes.create_string_buffer(cdb, len(cdb)), ctypes.create_string_buffer(32)
    h = SgIoHdr(interface_id=ord("S"), dxfer_direction=-2 if data else -3, cmd_len=len(cdb), mx_sb_len=32,
                dxfer_len=len(buf), dxferp=ctypes.addressof(buf), cmdp=ctypes.addressof(cmd),
                sbp=ctypes.addressof(sense), timeout=10000)
    fcntl.ioctl(fd, SG_IO, h)
    if h.status or h.host_status or h.driver_status:
        raise OSError(f"SCSI {cdb[0]:#x} failed: status {h.status:#x} host {h.host_status:#x} "
                      f"driver {h.driver_status:#x} sense {sense.raw[:h.sb_len_wr].hex()}")
    return b"" if data else buf.raw[:len(buf) - h.resid]


def find():
    for node in sorted(Path("/sys/class/scsi_generic").glob("sg*")):
        dev = node / "device"
        if ((dev / "vendor").read_text().strip(), (dev / "model").read_text().strip()) == ("Gamepad", "Updater"):
            return f"/dev/{node.name}"
    sys.exit("No loader found: controller in upgrade mode (off, USB, Set + A) and `sudo modprobe sg`?")


def version(reply):
    v = int.from_bytes(reply[16:18], "little")
    if v > 9999:  # custom build: 11801 -> 1.18.1
        return f"{v // 10000}.{v // 100 % 100}.{v % 100}"
    return f"{v // 100}.{v % 100:02d}"


def info():
    path = find()
    fd = os.open(path, os.O_RDWR)
    reply = scsi(fd, F1)
    print(f"{path}: image ID {reply[:16].hex()} version {version(reply)} ({reply.hex()})")


def write(image, fd=None):
    check(image)  # every block and header CRC must hold before anything is sent
    if fd is None:
        with open(find(), "r+b", buffering=0) as device:
            return write(image, fd=device.fileno())
    reply = scsi(fd, F1)
    if len(reply) != 20:
        raise ValueError("Incomplete installed firmware reply")
    if reply[:16] != image[0x70:0x80]:
        sys.exit(f"Controller reports image ID {reply[:16].hex()}, not this container's {image[0x70:0x80].hex()}")
    print(f"Controller: installed {version(reply)}, writing {version(image[0x70:0x84])} {sha256(image).hexdigest()}")
    steps = list(commands(image))[1:]
    for n, (cdb, data) in enumerate(steps[:-1]):
        try:
            reply = scsi(fd, cdb, data)
        except OSError as e:
            if n == len(steps) - 2 and e.errno == errno.ENODEV:
                # The loader restarts the controller inside the last block, before its SCSI status.
                return print("\nController restarted after the last block, as it does with GuliKit's updater.")
            if cdb != F2:
                raise
            # GuliKit's updater ignores a failed status read here (it stalled in the capture).
            print(f"\nStatus after block 0 unreadable ({e}), going on as GuliKit's updater does")
            continue
        if reply[:1] not in (b"", b"\0"):  # GuliKit's updater stops on a non-zero status byte
            why = {1: "no update, settings checksums match even if the program differs",
                   7: "a download already started in this upgrade-mode session; double-click Mode, "
                      "enter upgrade mode again and retry"}.get(reply[0], "see README")
            sys.exit(f"Loader reported error {reply[0]} after block 0 ({why}); nothing more was sent")
        print(f"\r{n + 1}/{len(steps) - 1}", end="", flush=True)
    try:
        reply = scsi(fd, F2, tries=1)
        print(f"\nFinal status {reply.hex() or 'empty'}")
    except OSError as e:  # the loader restarts the controller right after the last block
        print(f"\nController left upgrade mode after the last block ({e}), as with GuliKit's updater.")


def main(argv):
    if argv[:1] == ["info"] and len(argv) == 1:
        return info()
    if argv[:1] == ["build"] and len(argv) >= 3:
        fot = container(argv[1])
        match argv[3:]:
            case []:
                image = encode(fot, patch(check(fot)[0]))
            case ["--stock"]:
                image = fot
            case ["--switch-pro", revision] if revision.isdecimal() and 1 <= int(revision) <= 99:
                image = switch_pro(fot, int(revision))
            case _:
                sys.exit(__doc__)
        check(image)
        Path(argv[2]).write_bytes(image)
        return print(f"{argv[2]}: {len(image)} bytes, sha256 {sha256(image).hexdigest()}")
    if argv[:1] == ["write"] and argv[2:] == ["--yes"]:
        return write(Path(argv[1]).read_bytes())
    sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
