"""Execute isolated V1.18/V1.19 RV32 routines against recorded descriptors and synthetic input."""
import ctypes
import json
import socket
import sys
from binascii import crc32, crc_hqx
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack_from

from unicorn import Uc, UC_ARCH_RISCV, UC_HOOK_CODE, UC_MODE_RISCV32, UC_PROT_READ, UC_PROT_WRITE
from unicorn.riscv_const import (
    UC_RISCV_REG_A0 as A0, UC_RISCV_REG_A1 as A1, UC_RISCV_REG_A2 as A2,
    UC_RISCV_REG_PC as PC, UC_RISCV_REG_RA as RA,
    UC_RISCV_REG_SP as SP, UC_RISCV_REG_S0 as S0, UC_RISCV_REG_S2 as S2,
)

from cpu1 import check, container, encode, patch, switch_pro
from linux_gyro import calibrated, serve
from loader import commands, version

BASE = 0x10000000
# Physical selector, USB dispatch, Bluetooth selector, VID/PID, USB input length
MODES = {
    "Switch": (6, 89, 6, "057e:2009", 64),
    "X": (3, 91, 1, "045e:028e", 20),
    "A": (1, 90, 1, "0079:181c", 9),
    "D": (2, 92, 2, "0079:0122", 8),
}
EP0 = 0x11cd0
BUFFER = 0x11c8c


def check_image(fot, code, resources, modified, folder):
    assert encode(fot, code) == fot
    image = encode(fot, modified)
    assert check(image) == (modified, resources)
    assert image[0x70:0x88] == fot[0x70:0x88] and image[0x58400:] == fot[0x58400:]
    assert image[0x88:0x8a] != fot[0x88:0x8a]
    for offset in (0x88, 0x800, 0x58400, 0x58600, 0x593ff):
        broken = bytearray(image)
        broken[offset] ^= 1
        try:
            check(broken)
        except ValueError:
            continue
        raise AssertionError(f"accepted damage at {offset:#x}")
    changed = sum(a != b for a, b in zip(image[:0x58400], fot[:0x58400]))
    print(f"PASS stock round trip, gyro CRCs, unchanged ID, version, settings and XRES, "
          f"{changed} container bytes differ. Corruption rejected.")
    capture = folder / "loader-usbmon.txt"
    if not capture.exists():
        return
    sent = []  # (CDB, first 32 bytes of OUT data) per CBW, as usbmon truncates
    for line in capture.read_text().splitlines():
        f = line.split()
        if f[2] == "S" and f[3].startswith("Bo") and "=" in f:
            data = bytes.fromhex("".join(f[f.index("=") + 1:]))
            if data[:4] == b"USBC":
                sent.append([data[15:15 + data[14]], None])
            elif sent and sent[-1][1] is None:
                sent[-1][1] = data
    sent = [c for c in sent if c[0][0] in (0xf0, 0xf1, 0xf2)]
    ours = [[cdb, data[:32] if data else None] for cdb, data in commands(fot)]
    # The controller restarted after the last block, before GuliKit's updater asked for the final status.
    assert len(sent) == 1 + 714 + 1
    assert [cdb for cdb, _ in sent] == [cdb for cdb, _ in ours[:-1]]
    print("PASS recorded loader command order: F1, first F0, F2, remaining 713 F0 blocks.")
    if unpack_from("<H", fot, 0x80)[0] == 118:  # The recording contains V1.18 firmware bytes.
        assert sent == ours[:-1]
        print("PASS V1.18 payload prefixes match usbmon.")


