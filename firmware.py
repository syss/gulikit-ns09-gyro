"""Choose NS09 CPU1 firmware and each mode's controller type in one screen, then flash it.

  python3 firmware.py           updaters from updaters/, choose, flash
  python3 firmware.py UPDATER   use this .exe or .zip only
  python3 firmware.py --info    show the installed version only
  python3 firmware.py --output IMAGE.fot   choose and save, no controller needed
  python3 firmware.py --colours 1e1e1e,ff3c28   offer these Switch Pro colours on the Colours row

Keys: Up/Down row, Left/Right change, g gyro, r factory (again: back), Enter flash, q quit.
On a name row type that type's USB and Bluetooth name (the first letter replaces a suggestion);
Left/Right offers suggestions, Escape quits. Extras rows switch between stock and the extra.
Factory choices reproduce the original image exactly. Sudo is requested when needed.
"""
import argparse
import contextlib
import curses
import os
import re
import stat
import subprocess
import sys
import zipfile
import zlib
from hashlib import sha256
from pathlib import Path

from cpu1 import (BLOCK, COLOUR_DATA, FACTORY, PROFILE_BASES, STOCK_COLOURS, STOCK_NAMES, check, container,
                  extras_template, name_limit, name_spots, numbered, parse_colours, profiles, renamed, series,
                  valid_name)
from loader import F1, find, scsi, version, write

# The four slots of GuliKit's firmware, for reference.
SLOTS = (("Switch", "057e:2009", "Switch Pro Controller"), ("X", "045e:028e", "Xbox 360 (XInput)"),
         ("A", "0079:181c", "Android"), ("D", "0079:0122", "Windows"))
STOCK_IMAGES = {
    "a8c554511f5e8bf923f5f8fadb51ca30f6f10bc12e901f6ae04c1d15530ebb2f",
    "77892b54d15fcfdd128e6026a1299a14ed4aab0933636b1378bb9e8a173f89d3",
}
UPDATER_FILES = {
    "4c4e21fe3e41b49d8acfb83e0344741928328c0a1bc876e5db6665b52b8723c8",
    "18e3875f5ce99c05ac665bfd6696e888bb43bd9119b5499a0699b7c257fd618e",
}
PROTOCOLS = list(FACTORY)
NAMES = {"Switch": "Switch Pro", "X": "Xbox 360", "A": "Android", "D": "DirectInput"}
# Left/Right on a name row: the stock name and a suggestion
SUGGESTIONS = {"Switch": "KingKong 2 Pro", "X": "KK2 Xbox", "A": "KK2 Android", "D": "KK2 DInput"}
NAME_ROWS = 5  # rows 5 to 8: Switch Pro, Xbox 360, Android, DirectInput names
EXTRA_ROWS = NAME_ROWS + 4  # rows 9 to 13: one per extra, then the Colours row
# Extra, label, (stock, extra) values, note. Every extra is off in factory firmware.
EXTRAS = (("guide", "Guide", ("tap, 20 reports", "held"), "Xbox 360 type, stays while held"),
          ("sticks", "Sticks", ("8-bit", "12-bit"), "experimental, see frame_dump.py"),
          ("rumble", "Rumble", ("on or off", "proportional"), "Switch Pro type, HD strength"),
          ("battery", "Battery", ("3 levels", "5 levels"), "Switch Pro type, high+critical"),
          ("frame", "Debug read", ("off", "raw frame"), "USB strings 0x48 and 0x49"))
COLOUR_ROW = EXTRA_ROWS + len(EXTRAS)
ROWS = COLOUR_ROW + 1
MIN_HEIGHT = 30
UPDATERS = Path(__file__).with_name("updaters")  # GuliKit downloads, kept out of git
STEPS = ("Put the controller into upgrade mode:",
         "  1. Turn the controller off.",
         "  2. Connect it to this computer with the USB cable.",
         "  3. Hold Set + A until it shows up here.",
         "  Loader error 7 earlier? Double-click Mode, then start again at 1.")
SUSPEND = contextlib.nullcontext  # the TUI swaps in a context that hands the terminal to sudo


