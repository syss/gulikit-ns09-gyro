"""Offline checks of the optional extras and the runtime colour command. Run with both stock updaters.

Every extra is compared with stock firmware in the Unicorn emulator at the routine it changes.
Needs Clang and LLD (template check) and Unicorn. Never accesses a controller.
"""
import json
import sys
from hashlib import sha256
from struct import pack, unpack, unpack_from

from unicorn import UC_HOOK_CODE, UC_PROT_READ, UC_PROT_WRITE
from unicorn.riscv_const import UC_RISCV_REG_A0 as A0, UC_RISCV_REG_A1 as A1, UC_RISCV_REG_A2 as A2, UC_RISCV_REG_A4 as A4

import build_extras
import colours as tool
import cpu1
import firmware
import frame_dump
from verify import BASE, BUFFER, EP0, Machine

DECODER = {118: (0x17144, 0x172b8, 0x17628), 119: (0x17156, 0x172cc, 0x1763c)}  # entry, licence words


# Tiny RV32 memset at 0x84040 and memcpy at 0x84044 for the mask-ROM calls the routines make.
ROM = bytes.fromhex("6f00000c6f00800d") , bytes.fromhex(
    "93020500630a06002380b200938212001306f6ff6ff01fff678000009302050013830500630e0600834303002380720093821200"
    "130313001306f6ff6ff09ffe67800000")


class Rig(Machine):
    """Machine with working ROM memset/memcpy (copies recorded) and the settings writer recorded, not run."""

    def __init__(self, code):
        super().__init__(code)
        self.stored, self.copies = [], []
        self.u.mem_write(0x84040, ROM[0])
        self.u.mem_write(0x84100, ROM[1])
        self.u.mem_write(BASE + 0x1a174, b"\x82\x80")  # ret: no flash controller here
        self.u.hook_add(UC_HOOK_CODE, self.copy, begin=0x84044, end=0x84044)
        self.u.hook_add(UC_HOOK_CODE, self.store, begin=BASE + 0x1a174, end=BASE + 0x1a174)

    def copy(self, u, address, size, data):
        self.copies.append(tuple(u.reg_read(r) for r in (A0, A1, A2)))

    def store(self, u, address, size, data):
        a0, a1, a2 = (u.reg_read(r) for r in (A0, A1, A2))
        self.stored.append((a1, bytes(u.mem_read(a0, a2))))

    def write(self, address, data):
        self.u.mem_write(address, bytes(data))

    def read(self, address, size):
        return bytes(self.u.mem_read(address, size))

    def hardware(self, writable):
        self.u.mem_protect(0, 0x1000, UC_PROT_READ | (UC_PROT_WRITE if writable else 0))


def image(fot, extras, colours=None, choices=None):
    built = cpu1.profiles(fot, choices or cpu1.FACTORY, 7, None, extras, colours)
    firmware.validate_image(fot, built)
    return cpu1.check(built)[0]


# --- Guide: X builder at 0xf288, HOME in control byte 2 bit 4, Guide in report byte 3 bit 2.
def guide_bits(code, frames=30):
    m = Rig(code)
    bits = []
    for n in range(frames):
        m.write(0x1124c, bytes([0, 0, 0x10]) + bytes(8))
        m.write(0x10fe6, b"\0")
        m.run(BASE + 0xf288)
        bits.append(m.read(0x11268, 20)[3] >> 2 & 1)
    m.write(0x1124c, bytes(11))
    m.write(0x10fe6, b"\0")
    m.run(BASE + 0xf288)
    return bits, m.read(0x11268, 20)[3] >> 2 & 1


# --- Battery: level at 0x15f4e from the filtered voltage, then Switch report byte 3.
def battery(code, volts):
    m = Rig(code)
    m.write(0x11b7c, pack("<H", volts))
    m.u.reg_write(A4, 0x12000)
    m.run(BASE + 0x15f4e)
    level = m.read(0x1100b, 1)[0]
    m.hardware(True)
    m.run(0x546de, 0x548dc)
    return level, m.read(0x1103c, 8)[3]