class Machine:
    def __init__(self, code):
        self.latch = {0x44200: 0x1758a, 0x44400: 0x1759e}[len(code)]
        u = self.u = Uc(UC_ARCH_RISCV, UC_MODE_RISCV32)
        u.mem_map(0, 0x1000, UC_PROT_READ)  # idle status register at 0x6c8
        u.mem_map(BASE, 0x45000)
        u.mem_write(BASE, code)
        u.mem_map(0x10000, 0x10000)
        u.mem_map(0x50000, 0x7000)
        u.mem_map(0x84000, 0x1000)
        u.mem_write(EP0 + 8, pack("<I", BUFFER))
        u.mem_write(EP0 + 20, pack("<H", 18))
        for start, end, dest in [(0x200, 0x3c00, 0x14400), (0x3c00, 0x7200, 0x50000),
                                 (0x7200, 0x9e00, 0x54000)]:
            u.mem_write(dest, code[start:end])

    def run(self, start, stop=0x1f000):
        u = self.u
        u.reg_write(SP, 0x10bf0)
        u.reg_write(RA, 0x1f000)
        # A previous run may have translated straight through this stop address.
        u.ctl_remove_cache(stop, stop + 4)
        try:
            u.emu_start(start, stop, count=5000)
        except Exception as exc:
            raise RuntimeError(f"stopped at {u.reg_read(PC):#x}") from exc
        assert u.reg_read(PC) == stop, hex(u.reg_read(PC))

    def select(self, mode, expected=None):
        selector = MODES[mode][0]
        _, usb, bt, _, _ = MODES[expected or mode]
        self.u.mem_write(0x11017, b"\0")
        self.u.mem_write(0x112ea, b"\1")
        self.u.mem_write(0x11688, bytes(29) + bytes([selector, 0, 0, 0xcc]))
        self.run(0x54c52, 0x54296)  # stop before hardware reconfiguration
        self.u.mem_write(0x11017, b"\1")
        assert self.u.mem_read(0x112d2, 1)[0] == self.u.mem_read(self.latch, 1)[0] == selector
        assert self.u.mem_read(0x11011, 1)[0] == usb
        assert self.u.mem_read(0x11235, 1)[0] == bt

    def transfer(self):
        return bytes(self.u.mem_read(self.u.reg_read(A1), self.u.reg_read(A2)))

    def radio(self):
        # Skip both storage reads. Compare offsets and lengths only.
        reads = []
        def skip_read(u, address, size, data):
            reads.append((u.reg_read(A1), u.reg_read(A2)))
            u.reg_write(PC, u.reg_read(RA))

        u = self.u
        u.reg_write(S2, 0x12000)  # set by the enclosing function at 0x15bf6
        hook = u.hook_add(UC_HOOK_CODE, skip_read, begin=BASE + 0x1a11c, end=BASE + 0x1a11c)
        try:
            self.run(BASE + 0x15cda, BASE + 0x15d04)
        finally:
            u.hook_del(hook)
        self.run(BASE + 0x1395c)
        name = bytes(u.mem_read(u.reg_read(A0), 32)).split(b"\0", 1)[0].decode()
        return (u.mem_read(0x11235, 1)[0], name), reads

    def address(self, factory=bytes.fromhex("98b6e9123456")):
        """The Bluetooth address the getter at 0x13990 returns, outside factory test mode."""
        def memcpy(u, address, size, data):  # ROM routine at 0x84044, then its ret
            u.mem_write(u.reg_read(A0), bytes(u.mem_read(u.reg_read(A1), u.reg_read(A2))))

        u = self.u
        u.mem_write(0x84044, bytes.fromhex("8280"))  # ret
        test_mode = bytes(u.mem_read(0x11017, 1))
        u.mem_write(0x10c5f, factory)
        u.mem_write(0x11017, b"\0")
        hook = u.hook_add(UC_HOOK_CODE, memcpy, begin=0x84044, end=0x84044)
        try:
            u.reg_write(A0, 0x10b00)
            self.run(BASE + 0x13990)
        finally:
            u.hook_del(hook)
            u.mem_write(0x11017, test_mode)
        return bytes(u.mem_read(0x10b00, 6))

    def descriptor(self, kind, index=0):
        length = 18 if kind == 1 else 255
        self.u.mem_write(EP0 + 32, pack("<BBHHH", 0x80, 6, kind << 8 | index, 0, length))
        self.run(BASE + (0xfbd8 if kind == 0x22 else 0xf8da), BASE + 0xf884)
        return self.transfer()

    def motion(self, enabled, length=18, lang=0x409, request=0x80):
        u = self.u
        u.mem_write(EP0 + 32, pack("<BBHHH", request, 6, 0x347, lang, length))
        u.mem_write(BUFFER, b"\xaa" * 64)
        if not enabled:
            self.run(BASE + 0xf8da)
            assert u.reg_read(A0) == 0 and u.mem_read(BUFFER, 64) == b"\xaa" * 64
            return
        self.run(BASE + 0xf8da, 0x84044)
        assert u.reg_read(A0) == BUFFER and u.reg_read(A1) == BUFFER + 32
        assert u.reg_read(A2) == min(length, 18)
        assert u.mem_read(BUFFER, 32) == b"\xaa" * 32
        assert u.mem_read(BUFFER + 50, 14) == b"\xaa" * 14
        return self.transfer()

    def report(self, mode, controls, rates):
        u = self.u
        u.mem_write(0x112ea, b"\1")
        u.mem_write(0x11688, pack(">6h", 37, -91, 1024, *rates))
        self.run(0x54c40, 0x84044)
        assert (u.reg_read(A0), u.reg_read(A1), u.reg_read(A2)) == (0x11334, 0x11688, 12)
        u.mem_write(0x11334, self.transfer())  # ROM memcpy
        self.run(0x54c52, 0x54c6e)  # process frame, update counter and sensor history
        # Set known button, hat, stick and trigger inputs at the builder boundary.
        u.mem_write(0x1124c, controls)
        u.mem_write(0x11028, pack("<4H", *(v * 257 for v in controls[6:10])))
        u.mem_write(0x1100d, bytes([controls[2] & 7]))
        u.mem_write(0x10fe6, b"\0")
        if mode == "Switch":
            # The stock 0x30 builder toggles bits in the emulated status registers.
            u.mem_protect(0, 0x1000, UC_PROT_READ | UC_PROT_WRITE)
            self.run(0x546de, 0x548dc)  # buttons, sticks and 36-byte motion history
            u.mem_protect(0, 0x1000, UC_PROT_READ)
        else:
            self.run(0x54cda, 0x54cb0)  # X or A/D builder
            assert u.mem_read(0x10fe6, 1) == b"\x01"
        u.reg_write(S0, 0x18000)
        u.mem_write(0x18008, pack("<I", 0x18100))
        self.run(0x14c34, 0x84044)  # stop at ROM memcpy
        return self.transfer()