def load_updater(path):
    path = Path(path).expanduser()
    if path.suffix.lower() not in (".exe", ".zip"):
        raise ValueError("Select a verified vendor EXE or ZIP. Raw firmware and sparse overlays cannot be flashed here")
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            members = [m for m in archive.infolist() if Path(m.filename).suffix.lower() == ".exe"]
            if len(members) != 1 or members[0].file_size != 2245632:
                raise ValueError("Select an archive containing one verified vendor updater EXE")
            executable = archive.read(members[0])
    else:
        if path.stat().st_size != 2245632:
            raise ValueError("The file is not a verified vendor updater EXE")
        executable = path.read_bytes()
    if sha256(executable).hexdigest() not in UPDATER_FILES:
        raise ValueError("Unverified updater EXE")
    # Both pinned vendor EXEs carry the full container at this verified offset.
    image = executable[0x1712f0:0x1712f0 + 0x59400]
    check(image)
    if sha256(image).hexdigest() not in STOCK_IMAGES:
        raise ValueError("Unverified firmware source. Only verified stock V1.18 and V1.19 updaters are accepted")
    return image


def available():
    """Verified updaters in updaters/ as (path, image), oldest version first."""
    found = []
    for path in sorted(UPDATERS.glob("*")):
        try:
            found.append((path, load_updater(path)))
        except (OSError, ValueError, zipfile.BadZipFile, zlib.error):
            continue
    return sorted(found, key=lambda item: (int.from_bytes(item[1][0x80:0x84], "little"), item[0].name))


def validate_image(source, image):
    original, resources = check(source)
    code, new_resources = check(image)
    if sha256(source).hexdigest() not in STOCK_IMAGES:
        raise ValueError("Unverified firmware source")
    if image == source:
        return
    base, routines = PROFILE_BASES.get(sha256(original).hexdigest(), (None, None))
    if base is None or len(code) != len(original):
        raise ValueError("Custom firmware requires a verified V1.18 or V1.19 source")
    current = int.from_bytes(image[0x80:0x84], "little")
    if current not in series(base) or new_resources != resources:
        raise ValueError("Invalid custom version or changed resources")
    expected = bytearray(original)
    ranges = [(0x7474, 0x747c), (0xfa50, 0xfa54), (0x15b04, 0x15b06),
              (0x15b10, 0x15b14), (0x15b48, 0x15b4c), (0x15b76, 0x15b7a),
              (0x15b94, 0x15b98), (0x16bdc, 0x16be2), (routines, len(code) - BLOCK)]
    ranges += [(at, at + size) for spots in name_spots(original).values() for at, size in spots]
    ranges.append((COLOUR_DATA[base], COLOUR_DATA[base] + len(STOCK_COLOURS)))
    for start, end in ranges:
        expected[start:end] = code[start:end]
    # Each extra is either absent or present byte for byte as pinned in extras.json.
    for patches in extras_template(base).values():
        if all(code[at:at + len(new)] == new for at, _, new in patches):
            for at, _, new in patches:
                expected[at:at + len(new)] = new
    if bytes(expected) != code:
        raise ValueError("Generated firmware changes code outside the profile hooks, names, colours and extras")
    settings = bytearray(source[0x58400:])
    settings[0xe4:0xe8] = image[0x584e4:0x584e8]
    settings[0xff] = image[0x584ff]
    if image[0x70:0x80] != source[0x70:0x80] or image[0x58400:] != settings:
        raise ValueError("Generated firmware changes the product ID or unrelated settings")
    revision = current - base * 100
    if image != numbered(source, code, revision):
        raise ValueError("Generated firmware contains unexpected container changes")


def select_profiles(image, installed, choices, names=None, extras=(), colours=None):
    """The image for these choices. Custom builds take the revision after the installed one."""
    if is_factory(choices, names, extras, colours):
        return profiles(image, choices, None)
    base = int.from_bytes(image[0x80:0x84], "little")
    current = int.from_bytes(installed[16:18], "little") if installed else 0
    revision = current - base * 100 + 1 if current in series(base) else 1
    if revision > 99:
        raise ValueError("Custom revision 99 is installed. No further revision is available in this series")
    return profiles(image, choices, revision, names, extras, colours)


def is_factory(choices, names=None, extras=(), colours=None):
    return choices == FACTORY and not renamed(names) and not extras and colours in (None, STOCK_COLOURS)


