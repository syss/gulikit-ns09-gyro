"""Drive the real one-screen TUI through a pseudoterminal. Never accesses a controller."""
import fcntl
import os
import pty
import select
import struct
import subprocess
import sys
import termios
import time

import firmware
from cpu1 import FACTORY, STOCK_NAMES

# Child: firmware.main with two fake updaters; flash() only reports what it was given.
CHILD = r'''
import sys
from pathlib import Path
from unittest.mock import patch
import firmware

def image(v):
    out = bytearray(0x84)
    out[0x80:0x84] = v.to_bytes(4, "little")
    return bytes(out)

def flash(source, choices, output=None, wait=None, names=None, extras=(), colours=None):
    if "--wait" in sys.argv:
        for _ in range(40):
            wait("No loader found: test")
        raise AssertionError("q did not cancel")
    print("not shown outside the TUI")
    return "RESULT " + repr((source[0x80], sorted(choices.items()), output, sorted(names.items()), tuple(extras),
                             colours and colours.hex()))

found = [(Path("NS09_V1.18.zip"), image(118)), (Path("GuliKit_KingKong2_NS08_NS09_V1.19.zip"), image(119))]
args = [a for a in sys.argv[1:] if a != "--wait"]
with (patch.object(firmware, "available", return_value=found), patch.object(firmware, "flash", side_effect=flash),
      patch.object(firmware, "find", side_effect=AssertionError("device touched while choosing"))):
    try:
        firmware.main(args)
    except SystemExit as error:
        print("EXIT", error.code)
        sys.exit(1)
'''
UP, DOWN, RIGHT, LEFT = b"\x1b[A", b"\x1bOB", b"\x1bOC", b"\x1b[D"  # both arrow encodings in use


def run(steps, args=(), rows=30, cols=80):
    """steps: (text to wait for, keys to send). Returns exit status and the whole transcript."""
    master, slave = pty.openpty()
    before = termios.tcgetattr(slave)
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    process = subprocess.Popen([sys.executable, "-c", CHILD, *args], stdin=slave, stdout=slave, stderr=slave,
                               env={**os.environ, "TERM": "xterm-256color"})
    transcript, pending, seen = bytearray(), list(steps), 0
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if select.select([master], [], [], 0.1)[0]:
                transcript.extend(os.read(master, 65536))
            if pending and transcript.find(pending[0][0], seen) >= 0:
                seen = len(transcript)
                os.write(master, pending.pop(0)[1])
            if process.poll() is not None:
                while select.select([master], [], [], 0.1)[0]:
                    transcript.extend(os.read(master, 65536))
                break
        else:
            raise AssertionError(f"TUI timed out: {bytes(transcript[-400:])}")
        assert termios.tcgetattr(slave) == before, "terminal settings not restored"
        return process.returncode, bytes(transcript)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        os.close(master)
        os.close(slave)


def result(version, choices, output=None, extras=(), colours=None, **names):
    names = sorted({**STOCK_NAMES, **names}.items())
    return ("RESULT " + repr((version, sorted(choices.items()), output, names, tuple(extras), colours))).encode()


done = (b"Press any key", b"x")
status, out = run([(b"Enter flash", b"\r"), done])
assert status == 0 and result(119, FACTORY) in out, out[-400:]
assert b"not shown outside the TUI" not in out.split(b"RESULT")[-1]
for text in (b"Firmware", b"1.19", b"Switch mode", b"D mode", b"Switch Pro", b"DirectInput", b"factory 1.19"):
    assert text in out, text
print("PASS newest firmware preselected, Enter keeps factory choices, output stays inside the TUI")

edits = LEFT + DOWN + b"g" + DOWN + RIGHT + b"g" + DOWN + DOWN + LEFT + b"\r"
expected = {"Switch": ("Switch", False), "X": ("A", True), "A": ("A", False), "D": ("A", False)}
status, out = run([(b"Enter flash", edits), done])
assert status == 0 and result(118, expected) in out, out[-400:]
assert b"changed" in out and b"gyro zeroed, accel kept" in out and b"USB gyro, needs helper" in out
print("PASS Left/Right change firmware and types, g toggles gyro, rows show changed and gyro notes")

status, out = run([(b"Enter flash", DOWN + b"g" + DOWN + RIGHT + b"r\r"), done])
assert status == 0 and result(119, FACTORY) in out
status, out = run([(b"Enter flash", DOWN + b"g" + b"rr\r"), done])
assert status == 0 and result(119, {**FACTORY, "Switch": ("Switch", False)}) in out, out[-400:]
status, out = run([(b"Enter flash", DOWN + b"g" + b"rrr\r"), done])
assert status == 0 and result(119, FACTORY) in out, out[-400:]
assert b"r factory/back" in out
status, out = run([(b"Enter flash", DOWN * 4 + RIGHT + b"\r"), done])
assert status == 0 and result(119, {**FACTORY, "D": ("Switch", True)}) in out
status, out = run([(b"Enter flash", DOWN + RIGHT + b"\r"), done])
assert status == 0 and result(119, {**FACTORY, "Switch": ("X", False)}) in out
print("PASS r restores factory, a second r brings the choices back, Up and Right wrap around, Switch Pro turns gyro on, other types off")

