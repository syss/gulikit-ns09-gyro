"""Execute isolated V1.18 RV32 routines against recorded descriptors and synthetic input."""
import ctypes
import json
import sys
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack_from

from unicorn import Uc, UC_ARCH_RISCV, UC_MODE_RISCV32, UC_PROT_READ
from unicorn.riscv_const import (
    UC_RISCV_REG_A0 as A0, UC_RISCV_REG_A1 as A1, UC_RISCV_REG_A2 as A2,
    UC_RISCV_REG_PC as PC, UC_RISCV_REG_RA as RA,
    UC_RISCV_REG_SP as SP, UC_RISCV_REG_S0 as S0,
)

from cpu1 import recover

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


def experiment(code):
    overlay = Path("gyro.bin").read_bytes()
    assert 0x43e40 < len(overlay) <= 0x44000 and not any(code[0x43e40:0x44000])
    patched = bytearray(code)
    patched[0xfa50:0xfa54] = overlay[0xfa50:0xfa54]
    patched[0x43e40:len(overlay)] = overlay[0x43e40:]
    return bytes(patched)


class Machine:
    def __init__(self, code):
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

    def select(self, mode):
        selector, usb, bt, _, _ = MODES[mode]
        self.u.mem_write(0x11017, b"\0")
        self.u.mem_write(0x112ea, b"\1")
        self.u.mem_write(0x11688, bytes(29) + bytes([selector, 0, 0, 0xcc]))
        self.run(0x54c52, 0x54296)  # stop before hardware reconfiguration
        self.u.mem_write(0x11017, b"\1")
        assert self.u.mem_read(0x11011, 1)[0] == usb
        assert self.u.mem_read(0x11235, 1)[0] == bt

    def transfer(self):
        return bytes(self.u.mem_read(self.u.reg_read(A1), self.u.reg_read(A2)))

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
            self.run(0x548d4, 0x548dc)  # Switch 36-byte motion copy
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


def verify(path, folder):
    if not __debug__:
        raise RuntimeError("verification requires assertions")
    code, resources = recover(path)
    for label, blob in [("XCOD", code), ("XRES", resources)]:
        print(label, len(blob) // 512, "block CRCs and round trips OK", sha256(blob).hexdigest())
    decode = ctypes.CDLL("./motion.so").decode_motion
    decode.argtypes = [ctypes.c_char_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_int16)]
    decode.restype = ctypes.c_bool
    sample = (ctypes.c_int16 * 4)()
    stock, trial = Machine(code), Machine(experiment(code))
    for mode, (selector, usb, bt, identity, length) in MODES.items():
        for machine in (stock, trial):
            machine.select(mode)
        device, config = stock.descriptor(1), stock.descriptor(2)
        hid = stock.descriptor(0x22) if mode != "X" else b""
        evidence = compare_captures(folder, mode, device, config, hid)
        assert trial.descriptor(1) == device
        if hid:
            assert trial.descriptor(0x22) == hid
        assert trial.descriptor(2) == config
        for index in range(4):
            assert trial.descriptor(3, index) == stock.descriptor(3, index)
        stock.motion(False)
        enabled = mode in ("X", "A")
        trial.motion(False, lang=0)
        trial.motion(False, request=0x81)
        for flag in (0x112e9, 0x10fd3):
            trial.u.mem_write(flag, b"\1")
            trial.motion(False)
            trial.u.mem_write(flag, b"\0")
        trial.u.mem_write(0x11010, b"\xfe")
        counter = 254
        for controls in [bytes(11), bytes([255] * 11), bytes.fromhex("65 69 03 00 72 8a 7f 80 00 ff 80")]:
            resting = None
            for x, y, z in [(0, 0, 0), (1, 0, 0), (0, -2, 0), (0, 0, 3), (-32767, 32767, -32768)]:
                old, new = [m.report(mode, controls, (x, y, z)) for m in (stock, trial)]
                gyro = pack("<hhh", -y, x, z)  # 0x831e swaps X/Y before negating the first axis.
                assert len(old) == length and old == new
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
                if mode == "X":
                    assert old[4:6] == controls[4:6] and old[14:] == bytes(6)
                elif mode == "A":
                    assert old[7:9] == controls[4:6][::-1]
                elif mode == "Switch":
                    assert new[19:25] == gyro
        print(f"{mode} {identity} selector={selector} USB={usb} BT={bt} "
              f"HID={len(hid)} IN={length} unchanged, motion read={enabled} | {evidence}")
    print("PASS 60 paired synthetic inputs, 30 decoded EP0 samples including counter wrap.")
    print("Original strings 0..3, IMU gate, short reads and invalid replies checked. No device I/O.")


if __name__ == "__main__":
    verify(sys.argv[1], Path(sys.argv[2]))
