"""Offline NS08/NS09 CPU1 reader and image builder. Never execute the Windows updater."""
import json
import re
import struct
import zipfile
from binascii import crc_hqx
from hashlib import sha256
from pathlib import Path
from struct import pack_into, unpack_from

CODE118 = "b0ffbbf693f380370172ea34edc4e04d0ddbe869c2ff4e75019d3be05bd0cfaa"
CODE119 = "5674e2180b6dcf5b5161e77f8ab3e7e9e50d93e136fbe9ead4e4466602e48b91"
# Stock code SHA-256 -> version and the blank padding that takes the profile routines.
# Every hook site is byte-identical in both versions.
PROFILE_BASES = {CODE118: (118, 0x43e40), CODE119: (119, 0x44040)}
PROFILE_ROUTINES = {base: routines for base, routines in PROFILE_BASES.values()}
PROFILE_HOOKS = [(0x7474, 8), (0x15b04, 2), (0x16bdc, 6)] + [
    (n, 4) for n in (0xfa50, 0x15b10, 0x15b48, 0x15b76, 0x15b94)]
# profiles.json: gyro.S compiled by build_profiles.py, so custom builds need no compiler.
PROFILE_TEMPLATE = "73386fb4d7439ff05eea147bb195088d96d3efda955da496792bce8a89901f63"
REVISIONS = range(11901, 12000)  # 1.19.1 through 1.19.99
# extras.json: extras.S compiled by build_extras.py. Each extra lists (offset, stock bytes, new bytes).
EXTRAS_TEMPLATE = "746275f887c96a94610142c7379300036209e08177e633218f2a2cbfcc5d4886"
EXTRA_NAMES = ("guide", "sticks", "rumble", "battery", "frame")
# Switch Pro colours copied into SPI 0x6050 (body, buttons, left grip, right grip): startup data
# copied to RAM 0x1754c (V1.18) or 0x17560 (V1.19).
COLOUR_DATA = {118: 0x334c, 119: 0x3360}
STOCK_COLOURS = bytes.fromhex("323232ffffffffffffffffff")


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
# Each type's stock names: USB product string and Bluetooth name. A new name replaces both, in place.
TYPE_NAMES = {"Switch": ("Pro Controller", "Pro Controller"), "X": ("Controller", "GuliKit Controller XW"),
              "A": ("GuliKit Controller A", "Xbox Wireless Controller"), "D": ("GuliKit Controller D", "GuliKit Controller DW")}
STOCK_NAMES = {kind: usb for kind, (usb, _) in TYPE_NAMES.items()}  # the names the screen shows: as seen over USB
# Bluetooth name table: one NUL-terminated name per fixed slot (offset, size), last byte always NUL.
NAME_TABLE = (b"Pro Controller\0\0GuliKit Controller DW\0\0\0Xbox Wireless Controller\0\0\0\0"
              b"GuliKit Controller XW\0\0\0")
NAME_SLOTS = {"Switch": (0, 16), "D": (16, 24), "A": (40, 28), "X": (68, 24)}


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


def profiles(fot, choices, revision, names=None, extras=(), colours=None):
    """Map each physical slot to a protocol and optional private motion read; rename types; add extras."""
    if set(choices) != set(FACTORY):
        raise ValueError("Select all four physical profiles")
    for protocol, motion in choices.values():
        if protocol not in FACTORY or type(motion) is not bool:
            raise ValueError("Invalid protocol or motion choice")
    check(fot)
    changed = renamed(names)
    extras = checked_extras(extras)
    colours = checked_colours(colours)
    if choices == FACTORY and not changed and not extras and colours == STOCK_COLOURS:
        return fot
    code, _ = check(fot)
    if sha256(code).hexdigest() not in PROFILE_BASES:
        raise ValueError("Custom profiles require stock CPU1 V1.18 or V1.19")
    base, _ = PROFILE_BASES[sha256(code).hexdigest()]
    if type(revision) is not int or not 1 <= revision <= 99:
        raise ValueError("Revision must be 1 through 99")
    patched = bytearray(code) if choices == FACTORY else profile_code(code, base, choice_values(choices))
    rename(patched, changed)
    add_extras(patched, base, extras)
    patched[COLOUR_DATA[base]:COLOUR_DATA[base] + 12] = colours
    return numbered(fot, patched, revision)


def checked_extras(extras):
    """The chosen extras in a fixed order. Unknown names are refused."""
    given = set(extras or ())
    if not given <= set(EXTRA_NAMES):
        raise ValueError(f"Unknown extra: {', '.join(sorted(given - set(EXTRA_NAMES)))}")
    return tuple(name for name in EXTRA_NAMES if name in given)


def checked_colours(colours):
    colours = STOCK_COLOURS if colours is None else bytes(colours)
    if len(colours) != 12:
        raise ValueError("Colours are 12 bytes: body, buttons, left grip, right grip")
    return colours


def parse_colours(text):
    """'BODY,BUTTONS' or 'BODY,BUTTONS,LEFTGRIP,RIGHTGRIP' as RRGGBB hex. Grips default to stock."""
    parts = [part.strip().lstrip("#") for part in text.split(",")]
    if len(parts) not in (2, 4) or not all(re.fullmatch(r"[0-9a-fA-F]{6}", part) for part in parts):
        raise ValueError("Colours: BODY,BUTTONS[,LEFTGRIP,RIGHTGRIP] as six hex digits each, e.g. 1e1e1e,ff3c28")
    return bytes.fromhex("".join(parts)) + STOCK_COLOURS[len(parts) * 3:]


