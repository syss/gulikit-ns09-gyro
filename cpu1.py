"""Offline NS08/NS09 CPU1 V1.18 reader. Never execute the Windows updater."""
from binascii import crc_hqx
from hashlib import sha256
from pathlib import Path
from struct import unpack_from

UPDATER = "4c4e21fe3e41b49d8acfb83e0344741928328c0a1bc876e5db6665b52b8723c8"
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


def recover(path):
    pe = Path(path).read_bytes()
    if sha256(pe).hexdigest() != UPDATER:
        raise ValueError("expected the pinned V1.18 updater")
    base = 0x1712f0
    size, = unpack_from("<I", pe, base - 12)
    fot = pe[base:base + size]
    if (len(fot) != 0x59400 or fot[:4] != b"FOT\0" or fot[0x5c:0x60] != b"EPIC"
            or fot[:BLOCK] != fot[0x58200:0x58400]):
        raise ValueError("unexpected FOT container")
    code = section(fot, 0x200, b"XCOD", 0x44200)
    resources = section(fot, 0x44a00, b"XRES", 0x13200)
    if sha256(code).hexdigest() != CODE:
        raise ValueError("unexpected CPU1 code")
    return code, resources
