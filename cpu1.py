"""Offline NS08/NS09 CPU1 reader and image builder. Never execute the Windows updater."""
import re
import struct
import zipfile
import subprocess
from binascii import crc_hqx
from hashlib import sha256
from pathlib import Path
from struct import pack_into, unpack_from

CODE118 = "b0ffbbf693f380370172ea34edc4e04d0ddbe869c2ff4e75019d3be05bd0cfaa"
CODE119 = "5674e2180b6dcf5b5161e77f8ab3e7e9e50d93e136fbe9ead4e4466602e48b91"
# Stock code SHA-256 -> version and the blank padding that takes the profile routines.
# Every hook site is byte-identical in both versions.
PROFILE_BASES = {CODE118: (118, 0x43e40), CODE119: (119, 0x44040)}
PROFILE_SOURCE = "cb0df98af1b3a6f2f16571869d6769fedb17e7be37be6f7cd3178dcf590a73b7"
REVISIONS = range(11901, 12000)  # 1.19.1 through 1.19.99


def series(base):
    """Custom versions built on one stock version: 118 -> 1.18.1 through 1.18.99."""
    return range(base * 100 + 1, base * 100 + 100)


# Stock XCOD SHA-256 -> overlay, routine offset, verified overlay SHA-256.
OVERLAYS = {
    CODE118:
        ("gyro.bin", 0x43e40, "d4e1c1e615a8d84f6973c231b933be8674094d3cd22bfeee773adf8befd5bd3d"),
    CODE119: ("gyro119.bin", 0x44040, "c2335ffc82b12456d8bc332391af3c90398179c3b44071ad7292dbf3c0cad7bb"),
}
BLOCK = 512
FACTORY = {"Switch": ("Switch", True), "X": ("X", False), "A": ("A", False), "D": ("D", False)}


def mask(data, seed):
    # Bluetrum feedback polynomial, least significant bit first.
    out = bytearray()
    for byte in data:
        out.append(byte ^ (seed & 255))
        for _ in range(8):
            seed = (seed >> 1) ^ (0xa3000000 if seed & 1 else 0)
    return bytes(out)


def section(fot, start, name, size):
    tag, header, length, table, crc = unpack_from("<4sIIHH", fot, start)
    if (bytes(b & 127 for b in tag), length, table) != (name, size, 16):
        raise ValueError(f"unexpected {name} layout")
    if crc_hqx(fot[start:start + 14], 0xffff) != crc:
        raise ValueError(f"{name} header CRC")
    count = length // BLOCK
    crcs = unpack_from(f"<{count}H", fot, start + table)
    data = fot[start + header:start + header + length]
    if len(data) != length or table + count * 2 > header:
        raise ValueError(f"{name} truncated")
    # The last XCOD block is blank after both masks are removed.
    pad = mask(data[-BLOCK:], crcs[-1]) if name == b"XCOD" else bytes(BLOCK)
    clear = bytearray()
    for i, seed in enumerate(crcs):
        raw = data[i * BLOCK:(i + 1) * BLOCK]
        block = bytes(a ^ b for a, b in zip(mask(raw, seed), pad, strict=True))
        check = crc_hqx(block, i + 1)
        if check != seed or mask(bytes(a ^ b for a, b in zip(block, pad)), check) != raw:
            raise ValueError(f"{name} block {i} CRC or round trip")
        clear.extend(block)
    return bytes(clear)


def check(fot):
    """Decode a whole FOT container, checking every CRC the header and sections carry."""
    if (len(fot) != 0x59400 or fot[:4] != b"FOT\0" or fot[0x5c:0x60] != b"EPIC"
            or fot[:BLOCK] != fot[0x58200:0x58400]):
        raise ValueError("unexpected FOT container")
    for at, start, stop in ((0xfe, 0, 0xfe), (0x88, 0x200, 0x58200), (0x84, 0x58400, 0x58600),
                            (0x86, 0x58600, 0x58800), (0x8a, 0x58400, 0x59400)):
        if crc_hqx(fot[start:stop], 0xffff) != unpack_from("<H", fot, at)[0]:
            raise ValueError(f"FOT checksum at {at:#x}")
    _, header, length, _, _ = unpack_from("<4sIIHH", fot, 0x200)
    if (fot[0x584c4:0x584d4] != fot[0x70:0x80] or fot[0x584e4:0x584e8] != fot[0x80:0x84]
            or sum(fot[0x584c0:0x58500]) & 255):
        raise ValueError("inconsistent installed ID, version or settings checksum")
    # Sizes come from the section headers, so a later GuliKit version with longer code still reads.
    if header != 0x600 or not length or length % BLOCK:
        raise ValueError("unexpected XCOD layout")
    xres = 0x200 + header + length  # V1.18 0x44a00, V1.19 0x44c00
    return section(fot, 0x200, b"XCOD", length), section(fot, xres, b"XRES", unpack_from("<I", fot, xres + 8)[0])