def compare_captures(folder, mode, device, config, hid):
    _, _, _, identity, length = MODES[mode]
    vid, pid, version = unpack_from("<HHH", device, 8)
    assert f"{vid:04x}:{pid:04x}" == identity
    if not (folder / "modes.jsonl").exists():
        return "identity only, no USB captures supplied"
    if mode != "X":
        rows = map(json.loads, (folder / "modes.jsonl").read_text().splitlines())
        seen = {bytes.fromhex(r["report_descriptor"]) for r in rows if "report_descriptor" in r
                and r.get("usb", {}).get("idProduct") == f"{pid:04x}"
                and r["usb"]["idVendor"] == f"{vid:04x}" and r["usb"]["bcdDevice"] == f"{version:04x}"}
        assert seen == {hid}, mode
        assert unpack_from("<H", config, 25)[0] == len(hid)
    if mode == "Switch":
        return "recorded ID, revision and HID"
    lines = (folder / (mode + ".txt")).read_text().splitlines()
    assert bytes.fromhex(lines[0].split()[3]) == device + config, mode
    packets, rotation = [], []
    rotating = False
    for row in lines[1:]:
        if row.startswith("#"):
            rotating = row.startswith("# Rotate on all three axes")
            continue
        packet = bytes.fromhex(row.split()[3])
        packets.append(packet)
        if rotating:
            rotation.append(packet)
    assert packets and all(len(p) == length for p in packets)
    assert rotation and len(set(rotation)) == 1
    if mode == "X":
        assert all(p[14:] == bytes(6) for p in packets)
    return f"device+config matched, {len(packets)} reports, {len(rotation)} identical on rotation"