SWITCH_NAME = DOWN * 5  # first name row; Up from the Firmware row wraps to the DirectInput name
status, out = run([(b"Enter flash", SWITCH_NAME + RIGHT + b"\r"), done])
assert status == 0 and result(119, FACTORY, Switch="KingKong 2 Pro") in out, out[-400:]
assert b"a Switch may want Pro Controller" in out and b"type the name" in out
D_NAME = UP * 7  # Up from the Firmware row wraps to Colours, then the five extras, then the DirectInput name
status, out = run([(b"Enter flash", D_NAME + RIGHT + UP + b"Android" + UP + RIGHT + RIGHT + b"\r"), done])
assert status == 0 and result(119, FACTORY, D="KK2 DInput", A="Android", X="Controller") in out, out[-400:]
status, out = run([(b"Enter flash", SWITCH_NAME + b"Kq2gr\r"), done])
assert status == 0 and result(119, FACTORY, Switch="Kq2gr") in out, out[-400:]
status, out = run([(b"Enter flash", DOWN * 6 + b"abcdefghijklmnop\r"), done])
assert status == 0 and result(119, FACTORY, X="abcdefghij") in out, out[-400:]
status, out = run([(b"Enter flash", SWITCH_NAME + b"\x7f" * 14 + b"\r"), (b"1-14 characters", b"Z\r"), done])
assert status == 0 and result(119, FACTORY, Switch="Z") in out, out[-400:]
status, out = run([(b"Enter flash", SWITCH_NAME + RIGHT + UP + b"r" + b"r\r"), done])
assert status == 0 and result(119, FACTORY, Switch="KingKong 2 Pro") in out, out[-400:]
status, out = run([(b"Enter flash", SWITCH_NAME + RIGHT + UP + b"r\r"), done])
assert status == 0 and result(119, FACTORY) in out, out[-400:]
status, out = run([(b"Enter flash", DOWN * 2 + LEFT + b"\r"), done])
assert status == 0 and result(119, {**FACTORY, "X": ("Switch", True)}) in out and b"not used by any mode" in out
print("PASS name rows: suggestions and Switch warning, typing replaces them, q types, length limits, "
      "empty name blocks Enter, r resets and restores names")

for keys in (b"q", b"\x1b", UP + b"\x1b"):
    status, out = run([(b"Enter flash", keys)])
    assert status != 0 and b"RESULT" not in out
status, out = run([(b"Enlarge", b"\rq")], rows=30, cols=79)
assert status != 0 and b"RESULT" not in out
status, out = run([(b"Enlarge", b"\rq")], rows=29, cols=80)
assert status != 0 and b"RESULT" not in out
print("PASS q and Escape quit, a too small terminal ignores Enter")

EXTRA = DOWN * 9  # first extras row: Guide
status, out = run([(b"Enter flash", EXTRA + RIGHT + DOWN + DOWN + LEFT + DOWN + RIGHT + b"\r"), done])
assert status == 0 and result(119, FACTORY, extras=("guide", "rumble", "battery")) in out, out[-400:]
for text in (b"Extras", b"held", b"8-bit", b"proportional", b"5 levels", b"set others with --colours",
             b"Xbox 360 type, stays while held", b"USB strings 0x48 and 0x49"):
    assert text in out, text
status, out = run([(b"Enter flash", EXTRA + RIGHT + RIGHT + DOWN * 4 + RIGHT + b"\r"), done])
assert status == 0 and result(119, FACTORY, extras=("frame",)) in out and b"raw frame" in out, out[-400:]
status, out = run([(b"Enter flash", EXTRA + RIGHT + b"r\r"), done])
assert status == 0 and result(119, FACTORY) in out, out[-400:]
status, out = run([(b"Enter flash", EXTRA + RIGHT + b"rr\r"), done])
assert status == 0 and result(119, FACTORY, extras=("guide",)) in out, out[-400:]
status, out = run([(b"Enter flash", UP + RIGHT + b"\r"), done])  # Colours without --colours stays stock
assert status == 0 and result(119, FACTORY) in out, out[-400:]
status, out = run([(b"Enter flash", UP + RIGHT + b"\r"), done], ["--colours", "1e1e1e,ff3c28"])
assert status == 0 and result(119, FACTORY, colours="1e1e1eff3c28ffffffffffff") in out, out[-400:]
assert b"1e1e1e ff3c28 ffffff ffffff" in out
status, out = run([(b"Enter flash", b"\r"), done], ["--colours", "1e1e1e,ff3c28"])
assert status == 0 and result(119, FACTORY) in out, out[-400:]
print("PASS extras rows switch extras on and off, r resets them, Colours offers --colours only")

status, out = run([(b"Enter save", b"\r"), done], ["--output", "/nonexistent-dir/out.fot"])
assert status == 0 and result(119, FACTORY, "/nonexistent-dir/out.fot") in out
print("PASS --output saves through the same screen")

status, out = run([(b"Enter flash", b"\r"), (b"Hold Set + A", b"q"), done], ["--wait"])
assert status != 0 and b"EXIT Cancelled." in out, out[-400:]
for step in firmware.STEPS:
    assert step.strip().encode() in out, step
print("PASS waiting shows the upgrade-mode steps in the TUI, q cancels")

log = firmware.Log()
log.write("Controller found\nwriting\r1/3")
log.write("\r2/3")
log.write("\nTransfer finished")
assert log.lines == ["Controller found", "2/3", "Transfer finished"], log.lines
print("PASS log keeps lines and rewrites progress on carriage return")