# --- Sticks: the RAM frame parser at 0x54000, then the X and Switch report builders.
def sticks(code, words):
    m = Rig(code)
    frame = bytearray(33)
    frame[12:20] = pack("<4H", *words)
    frame[26], frame[29], frame[32] = 0x0f, 6, 0xcc
    m.write(0x11688, frame)
    m.write(0x112ea, b"\1")
    m.write(0x11017, b"\1")  # skip the mode change, as after start-up
    m.run(0x54000)
    sixteen = unpack("<4H", m.read(0x11028, 8))
    eight = m.read(0x11252, 4)
    m.write(0x10fe6, b"\0")
    m.run(BASE + 0xf288)
    xbox = unpack_from("<4h", m.read(0x11268, 20), 6)
    m.hardware(True)
    m.write(0x11017, b"\0")
    m.run(0x546de, 0x548dc)
    r = m.read(0x1103c, 13)
    switch = (r[7] | (r[8] & 15) << 8, r[8] >> 4 | r[9] << 4, r[10] | (r[11] & 15) << 8, r[11] >> 4 | r[12] << 4)
    return sixteen, eight, xbox, switch


# --- Rumble: HD rumble bytes for a high-band and low-band amplitude index.
def hd(high, low):
    return bytes([0x00, high << 1 | 1, 0x40 | (low & 1) << 7, 0x40 + (low >> 1)])


NEUTRAL = bytes([0x00, 0x01, 0x40, 0x40])


def rumble_bytes(code, left):
    """Strength the Switch type sends to the main controller: Switch USB identity, left motor on."""
    m = Rig(code)
    m.write(0x11008, b"\4")
    m.write(0x11011, bytes([89]))
    m.write(0x111a8, b"\1")
    m.write(0x111ca, left)
    m.run(BASE + 0x15fa0)
    return m.read(0x111b0, 1)[0], m.read(0x112c0, 1)[0]


def rumble_pwm(code, base, left, right):
    """PWM duty the HD rumble decoder programs for each motor (lower is stronger)."""
    m = Rig(code)
    licensed(m, base)
    m.hardware(True)
    m.write(0x10ff6, b"\1")
    m.write(0x11293, b"\1")
    m.write(0x112d6, pack("<H", 87))  # stock duty from the PWM set-up
    m.write(0x111c8, bytes([0x10, 0]) + left + right)
    m.run(DECODER[base][0])
    return unpack("<2I", m.read(0x958, 8))


FLOOR = 64  # extras.S


def strength(index):
    return min(255, max(FLOOR, (43 * index - 211) >> 4))


# --- Debug read: GET_DESCRIPTOR string 0x48 / 0x49 through the USB request handler.
def frame_read(m, index, lang=0x409, length=255):
    """The bytes the first IN packet carries (64-byte packets), or None when the request is refused."""
    m.write(EP0 + 32, pack("<BBHHH", 0x80, 6, 0x300 | index, lang, length))
    m.write(EP0 + 20, pack("<H", 64))
    m.write(BUFFER, b"\xaa" * 64)
    m.copies.clear()
    m.hardware(True)  # the sender writes the EP0 count register
    m.run(BASE + 0xf8da)
    if m.u.reg_read(A0) == 0:
        return None
    dst, _, size = m.copies[-1]
    assert dst == BUFFER
    return m.read(dst, size)


# --- Vendor colour command: report 0x80 0xF8 in the Switch output buffer, handler at 0x3fe66.
def licensed(m, base):
    """Pass the chip-ID check the Switch handlers run first: word at 0x880 xor one constant = another."""
    _, word_a, word_b = DECODER[base]
    a, b = (unpack("<I", m.read(w, 4))[0] for w in (word_a, word_b))
    m.write(0x880, pack("<I", a ^ b))


def vendor(code, base, packet):
    """Report 0x80 through the Switch subcommand dispatcher at RAM 0x552f2, as the USB path calls it."""
    m = Rig(code)
    licensed(m, base)
    m.write(0x111c8, packet[:64])
    m.write(0x1103c, bytes(64))
    m.run(0x552f2)
    return m, m.read(0x1103d, 63)