def check_transitions(code):
    for mode in ("X", "A"):
        trial = Machine(code)
        for slot in ("D", mode, "D", mode):
            trial.select(slot, "X" if slot == "D" else slot)
            trial.motion(True)
            for address in (0x112d2, trial.latch):
                trial.u.mem_write(address, bytes([MODES[mode if slot == "D" else "D"][0]]))
                trial.motion(False)
                trial.u.mem_write(address, bytes([MODES[slot][0]]))
    print("PASS gyro on D at startup and through D-X-D-X and D-A-D-A; stale frame or latched mode rejected.")


def check_xinput(original, modified):
    xbox, d = Machine(original), Machine(modified)
    xbox.select("X")
    d.select("D", "X")
    for i in range(256):
        controls = bytearray(11)
        controls[:3] = (1 << (i % 24)).to_bytes(3, "little")
        controls[4:10] = bytes([i, 255 - i, i, 255 - i, i ^ 128, i ^ 127])
        expected = xbox.report("X", bytes(controls), (0, 0, 0))
        actual = d.report("D", bytes(controls), (i, -i, i * 2))
        assert actual == expected and actual[4:6] == controls[4:6]
        d.motion(True)
    print("PASS D vs stock X, 256 trigger levels, stick sweeps and 24 input bits, gyro read answered.")


def check_linux(modified, decode):
    machine = Machine(modified)
    machine.select("X")
    raw = (ctypes.c_int16 * 4)()

    def frames():
        # A nonzero stationary bias, duplicate and counter wrap precede the test turn.
        machine.u.mem_write(0x11010, b"\xf0")
        for i in range(101):
            rates = (10, -20, 30) if i < 100 else (110, -220, -270)
            machine.report("X", bytes(11), rates)
            reply = machine.motion(True)
            assert decode(reply, len(reply), raw)
            yield tuple(raw)
            if i == 50:
                yield tuple(raw)

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server, \
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        server.bind(("127.0.0.1", 0))
        client.connect(server.getsockname())
        client.settimeout(1)

        def request(kind, body):
            datagram = pack("<4sHHIII", b"DSUC", 1001, len(body) + 4, 0, 5, kind) + body
            return datagram[:8] + pack("<I", crc32(datagram)) + datagram[12:]

        def receive(kind, length):
            data = client.recv(256)
            assert len(data) == length and data[:8] == pack("<4sHH", b"DSUS", 1001, length - 16)
            assert unpack_from("<I", data, 16)[0] == kind
            assert unpack_from("<I", data, 8)[0] == crc32(data[:8] + bytes(4) + data[12:])
            return data

        client.send(request(0x100000, b"")[:-1] + b"\xff")  # bad CRC
        client.send(request(0x100000, b""))
        client.send(request(0x100001, pack("<I4B", 4, 0, 1, 2, 3)))
        client.send(request(0x100002, b"\1" + bytes(7)))
        serve(server, calibrated(frames()))
        assert receive(0x100000, 24)[20:] == pack("<H2x", 1001)
        for slot in range(4):
            info = receive(0x100001, 32)
            assert info[20] == slot and info[21] == (2 if slot == 0 else 0)
        data = receive(0x100002, 100)
        assert data[31] == 1 and data[36:40] == bytes(4) and data[40:44] == b"\x80" * 4
        pitch, yaw, roll = unpack_from("<3f", data, 88)
        assert (round(pitch), round(yaw), round(roll)) == (-7, 21, 14)
    print(f"PASS Linux loopback DSU, 100 bias samples, pitch/yaw/roll {pitch:.2f} {yaw:.2f} {roll:.2f} deg/s")


