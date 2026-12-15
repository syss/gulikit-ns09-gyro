"""Exercise the one-program flow with simulated devices and sudo. No hardware writes."""
import contextlib
import errno
import io
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import firmware
import loader
from cpu1 import FACTORY, container

stock = container(sys.argv[1])


def run(args, answers, installed=stock[0x70:0x84], forbid_write=False):
    """Simulated firmware.main: the descriptor must be closed on success and on error alike.
    forbid_write makes any write attempt raise AssertionError, which callers do not catch."""
    refused = AssertionError("write attempted") if forbid_write else None
    with (patch("builtins.input", side_effect=answers),
          patch.object(firmware, "UPDATERS", Path("/nonexistent-updaters")),
          patch.object(firmware, "choose_profile", side_effect=list(FACTORY.values())),
          patch.object(firmware, "prepare_device", return_value="/dev/sg3"),
          patch.object(firmware.os, "open", return_value=43),
          patch.object(firmware.os, "close") as close,
          patch.object(firmware, "scsi", return_value=installed),
          patch.object(firmware, "write", side_effect=refused) as write,
          contextlib.redirect_stdout(io.StringIO()) as output):
        try:
            firmware.main(args)
        finally:
            close.assert_called_once_with(43)
            if forbid_write:
                write.assert_not_called()
        return write, output.getvalue()


write, _ = run([], [sys.argv[1]])
write.assert_called_once_with(stock, fd=43)
write, _ = run(["--info"], [], forbid_write=True)
write.assert_not_called()
for reply in (b"short", bytes(20)):
    try:
        run([sys.argv[1]], [], reply, forbid_write=True)
    except ValueError:
        pass
    else:
        raise AssertionError("invalid device accepted")
events = []
with (patch.object(firmware, "choose_profile", side_effect=lambda slot, default: events.append("menu") or default),
      patch.object(firmware, "prepare_device", side_effect=lambda: events.append("device") or "/dev/sg3"),
      patch.object(firmware.os, "open", return_value=43), patch.object(firmware.os, "close"),
      patch.object(firmware, "scsi", return_value=stock[0x70:0x84]),
      patch.object(firmware, "write") as write,
      contextlib.redirect_stdout(io.StringIO())):
    firmware.main([sys.argv[1]])
assert events == ["menu"] * 4 + ["device"], events
write.assert_called_once_with(stock, fd=43)
print("PASS (simulated) all four menus come before the controller is needed")
print("PASS (simulated) no-argument factory selection flashes automatically, info reads only, "
      "invalid devices refused before any write, descriptor closed on every path")

for current, expected in ((119, 1), (118, 1), (11805, 1), (11901, 2), (11998, 99)):
    installed = stock[0x70:0x80] + current.to_bytes(4, "little")
    choices = dict(FACTORY)
    choices["X"] = ("X", True)
    with (patch.object(firmware, "choose_profile", side_effect=list(choices.values())),
          patch.object(firmware, "profiles", return_value=stock) as build,
          contextlib.redirect_stdout(io.StringIO())):
        firmware.select_profiles(stock, installed)
        build.assert_called_once_with(stock, choices, expected)
with (patch.object(firmware, "choose_profile", side_effect=list(choices.values())),
      patch.object(firmware, "profiles") as build):
    try:
        firmware.select_profiles(stock, stock[0x70:0x80] + (11999).to_bytes(4, "little"))
    except ValueError:
        pass
    else:
        raise AssertionError("revision wrapped")
    build.assert_not_called()
print("PASS automatic custom revision from installed version and refusal at exhausted revision 99")

sg3 = SimpleNamespace(st_mode=stat.S_IFCHR | 0o600, st_dev=5, st_ino=300, st_rdev=os.makedev(21, 3))
PINNED = os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC


@contextlib.contextmanager
def pinned(held=sg3, current=sg3):
    """Simulated O_PATH pin of /dev/sg3 as descriptor 7: fstat sees held, the path's lstat sees current."""
    with (patch.object(firmware.os, "open", return_value=7) as opened,
          patch.object(firmware.os, "fstat", return_value=held),
          patch.object(firmware.os, "stat", side_effect=[current]) as lstat,
          patch.object(firmware.os, "close") as close,
          patch.object(firmware.os, "getpid", return_value=4242)):
        yield SimpleNamespace(open=opened, stat=lstat, close=close)


