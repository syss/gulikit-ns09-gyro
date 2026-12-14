# GuliKit KingKong 2 Pro (NS09): gyro in every mode

Research into the controller's CPU1 firmware (V1.18) to give every mode gyro data, not only Switch mode.

> **Status: emulator only.** No controller has run this code. The repository contains no GuliKit firmware. `loader.py` builds a complete image from GuliKit's V1.18 updater and can write it from Linux, but it has never been run against a pad. **Never flash `gyro.bin`**: it is a sparse test overlay with zero-filled gaps.

| Physical slot | Target | USB controls | Gyro |
|---|---|---|---|
| Switch | Nintendo Switch | Original Switch Pro | Original motion report |
| X (Windows label) | Linux | Xbox 360 via xpad | Separate USB read, local DSU feed |
| A | Android | Original A | Separate USB read |
| D | Windows | Xbox 360 XInput (same as X) | Separate USB read |

Games only see gyro in Switch mode, through the normal Switch Pro protocol. In X, A and D the gyro comes from an extra USB request that a helper has to read. On Linux, `linux_gyro.py` passes it to emulators such as Dolphin over DSU.

## Credits

[OpenAI's gpt-6.3-astra](https://openai.com/) (in Codex, xhigh reasoning) decoded the CPU1 updater, found the mode selector and wrote the first emulated gyro read, on 14 December 2026. Claude (Anthropic) finished the D-mode change, the tests and this release.

## Reproduce

Use the [V1.18 CPU archive](https://gulikit.ru/download.html) as data. Extract the EXE; the check never runs it. Its SHA-256 must match the V1.18 entry of `UPDATERS` in `cpu1.py`. `loader.py build … --stock` also reads [GuliKit's V1.19 updater](https://www.gulikit.com/newsinfo/593338.html) (download behind an image CAPTCHA): same container layout and image ID, version 119, the code section 512 bytes longer. The gyro patch applies to V1.18 only.

On Linux use Clang with RV32IMC and LLD, a C compiler, Make, Python 3.10+ and Unicorn 2.1.4. USB captures of a stock pad (`modes.jsonl`, `X.txt`, `A.txt`, `D.txt`) are optional and not included. Without them the check compares the USB IDs only. Run

```sh
make -B check UPDATER=/path/to/V1.18.exe CAPTURES=/path/to/captures
```

The check is offline. It builds a host decoder and a sparse instruction overlay. **Never flash gyro.bin.** It contains only the experiment with zero-filled gaps. The check also re-encodes the stock container byte for byte and decodes the gyro image with every CRC. If `CAPTURES` holds `loader-usbmon.txt`, a usbmon recording of GuliKit's updater, it compares `loader.py`'s command sequence with it.

## Firmware map

The EXE holds the FOT at 0x1712f0. XCOD and XRES use separate CRC tables. The last blank XCOD page supplies the common mask. The reader checks both headers, all 698 per-block CRCs, byte-exact re-encoding and the decoded code hash. Format and feedback polynomial reference [Bluetrum tools](https://github.com/kagaimiq/bluetrum-tools).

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

The USB gyro read requires the most recent physical slot at 0x112d2 to agree with the latched selection at 0x1758a and the matching USB identity (X and D 91, A 90). A mismatch during a mode change is rejected.

## Independent read

[XInput gamepad state](https://learn.microsoft.com/en-us/windows/win32/api/xinput/ns-xinput-xinput_gamepad) lacks gyro fields. The experiment keeps the normal X and A control reports intact and reads motion on endpoint zero.

The branches at 0xfa50 and 0x15b94 use code in the observed zero-filled span starting at 0x43e40. Only a standard device GET_DESCRIPTOR request for private string index 0x47 and language 0x0409 can return motion. The firmware rejects it outside X/A, in the alternate USB personality, or while motion processing is suspended. The upper half of the 64-byte EP0 buffer temporarily holds the answer. The original handler bounds the transfer by the requested length.

| Bytes | Meaning |
|---|---|
| 0–3 | 12 03 47 00 in hex, an 18-byte string starting with G |
| 4–5 | frame counter modulo 256 encoded as U+0100 plus the byte |
| 6–17 | six bytes of signed little-endian Switch gyro X/Y/Z, each encoded the same way |

`motion.c` returns the frame counter and three raw axes. On [Windows](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/usbioctl/ni-usbioctl-ioctl_usb_get_descriptor_from_node_connection) it reads through the parent hub handle and port. On [Android](https://developer.android.com/reference/android/hardware/usb/UsbDeviceConnection#getFileDescriptor()) it accepts a native descriptor from an authorized USB connection. Games need a compatible reader.

## Linux X

`linux_gyro.py` opens an authorized Linux usbfs node, checks the X-mode IDs and manufacturer, and requests only the private motion descriptor. It leaves the gamepad interface attached to [xpad](https://github.com/torvalds/linux/blob/master/drivers/input/joystick/xpad.c). It does not expose an SDL or Steam gyro automatically.

For a future hardware test with compatible firmware, build `make motion.so`, then use `python3 linux_gyro.py /dev/bus/usb/BBB/DDD` with the actual USB node. Hold still for 100 fresh samples to measure bias. Repeated counters are skipped. A stale stream, failed read or excess movement during calibration stops the helper. Stock firmware lacks this read.

The helper serves motion only on loopback UDP port 26760. Select [DSU/Cemuhook](https://v1993.github.io/cemuhook-protocol/) slot zero for gyro in a compatible emulator and use the normal Linux gamepad for controls. Sensitivity uses [SDL’s Switch fallback](https://github.com/libsdl-org/SDL/blob/release-3.4.22/src/joystick/hidapi/SDL_hidapi_switch.c) until measured. Pitch, yaw and roll follow Dolphin’s [SDL axes](https://github.com/dolphin-emu/dolphin/blob/master/Source/Core/InputCommon/ControllerInterface/SDL/SDLGamepad.h) and [DSU signs](https://github.com/dolphin-emu/dolphin/blob/master/Source/Core/InputCommon/ControllerInterface/DualShockUDPClient/DualShockUDPClient.cpp). Only gyro is supplied. Acceleration fields are zero.

## Evidence limits

The tests use real USB descriptors and captures, synthetic internal frames, and known controls at the report builders. The Switch test covers its motion copy. It skips pairing and the full Switch gamepad handshake. Hardware reconfiguration, ROM memcpy, interrupts and bus timing are outside the emulation. The Linux simulation exercises the C decoder and a real loopback UDP exchange. A separate client built using [Dolphin’s protocol header](https://github.com/dolphin-emu/dolphin/blob/master/Source/Core/InputCommon/ControllerInterface/DualShockUDPClient/DualShockUDPProto.h) validated slot discovery and gyro data. It skips actual USB access and the Dolphin application.

Remaining checks include fresh X/A/D samples from the other chip, consistency during concurrent reads, descriptor caching and poll rates, Linux and Android USB access, Windows XInput binding on D, calibration, Bluetooth pairing and transport, and the firmware aim assist (settings + L/ZL), which may run on the other chip. The zero-filled space must be confirmed executable on the real device. The upgrade-mode loader is part of the CPU1 image (its `8087:1024` descriptor, serial and SCSI names sit in XCOD), so an image that does not boot also loses USB recovery. Nothing shows whether the chip has another way back.

## Updater notes

Upgrade mode (controller off, USB connected, Set + A) turns the pad into a USB mass-storage loader: `8087:1024`, SCSI vendor "Gamepad", product "Updater", revision 1.00, zero capacity. GuliKit's updater (`UsbUpdateAppX`) and its embedded `DeviceUsb.dll` keep only drives whose `GetDriveType` is removable, open `\\.\X:`, check the storage vendor and product with `IOCTL_STORAGE_QUERY_PROPERTY`, then talk to the loader with `IOCTL_SCSI_PASS_THROUGH_DIRECT`. It reads the installed image ID and version first. With the same version it only reports "up to date". Otherwise it asks "Do you want to upgrade from ver:X to ver:Y?" in a Yes/No box, also for a downgrade. Only **No** cancels. Yes and Enter (Yes is the default button) start the write at once. It takes about six seconds. The loader restarts the pad inside the last block, so that block never gets its SCSI status.

Wine 11 does not work: its mount manager answers the storage query with made-up vendor data and does not forward SCSI pass-through for drive handles, so the updater reports "enter upgrade mode first". On Linux the loader appears as `/dev/sdX` and, with the `sg` module, `/dev/sgN`; the kernel only allows vendor SCSI commands on the `sg` node.

## Loader protocol and `loader.py`

Recorded with usbmon while GuliKit's updater ran in a Windows VM, and read from its code. Three vendor SCSI commands with 10-byte CDBs. Bytes 6 to 9 are leftover stack bytes in GuliKit's updater; `loader.py` sends the recorded ones.

| Opcode | Direction | Meaning |
|---|---|---|
| `F1` | in, 20 bytes | Installed header bytes 0x70 to 0x83: image ID (16), version (u16, 118 = 1.18) |
| `F0` | out, 512 bytes | Next block of the FOT container, sent unchanged from offset 0 to 0x59400 |
| `F2` | in, 20 bytes | Status, byte 0 = error code; read after the first and after the last block |

There is no read-back command, so the installed firmware cannot be saved first. Container checksums, all CRC-16/CCITT with initial value 0xffff: one per XCOD/XRES block (the mask seeds), header bytes 0 to 0xfd at 0xfe, the program area 0x200 to 0x581ff at 0x88, and the settings area at 0x84, 0x86 and 0x8a. The header is repeated at 0x58200.

```sh
make gyro.bin
python3 loader.py build /path/to/V1.18.exe gyro.fot           # gyro image, version stays 1.18
python3 loader.py build /path/to/V1.18.exe stock.fot --stock  # GuliKit's own image
sudo modprobe sg        # then give yourself read/write on the pad's /dev/sgN
python3 loader.py info  # upgrade mode: installed ID and version, writes nothing
python3 loader.py write stock.fot --yes
```

`write` checks every CRC and the image ID before sending. The loader takes one download per upgrade-mode session and reports in F2: 1 for an image identical to the installed one ("no update"), 7 when a download already started in this session ("First Start Error"). Both came back right after the first block, with nothing written; `write` stops there. Before the first block of a session the status byte holds a leftover value. After a 7, double-click Mode and enter upgrade mode again. The gyro image keeps version 1.18, so GuliKit's V1.18 updater calls it "up to date". Go back to stock with `loader.py write stock.fot --yes`.

## License

MIT, see `LICENSE`. GuliKit firmware and updaters are not included and remain GuliKit's.