def container(path):
    """The CPU1 container in a GuliKit updater EXE, or in its download zip: the first one whose CRCs all hold.

    Found by its FOT tag, not by file hash or offset, so a newer GuliKit updater works too.
    """
    blobs = [Path(path).read_bytes()]
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            blobs = [z.read(member) for member in z.infolist()]
    for blob in blobs:
        for m in re.finditer(b"FOT\0", blob):
            try:
                fot = blob[m.start():m.start() + unpack_from("<I", blob, m.start() + 4)[0] + 8]
                check(fot)
                return fot
            except (ValueError, struct.error):
                continue
    raise ValueError(f"{path}: no NS09 CPU1 container with valid checksums found")


def recover(path):
    """Return decoded stock code and resources from a known updater."""
    code, resources = check(container(path))
    if sha256(code).hexdigest() not in OVERLAYS:
        raise ValueError("unexpected stock CPU1 code")
    return code, resources


def verified_overlay(name, expected):
    overlay = Path(name).read_bytes()
    if sha256(overlay).hexdigest() != expected:
        raise ValueError(f"unexpected {name}, rebuild with make -B overlays")
    return overlay


def patch(code):
    """Apply only the overlay verified for this exact stock code."""
    layout = OVERLAYS.get(sha256(code).hexdigest())
    if not layout:
        raise ValueError("unexpected stock CPU1 code")
    name, routines, expected = layout
    overlay = verified_overlay(name, expected)
    if not routines < len(overlay) <= len(code) - BLOCK or any(code[routines:]):
        raise ValueError("gyro routines must fit in padding before the blank final block")
    patched = bytearray(code)
    for start, stop in ((0x747a, 0x747e), (0xfa50, 0xfa54), (0x15b94, 0x15b98), (routines, len(overlay))):
        patched[start:stop] = overlay[start:stop]
    return bytes(patched)


def switch_pro(fot, revision):
    """Build 1.19.N directly from stock, keeping each slot's pairing storage."""
    version = 11900 + revision
    if version not in REVISIONS:
        raise ValueError("Switch Pro revision must be 1 through 99")
    code, _ = check(fot)
    if sha256(code).hexdigest() != CODE119:
        raise ValueError("Switch Pro needs the stock V1.19 updater")
    overlay = verified_overlay("switch119.bin", "29e6f1fc0161c1487ef384ae823a6e03cc69bd008f2ba68c30c2c93fab77fcf9")
    patched = bytearray(code)
    for at, size in ((0x7474, 14), (0x15b04, 2), (0x15b10, 4), (0x15b76, 4), (0x15b94, 4)):
        patched[at:at + size] = overlay[at:at + size]

    return numbered(fot, patched, revision)


