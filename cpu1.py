"""Offline NS08/NS09 CPU1 V1.18 reader and image builder. Never execute the Windows updater."""
from binascii import crc_hqx
from hashlib import sha256
from pathlib import Path
from struct import pack_into, unpack_from

# GuliKit updater EXEs whose container this reads. The gyro patch is built on V1.18 only.
UPDATERS = {"4c4e21fe3e41b49d8acfb83e0344741928328c0a1bc876e5db6665b52b8723c8": "V1.18",
            "18e3875f5ce99c05ac665bfd6696e888bb43bd9119b5499a0699b7c257fd618e": "V1.19"}
CODE = "b0ffbbf693f380370172ea34edc4e04d0ddbe869c2ff4e75019d3be05bd0cfaa"
BLOCK = 512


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
    # 0xfe covers the header, 0x88 the program area (header copy excluded).
    for at, start, stop in ((0xfe, 0, 0xfe), (0x88, 0x200, 0x58200)):
        if crc_hqx(fot[start:stop], 0xffff) != unpack_from("<H", fot, at)[0]:
            raise ValueError(f"FOT checksum at {at:#x}")
    _, header, length, _, _ = unpack_from("<4sIIHH", fot, 0x200)
    xres = 0x200 + header + length  # V1.18 0x44a00, V1.19 0x44c00
    return section(fot, 0x200, b"XCOD", length), section(fot, xres, b"XRES", 0x13200)


def container(path):
    pe = Path(path).read_bytes()
    if sha256(pe).hexdigest() not in UPDATERS:
        raise ValueError("not a known GuliKit V1.18/V1.19 updater")
    base = 0x1712f0
    size, = unpack_from("<I", pe, base - 12)
    return pe[base:base + size]


def recover(path):
    code, resources = check(container(path))
    if sha256(code).hexdigest() != CODE:
        raise ValueError("unexpected CPU1 code: the gyro patch needs the V1.18 updater")
    return code, resources


def patch(code):
    """Stock code with the gyro.bin hooks and routine."""
    overlay = Path("gyro.bin").read_bytes()
    assert 0x43e40 < len(overlay) <= 0x44000 and not any(code[0x43e40:0x44000])
    patched = bytearray(code)
    for start, stop in ((0x747a, 0x747e), (0xfa50, 0xfa54), (0x15b94, 0x15b98), (0x43e40, len(overlay))):
        patched[start:stop] = overlay[start:stop]
    return bytes(patched)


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