def extras_template(base):
    data = Path(__file__).with_name("extras.json").read_bytes()
    if sha256(data).hexdigest() != EXTRAS_TEMPLATE:
        raise ValueError("Unverified extras.json")
    return {name: [(at, bytes.fromhex(stock), bytes.fromhex(new)) for at, stock, new in patches]
            for name, patches in json.loads(data)["versions"][str(base)].items()}


def add_extras(code, base, extras):
    """Copy each chosen extra's hooks and routine over the stock bytes they replace."""
    template = extras_template(base)
    for name in checked_extras(extras):
        for at, stock, new in template[name]:
            if code[at:at + len(stock)] != stock:
                raise ValueError(f"{name}: unexpected code at {at:#x}")
            code[at:at + len(new)] = new


def name_limit(kind):
    """Longest name that fits both of a type's slots."""
    return min(len(TYPE_NAMES[kind][0]), NAME_SLOTS[kind][1] - 1)


def valid_name(name, kind):
    """Printable ASCII, no space at either end, short enough for the type's slots."""
    return (type(name) is str and 1 <= len(name) <= name_limit(kind) and name == name.strip()
            and all(" " <= c <= "~" for c in name))


def renamed(names):
    """Only the names that differ from stock; every one checked."""
    names = dict(names or {})
    if not set(names) <= set(TYPE_NAMES):
        raise ValueError("Unknown controller type")
    for kind, name in names.items():
        if not valid_name(name, kind):
            raise ValueError(f"{kind} name: 1 to {name_limit(kind)} letters, digits or symbols, no space at either end")
    return {kind: name for kind, name in names.items() if name != STOCK_NAMES[kind]}


def name_spots(code):
    """Each type's names in stock code: [(USB string descriptor, size), (Bluetooth name, size)]."""
    if code.count(NAME_TABLE) != 1:
        raise ValueError("Bluetooth name table not found")
    table, spots = code.find(NAME_TABLE), {}
    for kind, (usb_name, _) in TYPE_NAMES.items():
        usb = bytes([2 + 2 * len(usb_name), 3]) + usb_name.encode("utf-16-le")
        if code.count(usb) != 1:
            raise ValueError(f"{kind} USB name not found")
        at, size = NAME_SLOTS[kind]
        spots[kind] = [(code.find(usb), len(usb)), (table + at, size - 1)]
    return spots


def rename(code, names):
    """Write new names into stock code, in place: USB string descriptor and Bluetooth name of each type."""
    spots = name_spots(code)
    for kind, name in renamed(names).items():
        (usb, usb_size), (bluetooth, bluetooth_size) = spots[kind]
        code[usb:usb + usb_size] = bytes([2 + 2 * len(name), 3]) + name.encode("utf-16-le").ljust(usb_size - 2, b"\0")
        code[bluetooth:bluetooth + bluetooth_size] = name.encode().ljust(bluetooth_size, b"\0")


def choice_values(choices):
    """The numbers gyro.S takes for one set of choices."""
    identities = {"Switch": (89, 6), "X": (91, 1), "A": (90, 1), "D": (92, 2)}
    selectors = {"Switch": 6, "X": 3, "A": 1, "D": 2}
    values = {"MOTION_MASK": 0, "NATIVE_MASK": 0}
    for slot, (protocol, motion) in choices.items():
        name = slot.upper()
        values[f"USB_{name}"], values[f"BT_{name}"] = identities[protocol]
        values[f"FLAG_{name}"] = int(protocol == "X")
        if motion:
            values["NATIVE_MASK" if protocol == "Switch" else "MOTION_MASK"] |= 1 << selectors[slot]
    return values


def profile_code(code, base, values):
    """Stock code with the compiled profile hooks and routines, choice values filled in."""
    data = Path(__file__).with_name("profiles.json").read_bytes()
    if sha256(data).hexdigest() != PROFILE_TEMPLATE:
        raise ValueError("Unverified profiles.json")
    template = json.loads(data)["versions"][str(base)]
    routines = PROFILE_ROUTINES[base]
    at, routine_code = template["code"][-1]
    if at != routines or routines + len(routine_code) // 2 > len(code) - BLOCK or any(code[routines:]):
        raise ValueError("Custom routines exceed the verified padding")
    if set(template["fields"]) != set(values):
        raise ValueError("profiles.json does not match the choices")
    patched = bytearray(code)
    for at, hexed in template["code"]:
        patched[at:at + len(hexed) // 2] = bytes.fromhex(hexed)
    for name, offsets in template["fields"].items():
        for at in offsets:
            put_li(patched, at, values[name])
    return patched


def put_li(code, at, value):
    """Set the number in `li rd, value` at `at`: 32-bit addi rd, x0 or 16-bit c.li."""
    if code[at] & 3 == 3:
        word = int.from_bytes(code[at:at + 4], "little")
        if word & 0xff07f != 0x13 or not -2048 <= value < 2048:
            raise ValueError(f"No 32-bit li for {value} at {at:#x}")
        code[at:at + 4] = (word & 0xfffff | (value & 0xfff) << 20).to_bytes(4, "little")
    else:
        half = int.from_bytes(code[at:at + 2], "little")
        if half & 0xe003 != 0x4001 or not -32 <= value < 32:
            raise ValueError(f"No c.li for {value} at {at:#x}")
        code[at:at + 2] = (half & 0xef83 | (value & 0x20) << 7 | (value & 31) << 2).to_bytes(2, "little")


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