def check_update(code, installed, candidate, expected):
    """Run the V1.19 F1 reader and header decision with simulated flash and ROM."""
    machine = Machine(code)
    u = machine.u
    u.mem_write(0x880, installed[0x6c:0x70])

    def stub(u, address, size, data):
        dest, src, count = (u.reg_read(reg) for reg in (A0, A1, A2))
        if address == 0x156b8:
            assert (src, count) in ((0xc4, 16), (0xe4, 4), (0, 512), (512, 512))
            u.mem_write(dest, installed[0x58400 + src:0x58400 + src + count])
        elif address == 0x84044:
            u.mem_write(dest, bytes(u.mem_read(src, count)))
        elif address == 0x84078:
            u.reg_write(A0, crc_hqx(u.mem_read(dest, src), count))

    for address in (0x156b8, 0x84044, 0x84078, 0x84184):  # last is debug output
        u.mem_write(address, b"\x82\x80")  # ret
        u.hook_add(UC_HOOK_CODE, stub, begin=address, end=address)
    machine.run(BASE + 0x111ca, BASE + 0x111d6)
    reply = bytes(u.mem_read(0x11484, 20))
    assert reply == installed[0x70:0x84]
    u.mem_write(0x18000, candidate[:512])
    u.reg_write(A0, 0x18000)
    machine.run(BASE + 0x1ae66)
    assert u.reg_read(A0) == expected
    assert u.mem_read(0x1ce04, 1)[0] == (0 if expected else 1)
    print(f"PASS F1 {version(reply)} -> {version(candidate[0x70:0x84])} header "
          f"{'accepted' if expected else 'declined as unchanged'}")


def check_switch(fot, code, resources, gyro):
    first, second = (switch_pro(fot, n) for n in (1, 2))
    modified, res = check(first)
    assert res == resources and check(second) == (modified, resources)
    assert version(first[0x70:0x84]) == "1.19.1" and version(second[0x70:0x84]) == "1.19.2"
    assert first[0x70:0x80] == fot[0x70:0x80]
    for start, end in ((0x58400, 0x584e4), (0x584e8, 0x584ff), (0x58500, len(fot))):
        assert first[start:end] == fot[start:end]
    stock, trial = Machine(code), Machine(modified)
    stock.select("Switch")
    radio, _ = stock.radio()
    assert radio == (6, "Pro Controller")
    for mode in ("D", "X", "A", "Switch", "X", "D"):
        trial.select(mode, "Switch")
        original = Machine(code)
        original.select(mode)
        assert trial.radio() == (radio, original.radio()[1])
        for kind in (1, 2, 0x22):
            assert trial.descriptor(kind) == stock.descriptor(kind)
        for index in range(4):
            assert trial.descriptor(3, index) == stock.descriptor(3, index)
        trial.motion(False)
        for i in range(24):
            controls = (1 << i).to_bytes(3, "little") + bytes([i * 10, 255 - i * 10] * 4)
            rates = (i, -i * 100, i * 30)
            report = trial.report("Switch", controls, rates)
            assert report == stock.report("Switch", controls, rates)
            assert len(report) == 64 and report[0] == 0x30
            assert report[19:25] == pack("<hhh", -rates[1], rates[0], rates[2])
    print("PASS Switch Pro D-X-A-Switch-X-D, stock descriptors, pairing slots and 144 native 0x30 reports.")
    check_update(gyro, fot, first, True)  # earlier gyro build retained stock settings
    check_update(modified, first, second, True)
    check_update(modified, second, first, True)
    check_update(modified, first, first, False)
    check_update(modified, first, fot, True)


