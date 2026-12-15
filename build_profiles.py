"""Compile gyro.S once per version and record where each choice value sits: writes profiles.json.

cpu1.profiles fills these values in, so flashing custom profiles needs no compiler.
Needs Clang and LLD with the RISC-V target. After changing gyro.S run `make profiles.json`,
then put the printed SHA-256 into cpu1.PROFILE_TEMPLATE.
"""
import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

from cpu1 import PROFILE_HOOKS, PROFILE_ROUTINES, put_li

SOURCE = Path(__file__).with_name("gyro.S")
OUTPUT = Path(__file__).with_name("profiles.json")
SLOTS = ("SWITCH", "X", "A", "D")
# Generated with these values. A second value of the same instruction size finds each field:
# USB ids need a 32-bit li, radio ids and flags fit c.li, gyro.S keeps both masks 32-bit.
VALUES = {**{f"USB_{s}": 89 for s in SLOTS}, **{f"BT_{s}": 1 for s in SLOTS},
          **{f"FLAG_{s}": 0 for s in SLOTS}, "MOTION_MASK": 0, "NATIVE_MASK": 0}
OTHER = {"USB": 92, "BT": 6, "FLAG": 1, "MOTION": 78, "NATIVE": 78}


def assemble(base, values):
    """The sparse overlay Clang builds for one version and one set of choice values."""
    defines = (["-DV119"] if base == 119 else []) + ["-DCUSTOM"] + [f"-D{k}={v}" for k, v in values.items()]
    result = subprocess.run(["clang", *defines, "--target=riscv32", "-march=rv32imc", "-mabi=ilp32",
                             "-nostdlib", "-fuse-ld=lld", "-Wl,--image-base=0,-Ttext=0,--no-relax,--oformat=binary",
                             "-o", "/dev/stdout", "-x", "assembler-with-cpp", "-"],
                            input=SOURCE.read_bytes(), capture_output=True)
    if result.returncode:
        sys.exit(f"Profile compiler failed: {result.stderr.decode(errors='replace')}")
    return result.stdout


def regions(base, overlay):
    """What cpu1.profiles copies: the hooks and the routines in the padding."""
    return PROFILE_HOOKS + [(PROFILE_ROUTINES[base], len(overlay) - PROFILE_ROUTINES[base])]


def template(base):
    plain = assemble(base, VALUES)
    fields, seen = {}, set()
    for name in VALUES:
        other = OTHER[name.split("_")[0]]
        changed = assemble(base, {**VALUES, name: other})
        assert len(changed) == len(plain), f"{name} changes the layout"
        fields[name] = []
        for start, size in regions(base, plain):
            at = start
            while at < start + size:
                width = 4 if plain[at] & 3 == 3 else 2
                if plain[at:at + width] != changed[at:at + width]:
                    filled = bytearray(plain)
                    put_li(filled, at, other)  # refuses anything but li
                    assert filled[at:at + width] == changed[at:at + width] and at not in seen, (name, hex(at))
                    fields[name].append(at)
                    seen.add(at)
                at += width
        assert fields[name], f"{name} not found"
    return {"code": [[at, plain[at:at + size].hex()] for at, size in regions(base, plain)], "fields": fields}


def main():
    data = {"source": sha256(SOURCE.read_bytes()).hexdigest(), "values": VALUES,
            "versions": {str(base): template(base) for base in sorted(PROFILE_ROUTINES)}}
    OUTPUT.write_text(json.dumps(data, indent=1) + "\n")
    print(sha256(OUTPUT.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