def privileged(command):
    with SUSPEND():
        subprocess.run((["sudo"] if os.geteuid() else []) + command, check=True)


SG_MAJOR = 21  # SCSI generic character devices, <linux/major.h>


class LoaderChanged(Exception):
    """The loader vanished or its node changed while being prepared. Ask, then look again."""


def loader_path():
    try:
        path = find()
    except SystemExit as error:  # only find()'s own "no loader" exit, nothing else
        raise LoaderChanged(error) from None
    if not re.fullmatch(r"/dev/sg[0-9]+", path):
        raise ValueError("Unexpected loader device path")
    return path


def grant_access(path):
    """chown exactly the sg node verified at path. The O_PATH descriptor, opened without
    privileges, pins that inode; sudo follows it through /proc, so a node replaced after
    the checks is never touched."""
    try:
        held = os.open(path, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        raise LoaderChanged(f"{path} disappeared.") from None
    try:
        node = os.fstat(held)  # a symlink at path is held as the link itself and fails here
        if not stat.S_ISCHR(node.st_mode) or os.major(node.st_rdev) != SG_MAJOR:
            raise ValueError(f"{path} is not a SCSI generic character device")
        if loader_path() != path:
            raise LoaderChanged("The controller reconnected.")
        try:
            current = os.stat(path, follow_symlinks=False)
        except FileNotFoundError:
            raise LoaderChanged(f"{path} disappeared.") from None
        if (current.st_dev, current.st_ino, current.st_rdev) != (node.st_dev, node.st_ino, node.st_rdev):
            raise LoaderChanged(f"{path} was replaced.")
        print(f"Requesting access to {path}. Sudo may ask for your password.")
        privileged(["chown", str(os.getuid()), f"/proc/{os.getpid()}/fd/{held}"])
    finally:
        os.close(held)


def ask_to_connect(reason):
    print(reason)
    print(*STEPS, sep="\n")
    if input("Press Enter when it is connected (q to cancel): ").strip().lower() == "q":
        raise SystemExit("Cancelled.")


def prepare_device(wait=None):
    wait = wait or ask_to_connect
    if not Path("/sys/module/sg").exists():
        print("Loading the controller's SCSI access module. Sudo may ask for your password.")
        privileged(["modprobe", "sg"])
    while True:
        try:
            path = loader_path()
            if not os.access(path, os.R_OK | os.W_OK):
                grant_access(path)
            if loader_path() != path:
                print("The controller reconnected. Checking its new device.")
                continue
            return path
        except LoaderChanged as error:
            wait(str(error))


def flash(source, choices, output=None, wait=None, names=None, extras=(), colours=None):
    """Build and check the choices, then save them or flash them. Progress goes to stdout."""
    image = select_profiles(source, None, choices, names, extras, colours)
    validate_image(source, image)  # build and guard errors show before the controller is needed
    print("Build checked: " + ("factory, original bytes" if image == source else "custom profiles"))
    if extras or colours not in (None, STOCK_COLOURS):
        print("Extras: " + ", ".join([*extras] + (["colours " + colour_text(colours)] if colours not in (None, STOCK_COLOURS) else [])))
    if output:
        with open(output, "xb") as file:
            file.write(image)
        print(f"Saved {output}: {version(image[0x70:0x84])}, sha256 {sha256(image).hexdigest()}")
        return f"Saved {output} ({version(image[0x70:0x84])})"
    path = prepare_device(wait)
    fd = os.open(path, os.O_RDWR)
    try:
        installed = scsi(fd, F1)
        if len(installed) != 20:
            raise ValueError("Incomplete installed firmware reply")
        print(f"Controller {path}: installed {version(installed)}")
        if installed[:16] != source[0x70:0x80]:
            raise ValueError("The updater's image ID differs from the controller's")
        image = select_profiles(source, installed, choices, names, extras, colours)
        validate_image(source, image)
        print(f"Flashing {version(image[0x70:0x84])}, sha256 {sha256(image).hexdigest()}")
        try:
            write(image, fd=fd)
        except (KeyboardInterrupt, OSError) as error:
            raise SystemExit("Transfer interrupted and may be incomplete. Check upgrade-mode recovery before using the controller.") from error
    finally:
        os.close(fd)
    print("Transfer finished. The controller restarts with the new firmware.")
    return f"Flashed {version(image[0x70:0x84])}"


def info():
    path = prepare_device()
    fd = os.open(path, os.O_RDWR)
    try:
        installed = scsi(fd, F1)
        if len(installed) != 20:
            raise ValueError("Incomplete installed firmware reply")
        print(f"Controller {path}: installed {version(installed)}")
        print("Factory slots (installed custom mappings cannot be read back):")
        for slot, ids, name in SLOTS:
            print(f"  {slot:6} {ids}  {name}")
    finally:
        os.close(fd)


class Log:
    """stdout inside the TUI: lines go to the log area, a carriage return rewrites the last line."""

    def __init__(self):
        self.lines, self.redraw = [""], lambda: None

    def write(self, text):
        for part in re.split(r"([\r\n])", text):
            if part == "\n":
                self.lines.append("")
            elif part == "\r":
                self.lines[-1] = ""
            else:
                self.lines[-1] += part
        self.redraw()
        return len(text)

    def flush(self):
        pass


def describe(protocol, gyro):
    if protocol == "Switch":
        return "native gyro" if gyro else "gyro zeroed, accel kept"
    return "USB gyro, needs helper" if gyro else ""


def read_key(screen):
    key = screen.getch()
    if key == 27:  # Escape alone, or an arrow sent as ESC [ A / ESC O A
        screen.timeout(100)
        try:
            prefix = screen.getch()
            final = screen.getch() if prefix in (ord("["), ord("O")) else -1
        finally:
            screen.timeout(-1)
        key = {ord("A"): curses.KEY_UP, ord("B"): curses.KEY_DOWN,
               ord("C"): curses.KEY_RIGHT, ord("D"): curses.KEY_LEFT}.get(final, 27)
    return key


def colour_text(colours):
    return "stock" if colours == STOCK_COLOURS else " ".join(colours[i:i + 3].hex() for i in range(0, 12, 3))


def draw(screen, found, fw, row, state, output, log, running):
    """Firmware, mode, name and extras rows, the expected result, keys, then the log. False if too small."""
    choices, names, extras, colours, offered = state["choices"], state["names"], state["extras"], state["colours"], state["offered"]
    screen.erase()
    height, width = screen.getmaxyx()
    if height < MIN_HEIGHT or width < 80:
        screen.addnstr(0, 0, f"Enlarge the terminal to at least 80 x {MIN_HEIGHT}", max(width - 1, 0))
        screen.refresh()
        return False

    def put(y, x, text, attr=curses.A_NORMAL):
        screen.addnstr(y, x, text, width - 1 - x, attr)

    path, image = found[fw]
    base = int.from_bytes(image[0x80:0x84], "little")
    put(0, 0, "GuliKit NS09 firmware", curses.A_BOLD)
    rows = [(2, "Firmware", version(image[0x70:0x84]), "", path.name)]
    for index, (slot, (protocol, gyro)) in enumerate(choices.items()):
        state_text = "factory" if (protocol, gyro) == FACTORY[slot] else "changed"
        rows.append((3 + index, f"{slot} mode", NAMES[protocol], state_text, f"gyro {'on ' if gyro else 'off'} {describe(protocol, gyro)}"))
    put(7, 0, "Names, shown over USB and Bluetooth", curses.A_DIM)
    for index, (kind, name) in enumerate(names.items()):
        if not valid_name(name, kind):
            note = f"1-{name_limit(kind)} characters, no edge spaces"
        elif kind == "Switch" and name != STOCK_NAMES[kind]:
            note = "a Switch may want Pro Controller"
        else:
            note = "" if any(protocol == kind for protocol, _ in choices.values()) else "not used by any mode"
        editing = row == NAME_ROWS + index and not running
        state_text = "factory" if name == STOCK_NAMES[kind] else "changed"
        rows.append((8 + index, NAMES[kind], name + ("_" if editing else ""), state_text, note))
    put(12, 0, "Extras, untested on hardware", curses.A_DIM)
    for index, (key, label, values, note) in enumerate(EXTRAS):
        on = key in extras
        rows.append((13 + index, label, values[on], "changed" if on else "factory", note))
    if colours != STOCK_COLOURS:
        colour_note = colour_text(colours)
    else:
        colour_note = "Switch Pro type, from --colours" if offered != STOCK_COLOURS else "set others with --colours"
    rows.append((13 + len(EXTRAS), "Colours", "stock" if colours == STOCK_COLOURS else "custom",
                 "factory" if colours == STOCK_COLOURS else "changed", colour_note))
    for index, (y, label, value, state_text, extra) in enumerate(rows):
        selected = index == row and not running
        put(y, 0, label)
        put(y, 12, f"{'<' if selected else ' '} {value:<21} {'>' if selected else ' '}",
            curses.A_REVERSE if selected else curses.A_NORMAL)
        put(y, 38, f"{state_text:<8} {extra}" if index else extra)
    y = 14 + len(EXTRAS)
    if is_factory(choices, dict((k, v) for k, v in names.items() if valid_name(v, k)), extras, colours):
        result = f"factory {version(image[0x70:0x84])}, original bytes"
    elif output:
        result = f"custom {base // 100}.{base % 100}.1"
    else:
        result = f"custom {base // 100}.{base % 100}.N, N = installed custom build + 1, else 1"
    put(y + 1, 0, "Result")
    put(y + 1, 12, result)
    enter = "Enter save" if output else "Enter flash"
    if NAME_ROWS <= row < EXTRA_ROWS and not running:
        keys = f"type the name  Backspace delete  Left/Right suggestion  {enter}  Esc quit"
    else:
        keys = f"Up/Down row  Left/Right change  g gyro  r factory/back  {enter}  q quit"
    put(y + 2, 0, "q cancels while waiting for the controller" if running else keys, curses.A_DIM)
    screen.hline(y + 3, 0, curses.ACS_HLINE, width - 1)
    for line_y, line in enumerate(log.lines[-(height - y - 4):], y + 4):
        put(line_y, 0, line)
    screen.refresh()
    return True


def app(screen, found, output, offered=None):
    """One screen: choose firmware, the four modes, the type names and extras, then save or flash with the log below."""
    global SUSPEND
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    screen.keypad(True)
    offered = offered or STOCK_COLOURS
    factory = {"choices": dict(FACTORY), "names": dict(STOCK_NAMES), "extras": frozenset(), "colours": STOCK_COLOURS}
    fresh = lambda: {k: (dict(v) if isinstance(v, dict) else v) for k, v in factory.items()}  # noqa: E731
    fw, row, state, log, before = len(found) - 1, 0, {**fresh(), "offered": offered}, Log(), None
    while True:
        fits = draw(screen, found, fw, row, state, output, log, False)
        key = read_key(screen)
        choices, names = state["choices"], state["names"]
        editing = NAME_ROWS <= row < EXTRA_ROWS
        if key == 27 or (key == ord("q") and not editing):
            raise KeyboardInterrupt
        if not fits or key == curses.KEY_RESIZE:
            continue
        kind = PROTOCOLS[row - NAME_ROWS] if editing else None
        suggestions = [STOCK_NAMES[kind], SUGGESTIONS[kind]] if editing else []
        if editing and 32 <= key <= 126:  # typing replaces a suggestion, then appends
            names[kind] = chr(key) if names[kind] in suggestions else (names[kind] + chr(key))[:name_limit(kind)]
        elif editing and key in (curses.KEY_BACKSPACE, 127, 8):
            names[kind] = names[kind][:-1]
        elif editing and key in (curses.KEY_LEFT, curses.KEY_RIGHT):
            step = 1 if key == curses.KEY_RIGHT else -1
            names[kind] = suggestions[(suggestions.index(names[kind]) + step) % 2] if names[kind] in suggestions else suggestions[0]
        elif key == curses.KEY_UP:
            row = (row - 1) % ROWS
        elif key == curses.KEY_DOWN:
            row = (row + 1) % ROWS
        elif key in (curses.KEY_LEFT, curses.KEY_RIGHT):
            step = 1 if key == curses.KEY_RIGHT else -1
            if row == 0:
                fw = (fw + step) % len(found)
            elif row < NAME_ROWS:
                slot = PROTOCOLS[row - 1]
                protocol = PROTOCOLS[(PROTOCOLS.index(choices[slot][0]) + step) % len(PROTOCOLS)]
                choices[slot] = (protocol, protocol == "Switch")  # Switch Pro: gyro on, others off
            elif row < COLOUR_ROW:
                state["extras"] = state["extras"] ^ {EXTRAS[row - EXTRA_ROWS][0]}
            else:
                state["colours"] = offered if state["colours"] == STOCK_COLOURS else STOCK_COLOURS
        elif key in (ord("g"), ord("G")) and 1 <= row < NAME_ROWS:
            slot = PROTOCOLS[row - 1]
            choices[slot] = (choices[slot][0], not choices[slot][1])
        elif key in (ord("r"), ord("R")):  # factory, again: the choices before
            current = {k: state[k] for k in factory}
            if current != factory:
                before = current
                state.update(fresh())
            elif before:
                state.update(before)
                before = None
        elif key in (10, 13, curses.KEY_ENTER) and all(valid_name(n, k) for k, n in names.items()):
            break
    log.redraw = lambda: draw(screen, found, fw, row, state, output, log, True)
    waited = []

    def wait(reason):
        if not waited:
            print(*STEPS, sep="\n")
            print("Waiting for the controller...")
        elif not reason.startswith("No loader found") and reason != waited[-1]:
            print(reason)
        waited.append(reason)
        screen.timeout(500)
        try:
            key = screen.getch()
        finally:
            screen.timeout(-1)
        if key in (ord("q"), 27):
            raise SystemExit("Cancelled.")

    @contextlib.contextmanager
    def terminal_for_sudo():
        curses.def_prog_mode()
        curses.endwin()
        sys.__stdout__.write("\nSudo asks for your password to reach the controller.\n")
        sys.__stdout__.flush()
        try:
            yield
        finally:
            curses.reset_prog_mode()
            log.redraw()

    SUSPEND, failure = terminal_for_sudo, None
    extras = tuple(key for key, *_ in EXTRAS if key in state["extras"])
    colours = None if state["colours"] == STOCK_COLOURS else state["colours"]
    with contextlib.redirect_stdout(log):
        try:
            outcome = flash(found[fw][1], state["choices"], output, wait, state["names"], extras, colours)
        except subprocess.CalledProcessError:
            failure = SystemExit("System access command failed. Flashing did not start.")
        except KeyboardInterrupt:
            failure = SystemExit("Cancelled.")
        except SystemExit as error:
            failure = error
        except (OSError, ValueError, EOFError, curses.error, zipfile.BadZipFile, zlib.error) as error:
            failure = SystemExit(str(error))
        finally:
            SUSPEND = contextlib.nullcontext
        print(f"\n{failure.code if failure else outcome}")
        print("Press any key to exit.")
    screen.timeout(-1)
    screen.getch()
    if failure:
        raise failure
    return outcome


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("updater", nargs="?")
    parser.add_argument("--output", help="Save a new FOT file without connecting to a controller")
    parser.add_argument("--info", action="store_true", help="Show the installed version only")
    parser.add_argument("--colours", help="Switch Pro colours for the Colours row: BODY,BUTTONS[,LEFTGRIP,RIGHTGRIP] hex")
    args = parser.parse_args(argv)
    offered = parse_colours(args.colours) if args.colours else None
    if args.info and (args.updater or args.output):
        parser.error("--info cannot be combined with an updater or --output")
    if args.info:
        return info()
    if args.output and Path(args.output).exists():
        raise FileExistsError(f"Output already exists: {args.output}")
    found = [(Path(args.updater), load_updater(args.updater))] if args.updater else available()
    if not found:
        raise ValueError(f"No verified GuliKit updater in {UPDATERS}. Put the downloaded zip there, see README.")
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("firmware.py needs an interactive terminal")
    print(curses.wrapper(app, found, args.output, offered))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, EOFError, curses.error, zipfile.BadZipFile, zlib.error) as error:
        sys.exit(str(error))
    except subprocess.CalledProcessError:
        sys.exit("System access command failed. Flashing did not start.")
    except KeyboardInterrupt:
        sys.exit("\nCancelled.")
