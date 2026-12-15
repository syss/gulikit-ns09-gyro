# GuliKit KingKong 2 Pro (NS09): gyro in every mode

Experimental gyro support for CPU1 **V1.18 and V1.19**. The project builds a complete image from a matching GuliKit updater. No vendor firmware is included.

> **Hardware status** — The new all-Switch Pro build **1.19.1** has passed offline tests only. A wired NS09 booted the earlier V1.19 gyro build and returned fresh three-axis samples in A mode on Linux. See [hardware observations](#hardware-observations).
>
> **Recovery risk** — CPU1 contains the USB loader. A failed boot may disable Set + A recovery permanently. There is no known firmware read-back command. **Never flash `gyro.bin`, `gyro119.bin` or `switch119.bin`.** They are sparse overlays with zero-filled gaps.

## Switch Pro in every slot

Build **1.19.1** uses the original Switch Pro USB identity (`057e:2009`), HID descriptors, button and stick mapping, and motion data in report `0x30` for Switch, X, A and D. All four slots select the Pro Controller radio profile and retain their own pairing storage offsets. This replaces XInput and Android-specific mode behavior, including analog trigger values. Switch uses digital triggers.

A controller tester missed the earlier private gyro read in A mode. The new build uses the Switch motion protocol directly. A host or tester still needs to support Switch Pro motion and enable the IMU. The earlier `linux_gyro.py` helper expects an Xbox identity and does not apply to this build.

```sh
make -B check UPDATER=/path/to/V1.19.exe
python3 loader.py build /path/to/V1.19.exe switch-pro-1.19.1.fot --switch-pro 1
```

The last argument is the revision, 1–99. Use a new number for each changed build. The same source and number reproduce the same image. The original updater is required. The Switch Pro build starts from stock V1.19 and omits the private USB request. Only 16 decoded code bytes change. The selector at 0x7474 routes physical values 1, 2 and 3 to the stock Switch path after latching the real slot. The radio setup at 0x15b04–0x15b97 keeps the original storage reads.

### Build numbers and direct updates

The device uses a numeric version. `loader.py info` displays 11901 as `1.19.1`. GuliKit's two-part display may show `119.01`. The builder updates the FOT version at 0x80, its header copy and the installed version at 0x584e4. It balances the 64-byte settings record at 0x584c0 to a zero byte sum and refreshes the CRCs. The stock loader code, image ID, resources and other settings are unchanged.

| Build | Numeric version | First settings CRC |
|---|---:|---|
| Stock or private gyro V1.19 | 119 | 2088 |
| Switch Pro 1.19.1 | 11901 | 7f65 |
| Switch Pro 1.19.2 (test only) | 11902 | 624c |

The original loader routines in Unicorn read the new version and accepted the headers for V1.19 → 1.19.1, 1.19.1 ↔ 1.19.2 and 1.19.1 → stock V1.19. Repeating 1.19.1 returned status 1. All 99 supported revision numbers produced distinct first settings CRCs, also different from both stock versions. Direct updates should therefore work without an intermediate downgrade. A complete write and restart on hardware remain unverified.

The emulator compared 144 native input reports with stock Switch through D → X → A → Switch → X → D. Cold starts in each slot matched stock Switch descriptors, controls and radio identity. Physical reconnects, host negotiation, Bluetooth pairing and tester compatibility still need hardware checks.

## Original gyro builds

| Physical slot | Target | USB controls | Gyro |
|---|---|---|---|
| Switch | Nintendo Switch | Original Switch Pro | Original motion report |
| X (Windows label) | Linux | Xbox 360 via xpad | Separate USB read, local DSU feed |
| A | Android | Original A | Separate USB read |
| D | Windows | Xbox 360 XInput (same as X) | Separate USB read |

Switch uses the normal Switch Pro motion protocol. X, A and D require a helper to read the extra USB request. On Linux, `linux_gyro.py` passes motion to emulators such as Dolphin over DSU. The extra read requires a cable. Bluetooth gyro on X/A/D is outside this patch.

On the stock NS09, holding Mode cycled X → A → D → Switch. Switch exposed a separate IMU on Linux and SDL saw changes on all three gyro axes. With stock aim assist enabled, tilting while holding ZL moved the right stick in every mode. Rotation alone left the captured X, A and D input packets unchanged. Disable assist when testing whether gyro and stick motion are independent.

## Credits

[OpenAI's gpt-6.3-astra](https://openai.com/) (in Codex, xhigh reasoning) decoded the CPU1 updater, found the mode selector and wrote the first emulated gyro read, on 14 December 2026. Claude (Anthropic) finished the D-mode change, the tests and this release.

## GuliKit firmware: `firmware.py`

### Requirements

| Needed | For | Install on Debian or Ubuntu |
|---|---|---|
| Linux | USB access to the controller's loader through SCSI generic (`sg`) | |
| Python 3.10 or newer | the program; standard library only, including `curses` | `sudo apt install python3` |
| sudo rights | loading the `sg` module and opening the controller's device; asked only when needed | |
| Terminal of at least 80 × 20 characters | the screen | |
| USB cable | flashing | |
| GuliKit updater `.zip` or `.exe` | the firmware itself; see below | |

No compiler is needed, also not for custom choices. `gyro.S` is compiled once per version into `profiles.json`, and `firmware.py` fills in the chosen types and gyro bits. Clang and LLD are needed only to change `gyro.S` and for the tests; see [Reproduce](#reproduce).

### Updaters

Put GuliKit's updater downloads into `updaters/` next to `firmware.py`, unchanged:

| File | Version |
|---|---|
| `updaters/GuliKit_KingKong2_NS08_NS09_V1.19.zip` | 1.19 |
| `updaters/NS09_V1.18.zip` | 1.18 |

Git ignores `updaters/`. Any file name works. Only verified updaters show up.

### Screen

Choosing: every mode set to Switch Pro (gyro switches on with it), the Name row selected and renamed.

```text
GuliKit NS09 firmware

Firmware      1.19               GuliKit_KingKong2_NS08_NS09_V1.19.zip
Switch mode   Switch Pro         factory  gyro on   native gyro
X mode        Switch Pro         changed  gyro on   native gyro
A mode        Switch Pro         changed  gyro on   native gyro
D mode        Switch Pro         changed  gyro on   native gyro
Name        < KingKong 2 Pro_ >  changed  a Switch may expect Pro Controller

Result      custom 1.19.N, N = installed custom build + 1, else 1
type the name  Backspace delete  Left/Right suggestion  Enter flash  Esc quit
───────────────────────────────────────────────────────────────────────────────
```

After Enter: the build is checked and the log below the line shows the upgrade-mode steps.

```text
GuliKit NS09 firmware

Firmware      1.19               GuliKit_KingKong2_NS08_NS09_V1.19.zip
Switch mode   Switch Pro         factory  gyro on   native gyro
X mode        Switch Pro         changed  gyro on   native gyro
A mode        Switch Pro         changed  gyro on   native gyro
D mode        Switch Pro         changed  gyro on   native gyro
Name          KingKong 2 Pro     changed  a Switch may expect Pro Controller

Result      custom 1.19.N, N = installed custom build + 1, else 1
q cancels while waiting for the controller
───────────────────────────────────────────────────────────────────────────────
Build checked: custom profiles
Put the controller into upgrade mode:
  1. Turn the controller off.
  2. Connect it to this computer with the USB cable.
  3. Hold Set + A until it shows up here.
  Loader error 7 earlier? Double-click Mode, then start again at 1.
Waiting for the controller...
```

### Flash

1. Run `python3 firmware.py`. It opens one screen with a Firmware row and the four mode rows.
2. Choose the firmware, each mode's type and gyro, and the name (keys below). No controller is needed yet.
3. Press Enter. The build is checked, then the screen waits for the controller.
4. Put the controller into upgrade mode:
   1. Turn the controller off.
   2. Connect it to this computer with the USB cable.
   3. Hold Set + A until the screen shows the controller.
5. If sudo asks, enter your password. The screen steps aside for the prompt and comes back.
6. Flashing starts by itself. The log below the rows shows progress and the result. Press any key to exit.

Loader error 7 means this upgrade-mode session was already used. Double-click Mode to leave it, then start again at step 4.

| Key | Action |
|---|---|
| Up / Down | Move between the Firmware row, the mode rows and the Name row |
| Left / Right | Firmware row: other updater. Mode row: Switch Pro (gyro on), Xbox 360, Android, DirectInput (gyro off) |
| g | Gyro on or off for the selected mode |
| r | Back to factory choices and name; press again to get the ones from before |
| Name row | Type the Switch Pro name: the first letter replaces a suggestion, Backspace deletes, Left/Right offers `Pro Controller` and `KingKong 2 Pro`. Letters type here, so quit with Escape |
| Enter | Flash, or save with `--output` |
| q / Escape | Quit without writing (on the Name row only Escape). While waiting for the controller: cancel |

```sh
python3 firmware.py                    # one screen: firmware, modes, flash
python3 firmware.py GuliKit_V1.19.zip  # only this updater
python3 firmware.py --output selected.fot  # same screen, Enter saves, no controller needed
python3 firmware.py --info             # installed version only
python3 test_firmware.py UPDATER...    # offline: image found and checked, damaged copy refused
python3 test_profiles.py V1.18.exe V1.19.exe  # offline profile and factory-image checks, both versions (needs Clang)
python3 test_easy_flash.py V1.19.exe   # simulated device access, sudo and flashing
python3 test_terminal.py               # the real screen in a pseudoterminal, controller mocked
python3 test_flash_guard.py V1.19.exe  # unsafe inputs and unexpected changes never reach the writer (make overlays first)
```

The screen needs at least 80 × 20 characters. Each mode row shows its type, gyro on or off, `factory` or `changed`, and a short gyro note. The Result row shows what Enter builds.

The Name row renames the Switch Pro type, 1 to 14 printable ASCII characters. It changes two spots: the USB product string (manufacturer stays `Nintendo Co., Ltd.`) and the Bluetooth name. A host shows it in its USB and Bluetooth device lists. Drivers that know the controller by its USB ID, such as Linux's `hid-nintendo`, SDL and Steam, keep their own name for it. A Nintendo Switch console may expect `Pro Controller`, especially over Bluetooth; this is untested. The flash guard allows changes in exactly these two spots. A name change alone also builds a custom version. Other types keep their names.

Pairing storage stays with the physical mode. Bluetooth transports and hardware reconnections still require testing.

Switch Pro uses digital triggers. With gyro on it sends the stock native motion data. With gyro off the firmware writes zeros to all three gyro samples in each native report `0x30` and keeps acceleration, controls and the motion descriptor. The gyro capability declaration is not removed, so a host may still list gyro support. Xbox 360, Android and DirectInput have no native gyro. For these, gyro on enables the private USB read described under [Independent read](#independent-read). That read needs a compatible helper and is not visible in game controller testers.

Factory choices in every mode give the **exact original firmware** of the chosen version, V1.18 or V1.19, byte for byte and without compiling. Any other choice builds a custom image on that version, numbered 1.18.1–1.18.99 or 1.19.1–1.19.99. The number is the installed custom build of the same series plus one, otherwise 1, so the loader never declines it as identical. It stops at 99 without wrapping. `--output` uses 1 because no controller is read. All hook sites are byte-identical in stock V1.18 and V1.19. The routines go into blank padding at 0x43e40 (V1.18) or 0x44040 (V1.19). The fixed gyro and all-Switch builds stay available through `loader.py`.

Before saving or flashing a custom image, `firmware.py` decodes it again and checks every CRC, the product ID and the version series. Decoded code may differ from stock only in the profile hooks, in that padding (V1.18 0x43e40–0x44000, V1.19 0x44040–0x44200) and in the two Switch Pro name spots (USB string descriptor 30 bytes at 0x10660; Bluetooth name 15 bytes at 0x40330 on V1.18, 0x40530 on V1.19). Resources must be identical. In the settings area only the installed version and its balancing byte may change. The complete image must also equal a fresh numbered rebuild from the stock container and the checked code. An image with valid CRCs that fails any of these checks is refused. The checks do not show that a custom image boots or behaves correctly. One custom mapping, Switch Pro in all four modes, has run on hardware (see [hardware observations](#hardware-observations)). The others have passed offline tests only.

The updater must be GuliKit's `.exe` or downloaded `.zip`. Both the updater EXE and the FOT image inside it are pinned by SHA-256 to the stock V1.18 or V1.19 image listed under [Reproduce](#reproduce). Sparse overlays, raw FOT files, unknown sources and modified or corrupted images are refused before any device access. A newer GuliKit release must be analyzed and verified before its fingerprint is added. The lower-level reader in `cpu1.py` still recognizes any container with a FOT tag and valid checksums. That does not make it eligible for flashing. The program refuses a different product ID. **Enter starts flashing as soon as the controller is found, with no second confirmation.** Sudo failure, invalid images, disconnection and loader errors stop the operation and show in the log. For access, the program holds the loader node with an `O_PATH` descriptor, checks that it is still the same SCSI generic device and lets sudo `chown` that held node through `/proc`, so a node replaced in between is never changed. Device access lasts until that USB node is removed. The same open device handle is used for the version read and write.

`--output` only builds. It applies the same checks, saves a new file without accessing a device and refuses to overwrite an existing file. Factory and custom builds need Python 3 only. A custom build copies the compiled hooks and routines from `profiles.json`, which `cpu1.py` pins by SHA-256, and writes the chosen USB and radio identities, X flags and gyro masks into their `li` instructions. Both gyro masks always use the 32-bit `li`, so the layout is the same for every choice. `test_profiles.py` checks that the result equals Clang's build of `gyro.S` byte for byte for 113 choice sets per version. A one-off run compared all 4096 choice sets of both versions, all identical. Installed custom mappings cannot be read back through the loader. This program never inserts a downgrade automatically.

## Reproduce

Extract the EXE from the [V1.18 CPU archive](https://gulikit.ru/download.html) or [GuliKit's V1.19 updater](https://www.gulikit.com/newsinfo/593338.html) (image CAPTCHA). The tools read it as data and find the container by its FOT tag and checksums. The gyro and Switch Pro builds also require the exact stock code SHA-256 in `cpu1.py`. The separate V5.1 main-controller update uses another format. Its NS09 binary was opaque in our analysis and remains untouched.

On Linux use Clang with RV32IMC and LLD, a C compiler, Make, Python 3.10+ and Unicorn 2.1.4. USB captures of a stock controller (`modes.jsonl`, `X.txt`, `A.txt`, `D.txt`) are optional and not included. Without them the check compares the USB IDs only. Run

```sh
make -B check UPDATER=/path/to/V1.19.exe CAPTURES=/path/to/captures
python3 loader.py build /path/to/V1.19.exe gyro-119.fot
python3 loader.py build /path/to/V1.19.exe stock-119.fot --stock
```

For V1.18 substitute its EXE and use separate output names. Omit `CAPTURES` if unavailable. The offline check builds the overlays and a host decoder, then tests the selected version. V1.19 also runs the all-Switch tests. The builder checks the decoded stock code and overlay SHA-256 before copying any instructions. Use `make -B overlays` to rebuild the overlays alone. After changing `gyro.S`, run `make profiles.json` and put the printed SHA-256 into `cpu1.PROFILE_TEMPLATE`. `test_profiles.py` fails while `profiles.json` is stale.

Both versions re-encode stock byte for byte. The check decodes the gyro image, compares resources, settings, ID and version, and rejects deliberately damaged blocks. With the V1.18 `loader-usbmon.txt` capture it compares command order for both versions and the first 32 bytes of each V1.18 payload.

| Complete image | SHA-256 |
|---|---|
| Stock V1.18 | `a8c554511f5e8bf923f5f8fadb51ca30f6f10bc12e901f6ae04c1d15530ebb2f` |
| Gyro V1.18 | `03c9f71ca0a408726d11383db23694c2bb259f86b46ea72811ceea3b9691df9a` |
| Stock V1.19 | `77892b54d15fcfdd128e6026a1299a14ed4aab0933636b1378bb9e8a173f89d3` |
| Gyro V1.19 | `ee48eb292bc93e37a6f02e69a2aa567820a45c8f2054e7f36609e1229605f13b` |
| Switch Pro 1.19.1 | `034408b0f14867975f043db9c51ecaf4401544f13d49ee55e3b08c798db61f0c` |

## Firmware map

The EXE holds the 365,568-byte FOT at 0x1712f0. XCOD and XRES use separate CRC tables. The last blank XCOD page supplies the common mask. Both releases use the same 153 XRES blocks. Format and feedback polynomial reference [Bluetrum tools](https://github.com/kagaimiq/bluetrum-tools).

| CPU1 | XCOD bytes / blocks | XRES offset in FOT | Latched mode in RAM | Added code in XCOD (end exclusive) |
|---|---|---|---|---|
| V1.18 | 0x44200 / 545 | 0x44a00 | 0x1758a | 0x43e40–0x43f0a |
| V1.19 | 0x44400 / 546 | 0x44c00 | 0x1759e | 0x44040–0x4410a |

V1.19 uses the old routine space for stock data. The private gyro port moves the 202-byte routine forward one page, adjusts the jumps and uses the new latch at the addresses referenced by 0x7468, 0x7470 and 0x15cde. In each private gyro build 203 decoded bytes differ from stock, all within the three four-byte hooks and the routine. The last 512 bytes stay blank.

Offsets below are in decoded XCOD. The emulator mirrors the startup copies into RAM. The 33-byte internal frame at 0x11688 ends in CC. Byte 29 drives the selector at 0x7448–0x75f8. USB dispatch reads RAM 0x11011 at 0xf8da and 0x0a34.

| Stock mode | Frame byte | USB / BT selector | VID:PID | Device / config / HID offsets | IN bytes |
|---|---:|---|---|---|---:|
| Switch | 6 | 89 / 6 | 057e:2009 | 107a0 / 10774 / 106a8 | 64 |
| X | 3 | 91 / 1 | 045e:028e | 10810 / 107dc / — | 20 |
| A | 1 | 90 / 1 | 0079:181c | 1097c / 10950 / 108d4 | 9 |
| D | 2 | 92 / 2 | 0079:0122 | 108c0 / 10894 / 10824 | 8 |

At 0x7e40 the firmware copies the first 12 frame bytes. When 0x10fd3 is clear, 0x831e rotates history, swaps the first two axes and reverses the new first axis. The Switch motion copy at 0x16bdc reads 36 bytes from RAM 0x11300. The latest gyro starts at 0x11306. X builds its report at 0xf288, A at 0xf78a and D at 0xf6de.

## Routing D to XInput

At 0x747a physical selector 2 branches to the original X path at 0x7484. Both slots then use the Xbox VID/PID, descriptors and 20-byte report builder. The physical selector is retained. At 0x15b94 the separate Bluetooth setup selects X’s radio identity while keeping D’s own storage locations. The test intercepts the storage calls and compares their offsets and lengths without accessing pairing data.

The USB gyro read requires the most recent physical slot at 0x112d2 to agree with the version-specific latch and the USB identity (X and D 91, A 90). A mismatch during a mode change is rejected.

## Independent read

[XInput gamepad state](https://learn.microsoft.com/en-us/windows/win32/api/xinput/ns-xinput-xinput_gamepad) lacks gyro fields. The experiment keeps the normal X and A control reports intact and reads motion on endpoint zero.

The branches at 0xfa50 and 0x15b94 use the added code listed above. Only a standard device GET_DESCRIPTOR request for private string index 0x47 and language 0x0409 can return motion. The firmware rejects it outside X/A/D, in the alternate USB personality, or while motion processing is suspended. The upper half of the 64-byte EP0 buffer temporarily holds the answer. The original handler bounds the transfer by the requested length.

| Bytes | Meaning |
|---|---|
| 0–3 | 12 03 47 00 in hex, an 18-byte string starting with G |
| 4–5 | frame counter modulo 256 encoded as U+0100 plus the byte |
| 6–17 | six bytes of signed little-endian Switch gyro X/Y/Z, each encoded the same way |

`motion.c` returns the frame counter and three raw axes. On [Windows](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/usbioctl/ni-usbioctl-ioctl_usb_get_descriptor_from_node_connection) it reads through the parent hub handle and port. On [Android](https://developer.android.com/reference/android/hardware/usb/UsbDeviceConnection#getFileDescriptor()) it accepts a native descriptor from an authorized USB connection. Games need a compatible reader.

## Linux X

`linux_gyro.py` opens an authorized Linux usbfs node, checks the X-mode IDs and manufacturer, and requests only the private motion descriptor. It leaves the gamepad interface attached to [xpad](https://github.com/torvalds/linux/blob/master/drivers/input/joystick/xpad.c). It does not expose an SDL or Steam gyro automatically.

With compatible firmware, build `make motion.so`, then use `python3 linux_gyro.py /dev/bus/usb/BBB/DDD` with the actual USB node. Hold still for 100 fresh samples to measure bias. Repeated counters are skipped. A stale stream, failed read or excess movement during calibration stops the helper. Stock firmware lacks this read.

The helper serves motion only on loopback UDP port 26760. Select [DSU/Cemuhook](https://v1993.github.io/cemuhook-protocol/) slot zero for gyro in a compatible emulator and use the normal Linux gamepad for controls. Sensitivity uses [SDL’s Switch fallback](https://github.com/libsdl-org/SDL/blob/release-3.4.22/src/joystick/hidapi/SDL_hidapi_switch.c) until measured. Pitch, yaw and roll follow Dolphin’s [SDL axes](https://github.com/dolphin-emu/dolphin/blob/master/Source/Core/InputCommon/ControllerInterface/SDL/SDLGamepad.h) and [DSU signs](https://github.com/dolphin-emu/dolphin/blob/master/Source/Core/InputCommon/ControllerInterface/DualShockUDPClient/DualShockUDPClient.cpp). Only gyro is supplied. Acceleration fields are zero.

## Evidence limits

The tests use real USB descriptors and captures, synthetic internal frames, and known controls at the report builders. The Switch test covers buttons, sticks and the motion copy. It skips pairing and the full Switch gamepad handshake. Hardware reconfiguration, ROM memcpy, interrupts and bus timing are outside the emulation. The Linux simulation exercises the C decoder and a real loopback UDP exchange. A separate client built using [Dolphin’s protocol header](https://github.com/dolphin-emu/dolphin/blob/master/Source/Core/InputCommon/ControllerInterface/DualShockUDPClient/DualShockUDPProto.h) validated slot discovery and gyro data. It skips actual USB access and the Dolphin application.

The hardware run below covers A on Linux. Remaining checks include X and D motion, the patched Switch handshake, Android USB access, Windows XInput binding on D, Linux DSU with a real game, calibration, Bluetooth pairing and firmware aim assist. Set + A recovery after a failed boot is unproven. The loader's `8087:1024` descriptor and SCSI names reside in CPU1 itself.

## Updater notes

Upgrade mode (controller off, USB connected, Set + A) turns the controller into a USB mass-storage loader: `8087:1024`, SCSI vendor "Gamepad", product "Updater", revision 1.00, zero capacity. GuliKit's updater (`UsbUpdateAppX`) and its embedded `DeviceUsb.dll` keep only drives whose `GetDriveType` is removable, open `\\.\X:`, check the storage vendor and product with `IOCTL_STORAGE_QUERY_PROPERTY`, then talk to the loader with `IOCTL_SCSI_PASS_THROUGH_DIRECT`. It reads the installed image ID and version first. With the same version it only reports "up to date". Otherwise it asks "Do you want to upgrade from ver:X to ver:Y?" in a Yes/No box, also for a downgrade. Only **No** cancels. Yes and Enter (Yes is the default button) start the write at once. It takes about six seconds. The loader restarts the controller inside the last block, so that block never gets its SCSI status.

Wine 11 does not work: its mount manager answers the storage query with made-up vendor data and does not forward SCSI pass-through for drive handles, so the updater reports "enter upgrade mode first". On Linux the loader appears as `/dev/sdX` and, with the `sg` module, `/dev/sgN`; the kernel only allows vendor SCSI commands on the `sg` node.

## Loader protocol and `loader.py`

Recorded with usbmon while GuliKit's updater ran in a Windows VM, and read from its code. Three vendor SCSI commands with 10-byte CDBs. Bytes 6 to 9 are leftover stack bytes in GuliKit's updater; `loader.py` sends the recorded ones.

| Opcode | Direction | Meaning |
|---|---|---|
| `F1` | in, 20 bytes | Installed header bytes 0x70 to 0x83: image ID (16), version (u16, 118 = 1.18) |
| `F0` | out, 512 bytes | Next block of the FOT container, sent unchanged from offset 0 to 0x59400 |
| `F2` | in, 20 bytes | Status, byte 0 = error code; read after the first and after the last block |

The loader checks the header before accepting the rest of the download. The FOT repeats its first 512 bytes at 0x58200. These CRC-16/CCITT fields use initial value 0xffff. XCOD and XRES block CRCs instead start at the one-based block number and double as mask seeds.

| FOT field | Covered bytes (end exclusive) |
|---|---|
| 0xfe | 0x00000–0x000fe header |
| 0x88 | 0x00200–0x58200 program |
| 0x84 | 0x58400–0x58600 first settings block |
| 0x86 | 0x58600–0x58800 second settings block |
| 0x8a | 0x58400–0x59400 complete settings area |

```sh
sudo modprobe sg        # then give yourself read/write on the controller's /dev/sgN
python3 loader.py info  # upgrade mode: installed ID and version, writes nothing
```

The separate command `python3 loader.py write IMAGE.fot --yes` starts a real write after checking the container CRCs and the controller's image ID. Use a complete FOT and a stable USB connection. Only one download attempt is possible per upgrade-mode session. A status read before block zero can return a leftover value (observed 23).

| Status after block zero | Meaning |
|---|---|
| 0 | Loader accepted the header. Check for a successful restart after all 714 blocks. |
| 1 | No update. Both settings checksums match. Stock and gyro images of the same version have this result even though their program CRCs differ. |
| 7 | A download already started in this session, including a declined attempt. Double-click Mode to exit, then enter upgrade mode again with Set + A. |

### Why a same-version write stops

The Windows app compares version numbers before sending. The loader itself checks the two installed settings blocks against the incoming CRCs at 0x84 and 0x86 (XCOD 0x1b138–0x1b188). V1.18 has `7c2f 09c1` and V1.19 has `2088 09c1`. The gyro builds retain these values. The loader returns 1 when both match. Changing only the displayed version would leave the comparison unchanged.

In Unicorn, the stock header routine at 0x1ae66 processed all eight combinations of two installed versions and four candidate images. Simulated flash supplied stock settings. The routine accepted all four cross-version headers and declined all four same-version headers. This checks only the first block.

**Returning to stock** requires a working upgrade mode. A same-version stock file faces the same check. A different supported stock version can serve as an intermediate step, with a fresh upgrade-mode session for each transfer. Every transfer carries risk. `info` alone cannot distinguish stock and gyro at the same version. Check the private motion reply or D's USB identity after restarting.

### Hardware observations

| Test on one wired NS09 | Result |
|---|---|
| Windows updater, stock V1.19 → stock V1.18 | 714 blocks captured. Restarted in stock D. Linux `info` confirmed 1.18. |
| Linux, stock V1.18 → stock V1.18 | Status 1 after the header. An immediate V1.19 attempt in the same session returned 7. |
| Linux, fresh session, stock V1.18 → stock V1.19 | 714 blocks in about seven seconds. USB detached during the final block. Restarted in A and `info` confirmed 1.19. |
| Linux, stock V1.19 → gyro V1.19 | Status 1 after the header. No program blocks sent. `info` still reported 1.19. |
| Linux, fresh session, stock V1.19 → stock V1.18 | Restarted in A after 6.3 seconds. A new Set + A session confirmed 1.18. |
| `firmware.py` on Linux, 1.19 → custom 1.19.1, Switch Pro with gyro in all four modes (sha256 `b6040331…7559`) | Flashed on 15 December 2026. The owner reported it working on Android. Mode, connection and gyro were not recorded. |
| Linux, fresh session, stock V1.18 → gyro V1.19 | Restarted in A after 6.4 seconds. Stock `0079:181c` device and configuration descriptors matched. The new USB read returned 120 consecutive samples with advancing counters while `usbhid` stayed attached. |

### Live gyro and controls, 15 December 2026

The private descriptor confirmed the patch was running. Linux read it alongside the A-mode gamepad events at about 83 reads/s with a 10 ms pause between requests. This measures the test loop. The sensor rate is unknown.

| Action | Gyro and gamepad observations |
|---|---|
| Initial 120 reads at rest | Raw X −59 to −56, Y 121 to 128, Z −21 to −18. All counters advanced. |
| Rotate on all three axes, hands off controls | Raw X −9456 to 8382, Y −7200 to 8216, Z −7081 to 6916. No stick or button events during this interval. |
| Press a face button and sweep the right stick | Linux reported button 305 down/up and both right-stick axes across 0–255. Gyro counters continued advancing. |
| Select D from A | A disconnected. No replacement USB device appeared on the port before testing stopped. The cause is unknown. D as XInput is verified only in emulation. |

Two quiet intervals included an isolated X reading of −199 near a baseline of −58. Sample consistency during frame updates still needs investigation. The D reconnect is the first hardware check to repeat.

## License

MIT, see `LICENSE`. GuliKit firmware and updaters are not included and remain GuliKit's.