def main(updaters):
    fots = {cpu1.check(cpu1.container(u))[0]: cpu1.container(u) for u in updaters}
    data = json.loads(build_extras.OUTPUT.read_text())
    assert data["source"] == sha256(build_extras.SOURCE.read_bytes()).hexdigest(), "extras.json is stale"
    for stock, fot in fots.items():
        base = fot[0x80]
        assert data["versions"][str(base)] == build_extras.template(base, stock)
    print("PASS extras.json is current: Clang rebuilds every extra byte for byte, hooks match stock instructions")

    for stock, fot in fots.items():
        base, series = fot[0x80], f"1.{fot[0x80] % 100}"
        everything = image(fot, cpu1.EXTRA_NAMES)
        custom = image(fot, cpu1.EXTRA_NAMES, choices={s: ("Switch", True) for s in cpu1.FACTORY})
        # Guard: each extra is all or nothing, nothing else in the gap may change.
        template = cpu1.extras_template(base)
        for name, patches in template.items():
            if len(patches) < 2:
                continue
            at, old, new = patches[-1]
            partial = bytearray(stock)
            partial[at:at + len(new)] = new
            built = cpu1.numbered(fot, partial, 9)
            try:
                firmware.validate_image(fot, built)
            except ValueError:
                pass
            else:
                raise AssertionError(f"partial {name} accepted")
        stray = bytearray(everything)
        stray[0xa3fe] = 0x13
        try:
            firmware.validate_image(fot, cpu1.numbered(fot, stray, 9))
        except ValueError:
            pass
        else:
            raise AssertionError("stray byte in the gap accepted")
        assert cpu1.profiles(fot, cpu1.FACTORY, None, None, (), None) == fot
        pinned = cpu1.EXTRAS_TEMPLATE
        try:
            cpu1.EXTRAS_TEMPLATE = "0" * 64
            cpu1.profiles(fot, cpu1.FACTORY, 7, None, ["guide"])
        except ValueError as error:
            assert "Unverified extras.json" in str(error)
        else:
            raise AssertionError("unpinned extras.json accepted")
        finally:
            cpu1.EXTRAS_TEMPLATE = pinned
        for bad in (["turbo"], None):
            try:
                cpu1.profiles(fot, cpu1.FACTORY, 7, None, bad, b"\0" * 11 if bad is None else None)
            except ValueError:
                pass
            else:
                raise AssertionError(f"accepted {bad}")
        print(f"PASS {series} every extra alone and together validates; partial extras and stray gap bytes refused")

        bits, after = guide_bits(stock)
        assert bits == [1] * 20 + [0] * 10 and after == 0, bits
        bits, after = guide_bits(image(fot, ["guide"]))
        assert bits == [1] * 30 and after == 0, bits
        print(f"PASS {series} guide: stock drops a held Guide after 20 X reports, the extra keeps it until release")

        for volts, old, new in ((630, 0x80, 0x80), (610, 0x40, 0x60), (590, 0x40, 0x40), (560, 0x20, 0x20),
                                (500, 0x20, 0x00)):
            assert battery(stock, volts) == (old, old), (volts, battery(stock, volts))
            assert battery(image(fot, ["battery"]), volts) == (new, new), (volts, battery(image(fot, ["battery"]), volts))
        print(f"PASS {series} battery: stock reports full/normal/low, the extra adds high (601-620) and critical (<=544)")

        for words in ((0x800, 0x800, 0x800, 0x800), (0x123, 0xabc, 0xfff, 0x001), (0x80f, 0x7f1, 0x000, 0xffe)):
            s16, s8, sx, ss = sticks(stock, words)
            e16, e8, ex, es = sticks(image(fot, ["sticks"]), words)
            assert s8 == e8, "8-bit copies for A and D must not change"
            for i, w in enumerate(words):
                inverted = i % 2
                assert s16[i] == (((~(w >> 4)) if inverted else (w >> 4)) & 255) << 8
                assert e16[i] == (((~w) if inverted else w) & 0xfff) << 4
                if inverted:  # the Switch builder inverts again and avoids 0
                    assert ss[i] == (0xffe if w >> 4 == 0xff else (w & 0xff0) | 15), (words, ss)
                    assert es[i] == (0xffe if w == 0xfff else w), (words, es)
                else:
                    assert (ss[i], es[i]) == (w & 0xff0, w), (words, ss, es)
        lows = {sticks(image(fot, ["sticks"]), (0x800 + n, 0x800, 0x800, 0x800))[2][0] for n in range(16)}
        assert len(lows) == 16 and len({sticks(stock, (0x800 + n, 0x800, 0x800, 0x800))[2][0] for n in range(16)}) == 1
        print(f"PASS {series} sticks: stock keeps 8 of the 12 frame bits, the extra keeps all 12 in Switch and X reports; A/D bytes unchanged")

        rumble = image(fot, ["rumble"])
        for left, expect in ((hd(100, 0), 255), (hd(50, 0), strength(50)), (hd(0, 80), strength(80)),
                             (hd(10, 0), 64), (NEUTRAL, 64)):
            assert rumble_bytes(stock, left) == (255, 0)
            assert rumble_bytes(rumble, left) == (expect, 0), (left.hex(), rumble_bytes(rumble, left))
        duty = lambda v: 345 - (v * 173 >> 7)  # noqa: E731
        assert rumble_pwm(stock, base, hd(100, 0), hd(30, 0)) == (87, 87)
        assert rumble_pwm(rumble, base, hd(100, 0), hd(30, 0)) == (duty(255), duty(strength(30)))
        assert duty(255) == 345 - (255 + 255 * 35 // 100) and duty(64) == 345 - (64 + 64 * 35 // 100)
        print(f"PASS {series} rumble: stock sends 255 or a fixed PWM duty, the extra scales both with the HD rumble amplitude")

        frame = bytes(range(0x30, 0x30 + 32)) + b"\xcc"
        for code, expect in ((stock, False), (image(fot, ["frame"]), True), (everything, True), (custom, True)):
            m = Rig(code)
            m.write(0x11688, frame)
            m.write(0x11010, b"\x5a")
            inputs = frame_read(m, 0x48)
            if not expect:
                assert inputs is None
                continue
            assert inputs == bytes([24, 3, 0x5a]) + frame[12:33], inputs
            line = frame_dump.decode(bytes(12) + inputs[3:])
            assert "LX 3d3c LY 3f3e" in line and "bat 19276" in line and "b30 4e" in line, line
            assert frame_read(m, 0x49) == bytes([15, 3, 0x5a]) + frame[:12]
            assert frame_read(m, 0x48, length=10) == inputs[:10]
            assert frame_read(m, 0x4a) is None and frame_read(m, 0x48, lang=0x407) is None
            m.write(0x112e9, b"\1")
            assert frame_read(m, 0x48) is None
            m.write(0x112e9, b"\0")
            for index in range(4):
                assert frame_read(m, index) == frame_read(Rig(stock), index)
        both = image(fot, ["frame"], choices={**cpu1.FACTORY, "X": ("X", True)})
        trial = Machine(both)
        trial.select("X")
        assert trial.motion(True)[:4] == bytes([18, 3, 0x47, 0])
        trial = Rig(both)
        trial.select("X")
        trial.write(0x11688, frame)
        assert frame_read(trial, 0x48)[3:] == frame[12:33]
        print(f"PASS {series} debug read: strings 0x48/0x49 return the raw frame, others unchanged, gyro read 0x47 still works")

        red = cpu1.parse_colours("1e1e1e,ff3c28")
        assert everything[cpu1.COLOUR_DATA[base]:][:12] == stock[cpu1.COLOUR_DATA[base]:][:12] == cpu1.STOCK_COLOURS
        coloured = image(fot, [], red)
        _, reply = vendor(coloured, base, tool.command(tool.GET))
        assert tool.parse_reply(reply) == red
        print(f"PASS {series} colours option: the controller reports the chosen colours")

        _, reply = vendor(stock, base, tool.command(tool.GET))
        assert tool.parse_reply(reply) == cpu1.STOCK_COLOURS
        new = tool.parse_colours("0ab9e6,ff3c28,0ab9e6,ff3c28", cpu1.STOCK_COLOURS)
        m, reply = vendor(stock, base, tool.command(tool.SET, new))
        assert tool.parse_reply(reply) == new and m.stored == [(0x4b3, new)]
        assert m.read(0x17560 if base == 119 else 0x1754c, 12) == new
        bad = bytearray(tool.command(tool.SET, new))
        bad[16] ^= 1
        m, reply = vendor(stock, base, bytes(bad))
        assert tool.parse_reply(reply) is None and not m.stored
        print(f"PASS {series} colours.py: GET returns the colours, SET changes them and stores 12 bytes at 0x4b3, bad CRC ignored")


if __name__ == "__main__":
    main(sys.argv[1:])
