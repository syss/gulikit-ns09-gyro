"""Compile extras.S once per version and record each extra's bytes: writes extras.json.

cpu1.extras copies these bytes, so building firmware with extras needs no compiler.
Needs Clang, LLD and llvm-nm with the RISC-V target. After changing extras.S run
`make extras.json`, then put the printed SHA-256 into cpu1.EXTRAS_TEMPLATE.
"""
import json
import subprocess
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

from cpu1 import CODE118, CODE119, PROFILE_HOOKS, recover

SOURCE = Path(__file__).with_name("extras.S")
OUTPUT = Path(__file__).with_name("extras.json")
GAP = (0xa202, 0xa400)  # blank section pad, identical in V1.18 and V1.19, no references
PWM = {118: (0x304e, 0x306c), 119: (0x3060, 0x307e)}
# Each extra: hook sites (offset, size) and the routine between two labels, if any.
EXTRAS = {
    "guide": ([(0xf32a, 4)], None),
    "battery": ([(0x15f7e, 4)], ("battery", "battery_end")),
    "sticks": ([(0x73e8, 8)], ("sticks12", "sticks12_end")),
    "rumble": ([(0x1605e, 6)], ("rumble_mcu", "rumble_end")),
    "frame": ([(0xf904, 4)], ("frame_read", "frame_read_end")),
}
# The original instructions each hook replaces, as a guard against a different build.
STOCK_HOOKS = {0xf32a: "6369b80e", 0x15f7e: "93065024", 0x73e8: "2302e400a302c400",
               0x1605e: "c56783c7871a", 0xf904: "01458280",
               0x304e: "c56683d6662d", 0x306c: "45670357672d", 0x3060: "c56683d6662d", 0x307e: "45670357672d"}


def assemble(base):
    """Sparse overlay and symbol table for one version."""
    with tempfile.TemporaryDirectory() as folder:
        elf = Path(folder, "extras.elf")
        result = subprocess.run(["clang", *(["-DV119"] if base == 119 else []), "--target=riscv32", "-march=rv32imc",
                                 "-mabi=ilp32", "-nostdlib", "-fuse-ld=lld",
                                 "-Wl,--image-base=0,-Ttext=0,--no-relax,-e,0", "-o", str(elf),
                                 "-x", "assembler-with-cpp", str(SOURCE)], capture_output=True)
        if result.returncode:
            sys.exit(f"Extras compiler failed: {result.stderr.decode(errors='replace')}")
        binary = Path(folder, "extras.bin")
        subprocess.run(["llvm-objcopy", "-O", "binary", str(elf), str(binary)], check=True)
        names = subprocess.run(["llvm-nm", str(elf)], capture_output=True, text=True, check=True).stdout
        symbols = {name: int(value, 16) for value, _, name in (line.split() for line in names.splitlines())}
        return binary.read_bytes(), symbols


def template(base, code):
    overlay, symbols = assemble(base)
    taken, out = [], {}
    for name, (hooks, routine) in EXTRAS.items():
        regions = list(hooks)
        if name == "rumble":
            regions += [(at, 6) for at in PWM[base]]
            regions.append((symbols["pwm_left"], symbols["pwm_end"] - symbols["pwm_left"]))
        if routine:
            start, end = symbols[routine[0]], symbols[routine[1]]
            regions.append((start, end - start))
        patches = []
        for at, size in regions:
            assert size > 0 and at + size <= len(overlay), (name, hex(at))
            if GAP[0] <= at < GAP[1]:
                assert at + size <= GAP[1] and not any(code[at:at + size]), (name, hex(at))
            else:
                assert code[at:at + size].hex() == STOCK_HOOKS[at], (name, hex(at))
            assert all(at + size <= a or a + s <= at for a, s in taken + PROFILE_HOOKS), (name, hex(at))
            taken.append((at, size))
            patches.append([at, code[at:at + size].hex(), overlay[at:at + size].hex()])
        out[name] = patches
    # Nothing compiled outside the recorded regions.
    rest = bytearray(overlay)
    for at, size in taken:
        rest[at:at + size] = bytes(size)
    assert not any(rest), "extras.S writes outside the recorded regions"
    return out


def main(updaters):
    codes = {}
    for path in updaters:
        code, _ = recover(path)
        codes[{CODE118: 118, CODE119: 119}[sha256(code).hexdigest()]] = code
    if set(codes) != {118, 119}:
        sys.exit("Usage: build_extras.py V1.18-updater V1.19-updater")
    data = {"source": sha256(SOURCE.read_bytes()).hexdigest(),
            "versions": {str(base): template(base, codes[base]) for base in sorted(codes)}}
    OUTPUT.write_text(json.dumps(data, indent=1) + "\n")
    print(sha256(OUTPUT.read_bytes()).hexdigest())


if __name__ == "__main__":
    main(sys.argv[1:])
