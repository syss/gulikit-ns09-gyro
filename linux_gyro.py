"""Experimental Linux X motion source. xpad continues to handle all gamepad input."""
import ctypes
import os
import socket
import stat
import sys
import time
from binascii import crc32
from pathlib import Path
from struct import pack, unpack_from

VERSION, PORTS, DATA = 0x100000, 0x100001, 0x100002
SERVER = int.from_bytes(os.urandom(4), "little")
PAD = bytes([0, 2, 2, 1]) + bytes(7)  # slot zero, connected, full gyro, USB
# shortcut: use SDL's default Switch sensitivity until measured NS09 values are available.
COUNTS_PER_DPS = 14.2842


def response(kind, payload):
    packet = bytearray(pack("<4sHHIII", b"DSUS", 1001, len(payload) + 4, 0, SERVER, kind) + payload)
    packet[8:12] = pack("<I", crc32(packet))
    return packet


def serve(sock, samples):
    """Serve one motion-only gamepad over loopback. Fresh samples drive the packet clock."""
    clients = {}
    sock.setblocking(False)
    for count, (pitch, yaw, roll) in enumerate(samples, 1):
        now = time.monotonic_ns() // 1000
        clients = {peer: expiry for peer, expiry in clients.items() if expiry > now}
        for _ in range(16):
            try:
                request, peer = sock.recvfrom(128)
            except BlockingIOError:
                break
            if len(request) < 20 or peer[0] != "127.0.0.1":
                continue
            magic, version, length, check, _, kind = unpack_from("<4sHHIII", request)
            if magic != b"DSUC" or version != 1001 or length + 16 != len(request):
                continue
            if crc32(request[:8] + bytes(4) + request[12:]) != check:
                continue
            body = request[20:]
            if kind == VERSION and not body:
                sock.sendto(response(kind, pack("<H2x", 1001)), peer)  # Dolphin VersionResponse padding
            elif kind == PORTS and 5 <= len(body) <= 8:
                n, = unpack_from("<I", body)
                if 1 <= n <= len(body) - 4:
                    for slot in body[4:4 + n]:
                        if slot < 4:
                            info = PAD + b"\0" if slot == 0 else bytes([slot]) + bytes(11)
                            sock.sendto(response(kind, info), peer)
            elif kind == DATA and len(body) == 8:
                flags, slot, mac = unpack_from("<BB6s", body)
                if flags <= 3 and (not flags & 1 or slot == 0) and (not flags & 2 or mac == PAD[4:10]):
                    if peer in clients or len(clients) < 8:
                        clients[peer] = now + 5_000_000
        if clients:
            # Stick centers and no buttons. Motion is separate from the Xbox controls.
            payload = PAD + pack("<BI4x4B24xQ12x3f", 1, count & 0xffffffff, 128, 128, 128, 128,
                                 now, pitch, yaw, roll)
            packet = response(DATA, payload)
            for peer in clients:
                sock.sendto(packet, peer)


def calibrated(samples):
    """Measure zero-rate bias with the controller still, ignoring repeated frames."""
    rest = []
    previous = None
    changed = time.monotonic()
    for counter, x, y, z in samples:
        if counter == previous:
            if time.monotonic() - changed > 0.25:
                raise RuntimeError("The controller stopped updating motion")
            continue
        previous, changed = counter, time.monotonic()
        if len(rest) < 100:
            rest.append((x, y, z))
            if len(rest) == 100:
                if any(max(axis) - min(axis) > 5 * COUNTS_PER_DPS for axis in zip(*rest)):
                    raise RuntimeError("Motion during calibration. Hold still and restart")
                bias = [sum(axis) / len(rest) for axis in zip(*rest)]
            continue
        # Switch raw axes -> SDL orientation -> DSU pitch up, yaw right, roll right.
        yield ((bias[1] - y) / COUNTS_PER_DPS, (bias[2] - z) / COUNTS_PER_DPS,
               (x - bias[0]) / COUNTS_PER_DPS)


def usb_samples(fd):
    dev = os.fstat(fd)
    if not stat.S_ISCHR(dev.st_mode) or os.major(dev.st_rdev) != 189:
        raise ValueError("Expected a USB device node")
    path = Path("/sys/dev/char") / f"189:{os.minor(dev.st_rdev)}"
    identity = [(path / name).read_text().strip() for name in ("idVendor", "idProduct", "manufacturer")]
    if identity != ["045e", "028e", "ZhiXu"]:
        raise ValueError("Expected the GuliKit controller in the X slot")
    read = ctypes.CDLL(str(Path(__file__).resolve().with_name("motion.so"))).read_motion
    read.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_int16)]
    read.restype = ctypes.c_bool
    sample = (ctypes.c_int16 * 4)()
    while read(fd, sample):
        yield tuple(sample)
        time.sleep(0.01)
    raise RuntimeError("No motion reply. Check X mode, firmware and USB connection")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 linux_gyro.py /dev/bus/usb/BBB/DDD")
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 26760))
            fd = os.open(sys.argv[1], os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                print("Hold still for the first 100 samples", flush=True)
                serve(sock, calibrated(usb_samples(fd)))
            finally:
                os.close(fd)
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        pass
