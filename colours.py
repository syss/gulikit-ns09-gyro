"""Read or set the Switch Pro colours of a running NS09 over USB, without flashing (Linux hidraw).

  python3 colours.py /dev/hidrawN                      read the colours
  python3 colours.py /dev/hidrawN 1e1e1e,ff3c28        set body and buttons, grips unchanged
  python3 colours.py /dev/hidrawN 1e1e1e,ff3c28,0ab9e6,ff3c28   body, buttons, left grip, right grip

GuliKit's CPU1 firmware (V1.18 and V1.19) accepts a vendor command on the Switch Pro type's USB
output report 0x80: subcommand 0xF8, magic DF 21 37, a CRC-8, then the 12 colour bytes. It
replaces the colours the controller reports in SPI 0x6050 at once. It also writes them to the
settings area at offset 0x4B3, but the firmware never reads that back: the colours return to the
firmware's own at the next power-on. Hosts read the colours when the controller connects, so
reconnect it (or rebind hid-nintendo) to see them. Only the USB Switch Pro type answers.
"""
import os
import select
import stat
import sys
from pathlib import Path

GET, SET = 0xC0, 0x89
MAGIC = bytes([0xDF, 0x21, 0x37])
REPORT = 64  # report ID 0x80 and 63 bytes, as the Switch Pro HID descriptor declares


def crc8_table():
    table = []
    for byte in range(256):
        crc = byte
        for _ in range(8):
            crc = (crc << 1 ^ 0x07 if crc & 0x80 else crc << 1) & 0xff
        table.append(crc)
    return table


TABLE = crc8_table()  # the firmware's table at XCOD 0x43d24 (V1.19)


def command(kind, data=b""):
    """Report 0x80 0xF8 as the firmware checks it: CRC-8 (poly 7, start 0xAF) over bytes 1..15 and 17.., skipping 16."""
    count = len(data) + 1
    packet = bytearray(REPORT)
    packet[0:2] = b"\x80\xf8"
    packet[11:14] = MAGIC
    packet[14] = kind
    packet[15] = count
    packet[17:17 + len(data)] = data
    crc, index = 0xAF, 1
    for _ in range(count + 14):
        crc = TABLE[crc ^ packet[index]]
        index = 17 if index == 15 else index + 1
    packet[16] = crc
    return bytes(packet)


def parse_reply(report):
    """The 12 colour bytes from an input report 0x81 0xF8, or None."""
    if len(report) < 32 or report[0] != 0x81 or report[1] != 0xF8:
        return None
    at = report.find(MAGIC)
    if at < 0 or report[at + 4:at + 6] != bytes([9, 12]):
        return None
    return report[at + 6:at + 18]


def parse_colours(text, current):
    parts = [part.strip().lstrip("#") for part in text.split(",")]
    if len(parts) not in (2, 4) or not all(len(part) == 6 for part in parts):
        raise ValueError("Colours: BODY,BUTTONS[,LEFTGRIP,RIGHTGRIP] as six hex digits each")
    return bytes.fromhex("".join(parts)) + current[len(parts) * 3:]


def check_device(fd):
    node = os.fstat(fd)
    if not stat.S_ISCHR(node.st_mode):
        raise ValueError("Expected a hidraw device node")
    uevent = Path(f"/sys/class/hidraw/hidraw{os.minor(node.st_rdev)}/device/uevent").read_text()
    if "HID_ID=0003:0000057E:00002009" not in uevent:
        raise ValueError("Expected a wired Switch Pro type (057e:2009). Select a mode set to Switch Pro.")


def exchange(fd, packet, timeout=1.0):
    os.write(fd, packet)
    end = timeout
    while end > 0:
        ready, _, _ = select.select([fd], [], [], 0.05)
        end -= 0.05
        if ready:
            colours = parse_reply(os.read(fd, 64))
            if colours is not None:
                return colours
    raise RuntimeError("No colour reply. Check the Switch Pro type, USB and CPU1 V1.18 or V1.19")


def show(colours):
    names = ("body", "buttons", "left grip", "right grip")
    return "  ".join(f"{name} {colours[i * 3:i * 3 + 3].hex()}" for i, name in enumerate(names))


def main(argv):
    if len(argv) not in (1, 2):
        sys.exit(__doc__)
    fd = os.open(argv[0], os.O_RDWR | os.O_NOFOLLOW)
    try:
        check_device(fd)
        current = exchange(fd, command(GET))  # only a GuliKit CPU1 answers; nothing is set otherwise
        print("Now:", show(current))
        if len(argv) == 2:
            wanted = parse_colours(argv[1], current)
            print("Set:", show(exchange(fd, command(SET, wanted))))
            print("Reconnect the controller so the host reads the new colours. They last until power-off.")
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(str(error))
