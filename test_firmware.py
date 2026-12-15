"""python3 test_firmware.py UPDATER...  (GuliKit updater .exe files or their download .zip)

Each yields one container with valid checksums, also from an unknown file (the EXE shifted by
1234 bytes, so neither its hash nor the container offset is a known one), and one damaged byte
inside the container is refused.
"""
import sys
import tempfile
import zipfile
from hashlib import sha256
from pathlib import Path

from cpu1 import container
from loader import version

for path in sys.argv[1:]:
    fot = container(path)
    if not zipfile.is_zipfile(path):
        pe = Path(path).read_bytes()
        at = pe.find(fot)
        broken = bytearray(pe)
        broken[at + 0x800] ^= 1
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "shifted.exe").write_bytes(bytes(1234) + pe)
            assert container(Path(folder, "shifted.exe")) == fot
            Path(folder, "broken.exe").write_bytes(broken)
            try:
                container(Path(folder, "broken.exe"))
            except ValueError:
                pass
            else:
                raise AssertionError("damaged container accepted")
    print(f"PASS {path}: {version(fot[0x70:0x84])} sha256 {sha256(fot).hexdigest()}")
