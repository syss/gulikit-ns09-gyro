"""Drive the actual curses picker through a pseudoterminal. Never accesses a controller."""
import fcntl
import os
import pty
import select
import struct
import subprocess
import sys
import termios
import time

from firmware import OPTIONS


def pick(keys, slot="X", default=("Switch", True)):
    master, slave = pty.openpty()
    before = termios.tcgetattr(slave)
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
    code = f"import firmware; print('RESULT', firmware.choose_profile({slot!r}, {default!r}), flush=True)"
    process = subprocess.Popen([sys.executable, "-c", code], stdin=slave, stdout=slave, stderr=slave,
                               env={**os.environ, "TERM": "xterm-256color"})
    transcript = bytearray()
    sent = False
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if select.select([master], [], [], 0.1)[0]:
                transcript.extend(os.read(master, 16384))
            if not sent and b"Enter: select" in transcript:
                os.write(master, keys)
                sent = True
            if process.poll() is not None:
                while select.select([master], [], [], 0)[0]:
                    transcript.extend(os.read(master, 16384))
                break
        else:
            raise AssertionError("Terminal selection timed out")
        assert termios.tcgetattr(slave) == before, "terminal settings not restored"
        return process.returncode, bytes(transcript)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        os.close(master)
        os.close(slave)


for index, expected in enumerate(OPTIONS):
    status, transcript = pick(b"\x1bOB" * index + b"\r")
    assert status == 0 and ("RESULT " + str(expected)).encode() in transcript, transcript
    print("PASS Down and Enter select", expected)
status, transcript = pick(b"\x1bOA\r")
assert status == 0 and ("RESULT " + str(OPTIONS[-1])).encode() in transcript
status, transcript = pick(b"\x1b[B\r")
assert status == 0 and ("RESULT " + str(OPTIONS[1])).encode() in transcript
from firmware import FACTORY
for slot, default in FACTORY.items():
    status, transcript = pick(b"\r", slot, default)
    assert status == 0 and ("RESULT " + str(default)).encode() in transcript
status, transcript = pick(b"q")
assert status != 0 and b"RESULT " not in transcript
status, transcript = pick(b"\x1b")
assert status != 0 and b"RESULT " not in transcript
print("PASS Up wraps, normal-mode arrows, factory defaults, q/Escape cancel, and terminal restoration")
