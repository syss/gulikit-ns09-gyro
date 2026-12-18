"""Offline profile and selector checks. Run with the stock V1.18 and V1.19 updaters."""
import contextlib
import io
import itertools
import json
import sys
import tempfile
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import build_profiles
import cpu1
import firmware
from loader import version
from verify import Machine, MODES, check_update


# Byte 2 of the example factory address 98:B6:E9:12:34:56 in each physical slot.
STOCK_ADDRESS = {"Switch": 0xe9, "X": 0xea, "A": 0xea, "D": 0xe8}
SLOT_ADDRESS = {"Switch": 0xe9, "X": 0xea, "A": 0xeb, "D": 0xe8}


def cli(fot, choices, output=None):
    """firmware.flash as the TUI calls it after Enter, without questions."""
    with (patch("builtins.input", side_effect=AssertionError("unexpected question")),
          contextlib.redirect_stdout(io.StringIO())):
        return firmware.flash(fot, dict(choices), output and str(output))


for updater in sys.argv[1:]:
    fot = cpu1.container(updater)
    with patch.object(cpu1, "profile_code", side_effect=AssertionError("factory built")):
        assert cpu1.profiles(fot, cpu1.FACTORY, None) == fot
        with tempfile.TemporaryDirectory() as folder, patch.object(firmware, "find", side_effect=AssertionError("device access")):
            out = Path(folder, "stock.fot")
            cli(fot, cpu1.FACTORY, out)
            assert out.read_bytes() == fot
            try:
                cli(fot, cpu1.FACTORY, out)
            except FileExistsError:
                pass
            else:
                raise AssertionError("existing file overwritten")
    print("PASS factory CLI and builder byte identity", updater, version(fot[0x70:0x84]))
    stock, resources = cpu1.check(fot)
    series = f"{fot[0x80] // 100}.{fot[0x80] % 100}"  # 1.18 or 1.19
    for protocol in cpu1.FACTORY:
        choices = {slot: (protocol, True) for slot in cpu1.FACTORY}
        image = cpu1.profiles(fot, choices, 3)
        code, res = cpu1.check(image)
        assert resources == res and version(image[0x70:0x84]) == series + ".3"
        firmware.validate_image(fot, image)
        for slot in cpu1.FACTORY:
            trial, reference, physical = Machine(code), Machine(stock), Machine(stock)
            trial.select(slot, protocol)
            reference.select(protocol)
            physical.select(slot)
            radio, reads = trial.radio()
            assert radio == reference.radio()[0] and reads == physical.radio()[1]
            for kind in (1, 2):
                assert trial.descriptor(kind) == reference.descriptor(kind)
            if protocol != "X":
                assert trial.descriptor(0x22) == reference.descriptor(0x22)
            for index in range(4):
                assert trial.descriptor(3, index) == reference.descriptor(3, index)
            for controls in (bytes(11), bytes([255]) * 11):
                assert trial.report(protocol, controls, (120, -240, 360)) == reference.report(protocol, controls, (120, -240, 360))
                trial.motion(protocol != "Switch")
            # Bluetooth address byte 2: stock by radio identity, custom by physical slot.
            assert physical.address()[2] == STOCK_ADDRESS[slot] and trial.address()[2] == SLOT_ADDRESS[slot]
            trial.u.mem_write(trial.latch, b"\0")  # no slot latched yet: the factory address
            assert trial.address() == bytes.fromhex("98b6e9123456")
        print("PASS all physical slots mapped to", protocol, "controls, descriptors, radio, pairing offsets, gyro"
              " and a Bluetooth address per slot")
    mixed = {"Switch": ("A", True), "X": ("Switch", True), "A": ("D", False), "D": ("X", True)}
    image = cpu1.profiles(fot, mixed, 4)
    firmware.validate_image(fot, image)
    code, _ = cpu1.check(image)
    trial = Machine(code)
    for slot in ("D", "X", "A", "Switch", "D"):
        protocol, motion = mixed[slot]
        trial.select(slot, protocol)
        trial.radio()
        trial.report(protocol, bytes(11), (120, -240, 360))
        trial.motion(motion and protocol != "Switch")
        trial.u.mem_write(trial.latch, b"\xff")
        trial.motion(False)
    check_update(stock, fot, image, True)
    check_update(code, image, fot, True)
    print("PASS mixed profiles, per-slot gyro on/off, transitions and original loader header decisions")
    disabled = cpu1.profiles(fot, {s: ("Switch", False) for s in cpu1.FACTORY}, 6)
    firmware.validate_image(fot, disabled)
    disabled_code, _ = cpu1.check(disabled)
    for slot in cpu1.FACTORY:
        trial, reference = Machine(disabled_code), Machine(stock)
        trial.select(slot, "Switch")
        reference.select("Switch")
        for rates in ((120, -240, 360), (-300, 400, -500)):
            report = trial.report("Switch", bytes(11), rates)
            expected = bytearray(reference.report("Switch", bytes(11), rates))
            for start in (19, 31, 43):
                expected[start:start + 6] = bytes(6)
            assert report == expected
            trial.motion(False)
    print("PASS Switch gyro off in every slot clears all gyro samples, preserves acceleration and controls")
    with patch.object(cpu1, "PROFILE_TEMPLATE", "0" * 64):
        try:
            cpu1.profiles(fot, mixed, 4)
        except ValueError as error:
            assert "Unverified profiles.json" in str(error)
        else:
            raise AssertionError("changed profiles.json accepted")
    base = fot[0x80]
    stored = json.loads(Path(cpu1.__file__).with_name("profiles.json").read_text())
    assert stored["source"] == sha256(build_profiles.SOURCE.read_bytes()).hexdigest(), "gyro.S changed: make profiles.json"
    assert build_profiles.template(base) == stored["versions"][str(base)], "profiles.json is stale: make profiles.json"
    # Every type and gyro in every slot, every gyro pattern: filled template == Clang's build, byte for byte.
    options = [(protocol, gyro) for protocol in cpu1.FACTORY for gyro in (True, False)]
    covering = [{**cpu1.FACTORY, slot: option} for slot in cpu1.FACTORY for option in options]
    for pattern in itertools.product(("native", "motion", None), repeat=4):
        choices = {}
        for i, (slot, kind) in enumerate(zip(cpu1.FACTORY, pattern)):
            other = "XAD"[(i + len(covering)) % 3]  # rotate X, A, D
            choices[slot] = ("Switch", True) if kind == "native" else (other, kind == "motion")
        covering.append(choices)
    for choices in covering:
        values = cpu1.choice_values(choices)
        overlay = build_profiles.assemble(base, values)
        expected = bytearray(stock)
        for at, size in build_profiles.regions(base, overlay):
            expected[at:at + size] = overlay[at:at + size]
        assert cpu1.profile_code(stock, base, values) == expected, choices
    print("PASS profiles.json is current; filled template equals Clang for", len(covering), "choice sets", series)
    # Type names: each type's USB product string and Bluetooth name change, nothing else does.
    spots = cpu1.name_spots(stock)
    allowed = [(at, at + size) for pair in spots.values() for at, size in pair]
    all_switch = {slot: ("Switch", True) for slot in cpu1.FACTORY}
    longest = {kind: "".join(chr(0x21 + (i * 7 + n) % 94) for i in range(cpu1.name_limit(kind)))
               for n, kind in enumerate(cpu1.TYPE_NAMES)}
    for names in ({"Switch": "KingKong 2 Pro"}, {"A": "Android"}, {"X": "K", "D": "a~Z 9", "Switch": "S"}, longest):
        for choices in (cpu1.FACTORY, all_switch, {"Switch": ("D", False), "X": ("A", True), "A": ("X", False), "D": ("Switch", True)}):
            image = cpu1.profiles(fot, choices, 2, names)
            firmware.validate_image(fot, image)
            code, res = cpu1.check(image)
            plain = stock if choices == cpu1.FACTORY else cpu1.check(cpu1.profiles(fot, choices, 2))[0]
            assert res == resources and all(any(a <= i < b for a, b in allowed) for i in range(len(code)) if code[i] != plain[i])
            for slot, (kind, _) in choices.items():
                trial, reference = Machine(code), Machine(plain)
                trial.select(slot, kind)
                reference.select(slot, kind)
                (bt, radio_name), _ = trial.radio()
                (stock_bt, stock_name), _ = reference.radio()
                name = names.get(kind)
                assert bt == stock_bt and radio_name == (name or stock_name), (slot, kind, radio_name)
                product = trial.descriptor(3, 2)
                if name:
                    assert product == bytes([2 + 2 * len(name), 3]) + name.encode("utf-16-le"), product
                else:
                    assert product == reference.descriptor(3, 2)
                for index in (0, 1, 3):  # language, manufacturer and the third string stay as they were
                    if not (kind == "A" or kind == "D") or index != 3 or "X" not in names:
                        assert trial.descriptor(3, index) == reference.descriptor(3, index), (slot, kind, index)
    for kind, bad in (("Switch", ""), ("Switch", " KK"), ("A", "KK "), ("Switch", "x" * 15), ("X", "x" * 11),
                      ("A", "x" * 21), ("D", "Contr\u00f4ller"), ("D", "tab\t"), ("A", 5), ("Q", "Name")):
        try:
            cpu1.profiles(fot, cpu1.FACTORY, 2, {kind: bad})
        except ValueError:
            pass
        else:
            raise AssertionError(f"{kind} name {bad!r} accepted")
    for kind, ((usb, usb_size), (bluetooth, size)) in spots.items():
        for at in (usb - 1, usb + usb_size, bluetooth + size):  # bytes just outside the name slots
            code = bytearray(cpu1.check(cpu1.profiles(fot, cpu1.FACTORY, 2, {kind: "KK"}))[0])
            code[at] ^= 0x41
            try:
                firmware.validate_image(fot, cpu1.numbered(fot, code, 2))
            except ValueError:
                pass
            else:
                raise AssertionError(f"change next to the {kind} name accepted")
    print("PASS type names in USB and Bluetooth for every slot and type, other strings and code unchanged, "
          "bad names and changes beside the slots refused", series)
    for choices in ({}, {**mixed, "D": ("bad", True)}, {**mixed, "X": ("Switch", "off")}):
        try:
            cpu1.profiles(fot, choices, 4)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid mapping accepted")
    # Default factory mapping plus private gyro on X, followed by automatic flashing.
    expected = dict(cpu1.FACTORY)
    expected["X"] = ("X", True)
    built = cpu1.profiles(fot, expected, 1)
    with (patch.object(firmware, "prepare_device", return_value="/dev/mock"),
          patch.object(firmware.os, "access", return_value=True),
          patch.object(firmware.os, "open", return_value=42), patch.object(firmware.os, "close"),
          patch.object(firmware, "scsi", return_value=fot[0x70:0x84]),
          patch.object(firmware, "profiles", return_value=built),
          patch.object(firmware, "write") as write):
        cli(fot, expected)
        write.assert_called_once_with(built, fd=42)
    with tempfile.TemporaryDirectory() as folder, patch.object(firmware, "find", side_effect=AssertionError("device access")):
        target = Path(folder, "custom.fot")
        cli(fot, expected, target)
        assert target.read_bytes() == built
    print("PASS custom CLI save, selection serialization and automatic flash", series)
    other = 11905 if fot[0x80] == 118 else 11805  # a custom build of the other version
    for current, revision in ((fot[0x80], 1), (fot[0x80] * 100 + 3, 4), (fot[0x80] * 100 + 98, 99), (other, 1)):
        installed = fot[0x70:0x80] + current.to_bytes(4, "little")
        with (patch.object(firmware, "profiles", return_value=fot) as build, contextlib.redirect_stdout(io.StringIO())):
            firmware.select_profiles(fot, installed, expected)
            build.assert_called_once_with(fot, expected, revision, None)
    print("PASS next revision follows the installed", series, "build, other series start at 1")
with tempfile.TemporaryDirectory() as folder:
    for updater in sys.argv[1:]:
        Path(folder, Path(updater).name).write_bytes(Path(updater).read_bytes())
    Path(folder, "junk.zip").write_bytes(b"not a zip")
    Path(folder, "raw.fot").write_bytes(cpu1.container(sys.argv[-1]))
    with patch.object(firmware, "UPDATERS", Path(folder)):
        found = firmware.available()
    newest = max(cpu1.container(u)[0x80:0x84] for u in sys.argv[1:])
    assert [image for _, image in found] == sorted((cpu1.container(u) for u in sys.argv[1:]), key=lambda i: i[0x80:0x84][::-1])
    assert found[-1][1][0x80:0x84] == newest, [path for path, _ in found]
    with patch.object(firmware, "UPDATERS", Path(folder, "empty")):
        assert firmware.available() == []
print("PASS updaters/ lists every verified updater oldest first, junk and raw images skipped")