with (patch.object(firmware.Path, "exists", return_value=False),
      patch.object(firmware, "find", side_effect=[SystemExit("No controller"), "/dev/sg3", "/dev/sg3", "/dev/sg3"]),
      patch.object(firmware.os, "access", return_value=False),
      patch.object(firmware.os, "geteuid", return_value=1000),
      patch.object(firmware.os, "getuid", return_value=1000),
      pinned() as node,
      patch.object(firmware.subprocess, "run") as sudo,
      patch("builtins.input", return_value=""),
      contextlib.redirect_stdout(io.StringIO())):
    assert firmware.prepare_device() == "/dev/sg3"
    assert [c.args[0] for c in sudo.call_args_list] == [
        ["sudo", "modprobe", "sg"], ["sudo", "chown", "1000", "/proc/4242/fd/7"]]
    node.open.assert_called_once_with("/dev/sg3", PINNED)
    node.stat.assert_called_once_with("/dev/sg3", follow_symlinks=False)
    node.close.assert_called_once_with(7)
with (patch.object(firmware.Path, "exists", return_value=True),
      patch.object(firmware, "find", return_value="/dev/sg3"),
      patch.object(firmware.os, "access", return_value=True),
      patch.object(firmware.subprocess, "run") as sudo):
    assert firmware.prepare_device() == "/dev/sg3"
    sudo.assert_not_called()
with (patch.object(firmware.Path, "exists", return_value=True),
      patch.object(firmware, "find", return_value="/dev/sg3"),
      patch.object(firmware.os, "access", return_value=False),
      pinned() as node,
      patch.object(firmware.subprocess, "run", side_effect=subprocess.CalledProcessError(1, ["sudo"])),
      contextlib.redirect_stdout(io.StringIO())):
    try:
        firmware.prepare_device()
    except subprocess.CalledProcessError:
        pass
    else:
        raise AssertionError("sudo failure ignored")
    node.close.assert_called_once_with(7)
with (patch.object(firmware.Path, "exists", return_value=True),
      patch.object(firmware, "find", side_effect=SystemExit("No controller")),
      patch("builtins.input", return_value="q")):
    try:
        firmware.prepare_device()
    except SystemExit as error:
        assert str(error) == "Cancelled."
    else:
        raise AssertionError("cancel ignored")
print("PASS sudo requested only for missing module/access, password failure stops, missing-device cancellation")

replaced = SimpleNamespace(**{**vars(sg3), "st_ino": 301})
for name, finds, current in (("replaced node", ["/dev/sg3"] * 2, replaced),
                             ("vanished node", ["/dev/sg3"] * 2, FileNotFoundError("/dev/sg3")),
                             ("loader gone on recheck", ["/dev/sg3", SystemExit("No controller")], sg3),
                             ("other loader on recheck", ["/dev/sg3", "/dev/sg4"], sg3)):
    with (patch.object(firmware.Path, "exists", return_value=True),
          patch.object(firmware, "find", side_effect=finds),
          patch.object(firmware.os, "access", return_value=False),
          pinned(current=current) as node,
          patch.object(firmware.subprocess, "run") as sudo,
          patch("builtins.input", return_value="q") as prompt,
          contextlib.redirect_stdout(io.StringIO())):
        try:
            firmware.prepare_device()
        except SystemExit as error:
            assert str(error) == "Cancelled.", name
        else:
            raise AssertionError(f"{name} accepted")
        prompt.assert_called_once()
        sudo.assert_not_called()
        node.close.assert_called_once_with(7)
with (patch.object(firmware.Path, "exists", return_value=True),
      patch.object(firmware, "find", return_value="/dev/sg3"),
      patch.object(firmware.os, "access", return_value=False),
      patch.object(firmware.os, "open", side_effect=FileNotFoundError("/dev/sg3")),
      patch.object(firmware.os, "close") as close,
      patch.object(firmware.subprocess, "run") as sudo,
      patch("builtins.input", return_value="q"),
      contextlib.redirect_stdout(io.StringIO())):
    try:
        firmware.prepare_device()
    except SystemExit as error:
        assert str(error) == "Cancelled."
    else:
        raise AssertionError("vanished path accepted")
    sudo.assert_not_called()
    close.assert_not_called()
for name, held in (("symlink", SimpleNamespace(**{**vars(sg3), "st_mode": stat.S_IFLNK | 0o777})),
                   ("block device", SimpleNamespace(**{**vars(sg3), "st_mode": stat.S_IFBLK | 0o600})),
                   ("non-sg character device", SimpleNamespace(**{**vars(sg3), "st_rdev": os.makedev(1, 3)}))):
    with (patch.object(firmware.Path, "exists", return_value=True),
          patch.object(firmware, "find", return_value="/dev/sg3"),
          patch.object(firmware.os, "access", return_value=False),
          pinned(held=held) as node,
          patch.object(firmware.subprocess, "run") as sudo,
          patch("builtins.input", side_effect=AssertionError("retried"))):
        try:
            firmware.prepare_device()
        except ValueError:
            pass
        else:
            raise AssertionError(f"{name} accepted")
        sudo.assert_not_called()
        node.stat.assert_not_called()
        node.close.assert_called_once_with(7)