def verify(path, folder):
    if not __debug__:
        raise RuntimeError("verification requires assertions")
    fot = container(path)
    code, resources = check(fot)
    for label, blob in [("XCOD", code), ("XRES", resources)]:
        print(label, len(blob) // 512, "block CRCs and round trips OK", sha256(blob).hexdigest())
    decode = ctypes.CDLL("./motion.so").decode_motion
    decode.argtypes = [ctypes.c_char_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_int16)]
    decode.restype = ctypes.c_bool
    sample = (ctypes.c_int16 * 4)()
    modified = patch(code)
    check_image(fot, code, resources, modified, folder)
    if fot[0x80] == 119:
        check_switch(fot, code, resources, modified)
    check_transitions(modified)
    check_xinput(code, modified)
    check_linux(modified, decode)
    stock, trial = Machine(code), Machine(modified)
    xbox = Machine(code)
    xbox.select("X")
    xbox_radio, xbox_reads = xbox.radio()
    for mode, (selector, usb, bt, identity, length) in MODES.items():
        stock.select(mode)
        profile = "X" if mode == "D" else mode
        trial.select(mode, profile)
        stock_radio, reads = stock.radio()
        assert stock_radio[0] == bt
        trial_radio, trial_reads = trial.radio()
        assert trial_radio == (xbox_radio if mode == "D" else stock_radio)
        assert trial_reads == reads and len(reads) == 2
        if mode == "D":
            assert reads != xbox_reads and trial_radio != stock_radio
        device, config = stock.descriptor(1), stock.descriptor(2)
        hid = stock.descriptor(0x22) if mode != "X" else b""
        evidence = compare_captures(folder, mode, device, config, hid)
        reference = xbox if mode == "D" else stock
        assert trial.descriptor(1) == reference.descriptor(1)
        if profile != "X":
            assert trial.descriptor(0x22) == hid
        assert trial.descriptor(2) == reference.descriptor(2)
        for index in range(4):
            assert trial.descriptor(3, index) == reference.descriptor(3, index)
        stock.motion(False)
        enabled = mode != "Switch"
        trial.motion(False, lang=0)
        trial.motion(False, request=0x81)
        for flag in (0x112e9, 0x10fd3):
            trial.u.mem_write(flag, b"\1")
            trial.motion(False)
            trial.u.mem_write(flag, b"\0")
        # Switch report 0x30 carries the frame counter, so both clocks must start together.
        reference.u.mem_write(0x11010, b"\xfe")
        trial.u.mem_write(0x11010, b"\xfe")
        counter = 254
        for controls in [bytes(11), bytes([255] * 11), bytes.fromhex("65 69 03 00 72 8a 7f 80 00 ff 80")]:
            resting = None
            for x, y, z in [(0, 0, 0), (1, 0, 0), (0, -2, 0), (0, 0, 3), (-32767, 32767, -32768)]:
                old, new = [m.report(profile, controls, (x, y, z)) for m in (reference, trial)]
                gyro = pack("<hhh", -y, x, z)  # 0x831e swaps X/Y before negating the first axis.
                assert len(old) == MODES[profile][4] and old == new
                if mode != "Switch":
                    resting = resting or new
                    assert new == resting
                counter = (counter + 1) & 255
                frame = trial.motion(enabled)
                if enabled:
                    assert decode(frame, len(frame), sample)
                    assert tuple(sample) == (counter, -y, x, z)
                    assert not decode(frame, 17, sample)
                    assert not decode(frame[:-1] + b"\0", 18, sample)
                    assert trial.motion(True, 2) == frame[:2]
                    assert trial.motion(True, 255) == frame
                if profile == "X":
                    assert old[4:6] == controls[4:6] and old[14:] == bytes(6)
                elif mode == "A":
                    assert old[7:9] == controls[4:6][::-1]
                elif mode == "Switch":
                    assert new[19:25] == gyro
        print(f"{mode} selector={selector} stock {identity} IN={length} | {evidence}")
        print(f"  trial matches stock {profile} {MODES[profile][3]} IN={len(new)}, extra gyro={enabled}, "
              f"radio={trial_radio}, original pairing slot")
    print("PASS 60 paired synthetic inputs, 45 decoded EP0 samples including counter wrap.")
    print("Original strings 0..3, IMU gate, short reads and invalid replies checked. No device I/O.")


if __name__ == "__main__":
    verify(sys.argv[1], Path(sys.argv[2]))
