"""Reject unsafe inputs before device access and reject unexpected generated changes."""
import contextlib
import io
import sys
import tempfile
import zipfile
from binascii import crc_hqx
from struct import pack_into
from pathlib import Path
from unittest.mock import patch

import cpu1
import firmware

updater = Path(sys.argv[1])
source = firmware.load_updater(updater)
firmware.validate_image(source, source)
with tempfile.TemporaryDirectory() as folder:
    folder = Path(folder)
    inputs = []
    for name in ("gyro.bin", "gyro119.bin", "switch119.bin"):
        target = folder / name
        target.write_bytes(Path(name).read_bytes())
        inputs.append(target)
    raw = folder / "raw.fot"
    raw.write_bytes(source)
    inputs.append(raw)
    disguised = folder / "raw.exe"
    disguised.write_bytes(source)
    inputs.append(disguised)
    overlay_exe = folder / "overlay.exe"
    overlay_exe.write_bytes((b"MZ" + Path("gyro119.bin").read_bytes()).ljust(2245632, b"\0"))
    inputs.append(overlay_exe)
    code, _ = cpu1.check(source)
    changed = bytearray(code)
    changed[0x10000] ^= 1
    modified = cpu1.encode(source, changed)
    unknown = folder / "unknown.exe"
    original_exe = updater.read_bytes()
    unknown.write_bytes(original_exe.replace(source, modified))
    inputs.append(unknown)
    zipped = folder / "overlay.zip"
    with zipfile.ZipFile(zipped, "w") as archive:
        archive.writestr("overlay.exe", Path("gyro119.bin").read_bytes())
    inputs.append(zipped)
    raw_zip = folder / "raw.zip"
    with zipfile.ZipFile(raw_zip, "w") as archive:
        archive.writestr("stock.fot", source)
    inputs.append(raw_zip)
    for file in inputs:
        with (patch.object(firmware, "prepare_device", side_effect=AssertionError("device accessed")),
              patch.object(firmware, "write", side_effect=AssertionError("write attempted")),
              contextlib.redirect_stdout(io.StringIO())):
            try:
                firmware.main([str(file)])
            except ValueError:
                pass
            else:
                raise AssertionError(f"unsafe input accepted: {file}")
        print("PASS rejected before device access", file.name)
    valid_zip = folder / "stock.zip"
    with zipfile.ZipFile(valid_zip, "w") as archive:
        archive.writestr("irrelevant.fot", b"untrusted container")
        archive.writestr("updater.exe", original_exe)
    assert firmware.load_updater(valid_zip) == source
    mixed = dict(cpu1.FACTORY)
    mixed["Switch"] = ("Switch", False)
    valid = cpu1.profiles(source, mixed, 7)
    firmware.validate_image(source, valid)
    with patch.object(cpu1.Path, "read_bytes", return_value=b"unreviewed source"):
        try:
            cpu1.profiles(source, mixed, 7)
        except ValueError as error:
            assert "Unverified profile assembly" in str(error)
        else:
            raise AssertionError("edited assembly accepted")
    bad_code, _ = cpu1.check(valid)
    bad_code = bytearray(bad_code)
    bad_code[0x10000] ^= 1
    bad = cpu1.encode(valid, bad_code)
    with (patch.object(firmware, "prepare_device", return_value="/dev/sg3"),
          patch.object(firmware.os, "open", return_value=43),
          patch.object(firmware.os, "close"),
          patch.object(firmware, "scsi", return_value=source[0x70:0x84]),
          patch.object(firmware, "choose_all", return_value=mixed),
          patch.object(firmware, "select_profiles", return_value=bad),
          patch.object(firmware, "write") as write,
          contextlib.redirect_stdout(io.StringIO())):
        try:
            firmware.main([str(updater)])
        except ValueError as error:
            assert "outside the profile hooks" in str(error), error
        else:
            raise AssertionError("unexpected valid-CRC code change reached writer")
        write.assert_not_called()
    damaged = bytearray(valid)
    damaged[0x800] ^= 1
    try:
        firmware.validate_image(source, damaged)
    except ValueError:
        pass
    else:
        raise AssertionError("corrupted generated image accepted")
    settings = bytearray(valid)
    settings[0x58510] ^= 1
    for field, start, end in ((0x84, 0x58400, 0x58600), (0x8a, 0x58400, 0x59400), (0xfe, 0, 0xfe)):
        pack_into("<H", settings, field, crc_hqx(settings[start:end], 0xffff))
    settings[0x58200:0x58400] = settings[:512]
    cpu1.check(settings)
    try:
        firmware.validate_image(source, settings)
    except ValueError:
        pass
    else:
        raise AssertionError("unrelated settings change accepted")
    print("PASS known ZIP, generated gyro-off image, corruption and valid-CRC code/settings guards")