with (patch.object(firmware.Path, "exists", return_value=True),
      patch.object(firmware, "find", return_value="/dev/sg3"),
      patch.object(firmware.os, "access", return_value=False),
      pinned() as node,
      patch.object(firmware.subprocess, "run", side_effect=SystemExit("other")),
      patch("builtins.input", side_effect=AssertionError("other exit retried")),
      contextlib.redirect_stdout(io.StringIO())):
    try:
        firmware.prepare_device()
    except SystemExit as error:
        assert str(error) == "other"
    else:
        raise AssertionError("other exit swallowed")
    node.close.assert_called_once_with(7)
print("PASS sudo chowns only the pinned sg inode via /proc; replaced, vanished or rechecked-away nodes "
      "ask again, symlinks and non-sg nodes are refused, other exits propagate, descriptor always closed")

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

def transport(enodev_block=None, first_status=bytes(20), first_status_error=None):
    """Simulated loader transport. Block numbers count F0 commands from 0."""
    sent = []

    def reply(fd, command, data=None, **options):
        assert fd == 43
        if command == loader.F1:
            assert data is None and not options
            return stock[0x70:0x84]
        if command == loader.F0:
            assert data is not None and not options
            sent.append(data)
            if len(sent) - 1 == enodev_block:
                raise OSError(errno.ENODEV, "No such device")
            return b""
        assert command == loader.F2 and data is None
        if options:  # the final status read, single try
            assert options == {"tries": 1}
            return bytes(20)
        assert len(sent) == 1, "intermediate status read outside block 0"
        if first_status_error:
            raise first_status_error
        return first_status

    return sent, reply


def transfer(**simulation):
    sent, reply = transport(**simulation)
    with (patch.object(loader, "find", side_effect=AssertionError("device reopened")),
          patch.object(loader, "scsi", side_effect=reply) as scsi,
          contextlib.redirect_stdout(io.StringIO()) as output):
        try:
            return loader.write(stock, fd=43), sent, scsi.call_args_list, output.getvalue()
        finally:
            assert all(c.args[0] == 43 for c in scsi.call_args_list)


def sequence(calls):
    return [(c.args[1], c.args[2] if len(c.args) > 2 else None, c.kwargs) for c in calls]


blocks = [stock[at:at + 512] for at in range(0, len(stock), 512)]
assert len(blocks) == 714 and b"".join(blocks) == stock
_, sent, calls, _ = transfer()
expected = ([(loader.F1, None, {}), (loader.F0, blocks[0], {}), (loader.F2, None, {})]
            + [(loader.F0, block, {}) for block in blocks[1:]] + [(loader.F2, None, {"tries": 1})])
assert sequence(calls) == expected
assert sent == blocks
print("PASS (simulated) exact order: version, block 0, status, blocks 1-713 in order, final status; one handle")

sent, reply = transport(enodev_block=100)
with (patch.object(loader, "find", side_effect=AssertionError("device reopened")),
      patch.object(loader, "scsi", side_effect=reply) as scsi,
      contextlib.redirect_stdout(io.StringIO())):
    try:
        loader.write(stock, fd=43)
    except OSError as error:
        assert error.errno == errno.ENODEV
    else:
        raise AssertionError("interior ENODEV treated as success")
    assert sent == blocks[:101]
    assert sequence(scsi.call_args_list)[-1] == (loader.F0, blocks[100], {})
print("PASS (simulated) ENODEV on interior block 100 raises and nothing further is sent")

result, sent, calls, output = transfer(enodev_block=713)
assert result is None and sent == blocks
assert sequence(calls)[-1] == (loader.F0, blocks[713], {})
assert sum(c.args[1] == loader.F2 for c in calls) == 1
assert "restarted after the last block" in output
print("PASS (simulated) ENODEV only on final block 713 is accepted as the loader's restart, no final status read")

sent, reply = transport(first_status=bytes([7]) + bytes(19))
with (patch.object(loader, "find", side_effect=AssertionError("device reopened")),
      patch.object(loader, "scsi", side_effect=reply) as scsi,
      contextlib.redirect_stdout(io.StringIO())):
    try:
        loader.write(stock, fd=43)
    except SystemExit as error:
        assert "error 7" in str(error)
    else:
        raise AssertionError("nonzero status after block 0 ignored")
    assert sent == blocks[:1]
    assert sequence(scsi.call_args_list) == expected[:3]
print("PASS (simulated) nonzero status after block 0 stops before block 1")

result, sent, calls, output = transfer(first_status_error=OSError(errno.EIO, "stalled"))
assert result is None and sent == blocks
assert sequence(calls) == expected
assert "Status after block 0 unreadable" in output
print("PASS (simulated) unreadable status after block 0 continues with all blocks, as the vendor updater does")
