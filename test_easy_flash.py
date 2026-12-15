"""Exercise the one-program flow with simulated devices and sudo. No hardware writes."""
import contextlib
import io
import subprocess
import sys
from unittest.mock import patch

import firmware
import loader
from cpu1 import FACTORY, container

stock = container(sys.argv[1])


def run(args, answers, installed=stock[0x70:0x84]):
    with (patch("builtins.input", side_effect=answers),
          patch.object(firmware, "prepare_device", return_value="/dev/sg3"),
          patch.object(firmware.os, "open", return_value=43),
          patch.object(firmware.os, "close") as close,
          patch.object(firmware, "scsi", return_value=installed),
          patch.object(firmware, "write") as write,
          contextlib.redirect_stdout(io.StringIO()) as output):
        firmware.main(args)
        close.assert_called_once_with(43)
        return write, output.getvalue()


write, _ = run([], [sys.argv[1], *([""] * 7)])
write.assert_called_once_with(stock, fd=43)
write, _ = run(["--info"], [])
write.assert_not_called()
for reply in (b"short", bytes(20)):
    with patch.object(firmware, "write") as write:
        try:
            run([sys.argv[1]], [], reply)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid device accepted")
        write.assert_not_called()
print("PASS no-argument factory selection flashes automatically, info reads only, invalid devices refused")

for current, expected in ((119, 1), (11901, 2), (11998, 99)):
    installed = stock[0x70:0x80] + current.to_bytes(4, "little")
    with (patch("builtins.input", side_effect=["", "", "y", "", "", "", ""]),
          patch.object(firmware, "profiles", return_value=stock) as build,
          contextlib.redirect_stdout(io.StringIO())):
        firmware.select_profiles(stock, installed)
        choices = dict(FACTORY)
        choices["X"] = ("X", True)
        build.assert_called_once_with(stock, choices, expected)
with (patch("builtins.input", side_effect=["", "", "y", "", "", "", ""]),
      patch.object(firmware, "profiles") as build):
    try:
        firmware.select_profiles(stock, stock[0x70:0x80] + (11999).to_bytes(4, "little"))
    except ValueError:
        pass
    else:
        raise AssertionError("revision wrapped")
    build.assert_not_called()
print("PASS automatic custom revision from installed version and refusal at exhausted revision 99")

with (patch.object(firmware.Path, "exists", return_value=False),
      patch.object(firmware, "find", side_effect=[SystemExit("No pad"), "/dev/sg3", "/dev/sg3"]),
      patch.object(firmware.os, "access", return_value=False),
      patch.object(firmware.os, "geteuid", return_value=1000),
      patch.object(firmware.os, "getuid", return_value=1000),
      patch.object(firmware.subprocess, "run") as sudo,
      patch("builtins.input", return_value="")):
    assert firmware.prepare_device() == "/dev/sg3"
    assert [c.args[0] for c in sudo.call_args_list] == [
        ["sudo", "modprobe", "sg"], ["sudo", "chown", "1000", "/dev/sg3"]]
with (patch.object(firmware.Path, "exists", return_value=True),
      patch.object(firmware, "find", return_value="/dev/sg3"),
      patch.object(firmware.os, "access", return_value=True),
      patch.object(firmware.subprocess, "run") as sudo):
    assert firmware.prepare_device() == "/dev/sg3"
    sudo.assert_not_called()
with (patch.object(firmware.Path, "exists", return_value=True),
      patch.object(firmware, "find", return_value="/dev/sg3"),
      patch.object(firmware.os, "access", return_value=False),
      patch.object(firmware.subprocess, "run", side_effect=subprocess.CalledProcessError(1, ["sudo"]))):
    try:
        firmware.prepare_device()
    except subprocess.CalledProcessError:
        pass
    else:
        raise AssertionError("sudo failure ignored")
with (patch.object(firmware.Path, "exists", return_value=True),
      patch.object(firmware, "find", side_effect=SystemExit("No pad")),
      patch("builtins.input", return_value="q")):
    try:
        firmware.prepare_device()
    except SystemExit as error:
        assert str(error) == "Cancelled."
    else:
        raise AssertionError("cancel ignored")
print("PASS sudo requested only for missing module/access, password failure stops, missing-device cancellation")

with (patch.object(firmware.Path, "exists", return_value=True),
      patch.object(firmware, "find", side_effect=["/dev/sg3", "/dev/sg4", "/dev/sg4", "/dev/sg4"]),
      patch.object(firmware.os, "access", return_value=True)):
    assert firmware.prepare_device() == "/dev/sg4"
with (patch.object(firmware.Path, "exists", return_value=True),
      patch.object(firmware, "find", return_value="/dev/sda"),
      patch.object(firmware.subprocess, "run") as sudo):
    try:
        firmware.prepare_device()
    except ValueError:
        pass
    else:
        raise AssertionError("non-loader path accepted")
    sudo.assert_not_called()
print("PASS device replacement is checked again and privilege changes are limited to sg nodes")

with (patch.object(loader, "find", side_effect=AssertionError("device reopened")),
      patch.object(loader, "scsi", side_effect=OSError("disconnected"))):
    try:
        loader.write(stock, fd=43)
    except OSError:
        pass
    else:
        raise AssertionError("disconnect ignored")
print("PASS writer retains the selected device descriptor and stops on disconnect")

def reply(fd, command, data=None, **options):
    assert fd == 43
    return stock[0x70:0x84] if command == loader.F1 else b"" if data else bytes(20)


with (patch.object(loader, "find", side_effect=AssertionError("device reopened")),
      patch.object(loader, "scsi", side_effect=reply) as scsi,
      contextlib.redirect_stdout(io.StringIO())):
    loader.write(stock, fd=43)
    assert sum(c.args[1] == loader.F0 for c in scsi.call_args_list) == 714
    assert sum(c.args[1] == loader.F2 for c in scsi.call_args_list) == 2
print("PASS all 714 blocks and status reads use the original open device handle")
