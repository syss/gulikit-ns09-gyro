"""Read the raw 33-byte main-controller frame from an NS09 built with the "Debug read" extra (Linux usbfs).

  sudo python3 frame_dump.py                   find the controller, print decoded frames
  sudo python3 frame_dump.py --stats 2000      move both sticks around, then see which bits ever change
  sudo python3 frame_dump.py /dev/bus/usb/BBB/DDD --imu

CPU1 reads this frame from the main controller over I2C (address 0xC0, command AA 25) and builds every
USB and Bluetooth report from it. The extra answers GET_DESCRIPTOR string 0x48 with
[24, 3, counter, frame bytes 12..32] and string 0x49 with [15, 3, counter, frame bytes 0..11].
Works in every mode over USB; the gamepad driver stays attached. Stock firmware refuses both.

Frame layout as CPU1 V1.18/V1.19 parse it (RAM 0x54000):
  0..11  motion, six big-endian int16 (accelerometer, gyro)
  12..19 sticks LX, LY, RX, RY as little-endian 16-bit words; stock CPU1 keeps bits 4..11 only
  20, 22 not read by CPU1          21, 23 ZL and ZR analog (above 32 also sets ZL/ZR)
  24     A B X Y L R ZL ZR (bits 0..7)
  25     RS LS - + HOME Capture (bits 0..5), bits 6..7 not read
  26     D-pad code in bits 0..3 (table at XCOD 0x40e34), bits 4..7 not read
  27..28 battery, big-endian; CPU1 levels: >620 full, >581 normal, else low
  29     mode: 6 Switch, 3 X, 1 A, 2 D      30 read at 0x16164, meaning unknown      31 not read
  32     0xCC when the frame is complete
"""
import argparse
import ctypes
import fcntl
import os
import sys
import time
from pathlib import Path
from struct import unpack_from

IDS = {("057e", "2009"), ("045e", "028e"), ("0079", "181c"), ("0079", "0122")}
BUTTONS = (("A", "B", "X", "Y", "L", "R", "ZL", "ZR"), ("RS", "LS", "-", "+", "HOME", "Capture", "?6", "?7"))
MODES = {6: "Switch", 3: "X", 1: "A", 2: "D"}


class CtrlTransfer(ctypes.Structure):
    _fields_ = [("bRequestType", ctypes.c_uint8), ("bRequest", ctypes.c_uint8), ("wValue", ctypes.c_uint16),
                ("wIndex", ctypes.c_uint16), ("wLength", ctypes.c_uint16), ("timeout", ctypes.c_uint32),
                ("data", ctypes.c_void_p)]


USBDEVFS_CONTROL = (3 << 30) | (ctypes.sizeof(CtrlTransfer) << 16) | (ord("U") << 8)


def read_string(fd, index, length):
    buffer = ctypes.create_string_buffer(length)
    transfer = CtrlTransfer(0x80, 6, 0x300 | index, 0x0409, length, 200, ctypes.cast(buffer, ctypes.c_void_p))
    got = fcntl.ioctl(fd, USBDEVFS_CONTROL, transfer)
    return buffer.raw[:got]


def inputs(fd):
    """Frame bytes 12..32 and the counter, or None for a torn or refused read."""
    try:
        reply = read_string(fd, 0x48, 24)
    except OSError:
        return None
    if len(reply) != 24 or reply[:2] != b"\x18\x03" or reply[23] != 0xCC:
        return None
    return reply[2], bytes(12) + reply[3:]  # pad so indices match the frame


def motion(fd):
    try:
        reply = read_string(fd, 0x49, 15)
    except OSError:
        return None
    if len(reply) != 15 or reply[:2] != b"\x0f\x03":
        return None
    return reply[2], unpack_from(">6h", reply, 3)


def find_device():
    for device in Path("/sys/bus/usb/devices").iterdir():
        try:
            ids = ((device / "idVendor").read_text().strip(), (device / "idProduct").read_text().strip())
        except OSError:
            continue
        if ids in IDS:
            bus, dev = (int((device / name).read_text()) for name in ("busnum", "devnum"))
            return f"/dev/bus/usb/{bus:03d}/{dev:03d}"
    raise SystemExit("No NS09 USB identity found. Connect it with the cable.")


def decode(frame):
    sticks = unpack_from("<4H", frame, 12)
    pressed = [name for byte, names in zip(frame[24:26], BUTTONS) for bit, name in enumerate(names) if byte >> bit & 1]
    battery = frame[27] << 8 | frame[28]
    return (f"LX {sticks[0]:04x} LY {sticks[1]:04x} RX {sticks[2]:04x} RY {sticks[3]:04x}  "
            f"ZL {frame[21]:3} ZR {frame[23]:3} (b20 {frame[20]:02x} b22 {frame[22]:02x})  "
            f"pad {frame[26] & 15:x}/{frame[26] >> 4:x}  bat {battery}  mode {MODES.get(frame[29], frame[29])}  "
            f"b30 {frame[30]:02x} b31 {frame[31]:02x}  {' '.join(pressed)}")


def stats(fd, count):
    seen, bad, frames = {}, 0, 0
    lows = [set() for _ in range(4)]
    highs = [set() for _ in range(4)]
    while frames < count:
        got = inputs(fd)
        if not got:
            bad += 1
            if bad > count:
                raise SystemExit("Too many refused reads. Is the Debug read extra in the installed firmware?")
            continue
        _, frame = got
        frames += 1
        for i, word in enumerate(unpack_from("<4H", frame, 12)):
            lows[i].add(word & 15)
            highs[i].add(word >> 12)
        for at in (20, 22, 25, 26, 30, 31):
            seen.setdefault(at, set()).add(frame[at])
        time.sleep(0.002)
    print(f"{frames} frames, {bad} torn or refused reads")
    for i, axis in enumerate(("LX", "LY", "RX", "RY")):
        verdict = "real low bits: 12-bit sticks would help" if len(lows[i]) > 1 else "low bits constant"
        print(f"  {axis}: bits 0..3 took {len(lows[i])} values ({verdict}); bits 12..15 took {sorted(highs[i])}")
    for at, values in seen.items():
        print(f"  byte {at}: {len(values)} values {' '.join(f'{v:02x}' for v in sorted(values)[:16])}")


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("device", nargs="?", help="/dev/bus/usb/BBB/DDD, found automatically if left out")
    parser.add_argument("--stats", type=int, metavar="N", help="sample N frames and summarise which bits change")
    parser.add_argument("--imu", action="store_true", help="also print the six motion words (string 0x49)")
    args = parser.parse_args(argv)
    path = args.device or find_device()
    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
    try:
        if inputs(fd) is None and inputs(fd) is None:
            raise SystemExit("String 0x48 refused: the installed firmware lacks the Debug read extra.")
        if args.stats:
            print("Move both sticks through their whole range and press the buttons...")
            return stats(fd, args.stats)
        previous = None
        while True:
            got = inputs(fd)
            if got and got[1] != previous:
                previous = got[1]
                line = f"{got[0]:3} {decode(got[1])}"
                if args.imu and (imu := motion(fd)):
                    line += f"  acc {imu[1][:3]} gyro {imu[1][3:]}"
                print(line, flush=True)
            time.sleep(0.01)
    except KeyboardInterrupt:
        pass
    finally:
        os.close(fd)


if __name__ == "__main__":
    main(sys.argv[1:])