def profiles(fot, choices, revision):
    """Map each physical slot to a protocol and optional private motion read."""
    if set(choices) != set(FACTORY):
        raise ValueError("Select all four physical profiles")
    for protocol, motion in choices.values():
        if protocol not in FACTORY or type(motion) is not bool:
            raise ValueError("Invalid protocol or motion choice")
    check(fot)
    if choices == FACTORY:
        return fot
    code, _ = check(fot)
    if sha256(code).hexdigest() not in PROFILE_BASES:
        raise ValueError("Custom profiles require stock CPU1 V1.18 or V1.19")
    base, routines = PROFILE_BASES[sha256(code).hexdigest()]
    if type(revision) is not int or not 1 <= revision <= 99:
        raise ValueError("Revision must be 1 through 99")
    identities = {"Switch": (89, 6), "X": (91, 1), "A": (90, 1), "D": (92, 2)}
    selectors = {"Switch": 6, "X": 3, "A": 1, "D": 2}
    definitions = (["-DV119"] if base == 119 else []) + ["-DCUSTOM"]
    mask = 0
    native_mask = 0
    for slot, (protocol, motion) in choices.items():
        usb, bt = identities[protocol]
        definitions += [f"-DUSB_{slot.upper()}={usb}", f"-DBT_{slot.upper()}={bt}",
                        f"-DFLAG_{slot.upper()}={int(protocol == 'X')}"]
        if motion and protocol != "Switch":
            mask |= 1 << selectors[slot]
        if motion and protocol == "Switch":
            native_mask |= 1 << selectors[slot]
    definitions.append(f"-DMOTION_MASK={mask}")
    definitions.append(f"-DNATIVE_MASK={native_mask}")
    source = Path(__file__).with_name("gyro.S")
    assembly = source.read_bytes()
    if sha256(assembly).hexdigest() != PROFILE_SOURCE:
        raise ValueError("Unverified profile assembly source")
    try:
        result = subprocess.run(["clang", *definitions, "--target=riscv32", "-march=rv32imc",
                                 "-mabi=ilp32", "-nostdlib", "-fuse-ld=lld",
                                 "-Wl,--image-base=0,-Ttext=0,--no-relax,--oformat=binary",
                                 "-o", "/dev/stdout", "-x", "assembler-with-cpp", "-"],
                                input=assembly, capture_output=True)
    except FileNotFoundError:
        raise ValueError("Custom builds need Clang and LLD: sudo apt install clang lld. "
                         "Factory firmware works without them") from None
    if result.returncode:
        raise ValueError(f"Profile compiler failed: {result.stderr.decode(errors='replace')}")
    overlay = result.stdout
    if not routines < len(overlay) <= len(code) - BLOCK or any(code[routines:]):
        raise ValueError("Custom routines exceed the verified padding")
    patched = bytearray(code)
    patched[0x7474:0x747c] = overlay[0x7474:0x747c]
    patched[0x15b04:0x15b06] = overlay[0x15b04:0x15b06]
    patched[0x16bdc:0x16be2] = overlay[0x16bdc:0x16be2]
    for at, end in [(n, n + 4) for n in (0xfa50, 0x15b10, 0x15b48, 0x15b76, 0x15b94)] + [(routines, len(overlay))]:
        patched[at:end] = overlay[at:end]
    return numbered(fot, patched, revision)


def numbered(fot, code, revision):
    # F1 reads the installed settings copy. Its block CRC drives the no-update decision.
    version = int.from_bytes(fot[0x80:0x84], "little") * 100 + revision
    out = bytearray(fot)
    for at in (0x80, 0x584e4):
        pack_into("<I", out, at, version)
    out[0x584ff] = -sum(out[0x584c0:0x584ff]) & 255
    pack_into("<H", out, 0x84, crc_hqx(out[0x58400:0x58600], 0xffff))
    pack_into("<H", out, 0x8a, crc_hqx(out[0x58400:], 0xffff))
    return encode(out, code)


def encode(fot, code):
    """The container with new XCOD code: re-mask each block, refresh its CRC and the image checksums."""
    _, header, length, table, _ = unpack_from("<4sIIHH", fot, 0x200)
    if len(code) != length or any(code[-BLOCK:]):
        raise ValueError("code must keep its size and its blank last block")
    start = 0x200 + header
    last, = unpack_from("<H", fot, 0x200 + table + 2 * (length // BLOCK - 1))
    pad = mask(fot[start + length - BLOCK:start + length], last)
    out = bytearray(fot)
    for i in range(length // BLOCK):
        block = code[i * BLOCK:(i + 1) * BLOCK]
        seed = crc_hqx(block, i + 1)
        pack_into("<H", out, 0x200 + table + 2 * i, seed)
        out[start + i * BLOCK:start + (i + 1) * BLOCK] = mask(bytes(a ^ b for a, b in zip(block, pad)), seed)
    pack_into("<H", out, 0x88, crc_hqx(out[0x200:0x58200], 0xffff))
    pack_into("<H", out, 0xfe, crc_hqx(out[:0xfe], 0xffff))
    out[0x58200:0x58400] = out[:BLOCK]
    return bytes(out)
