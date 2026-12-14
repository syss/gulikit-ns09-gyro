# KingKong 2 Pro NS09 • CPU1 V1.18

Offline experiment for TASK-190. No controller has run this code.

| Physical slot | Target | USB controls | Gyro |
|---|---|---|---|
| Switch | Nintendo Switch | Original Switch Pro | Original motion report |
| X (Windows label) | Linux | Xbox 360 via xpad | Independent USB read and local DSU feed |
| A | Android | Original A | Independent USB read |
| D | Windows | Xbox 360 XInput | Disabled |

## Reproduce

Use the [V1.18 CPU archive](https://gulikit.ru/download.html) as data. Extract the EXE without starting it. Its SHA-256 must match `UPDATER` in `cpu1.py`. [GuliKit lists V1.19 separately](https://www.gulikit.com/newsinfo/593338.html). Neither its layout nor the installed version is established by the USB IDs.

On a Linux test host use Clang with RV32IMC and LLD, a C compiler, Make, Python 3.10+ and Unicorn 2.1.4. Stage the owner's Dec 8 `modes.jsonl` and Dec 14 `X.txt`, `A.txt`, `D.txt` together in the capture directory. They remain outside Git. From an isolated copy of this project run

```sh
make -B check UPDATER=/path/to/V1.18.exe CAPTURES=/path/to/captures
```

The check is offline. It builds a host decoder and a sparse instruction overlay. **Never flash gyro.bin.** It contains only the experiment with zero-filled gaps. No updater or installable firmware is generated.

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

The USB gyro read requires the most recent physical slot at 0x112d2 to agree with the latched selection at 0x1758a and the correct USB identity. D and transitional mismatches reject gyro even though X and D share the same USB identity. This cannot rule out aim assist upstream in the other chip.

## Independent read

[XInput gamepad state](https://learn.microsoft.com/en-us/windows/win32/api/xinput/ns-xinput-xinput_gamepad) lacks gyro fields. The experiment keeps the normal X and A control reports intact and reads motion on endpoint zero.

The branches at 0xfa50 and 0x15b94 use code in the observed zero-filled span starting at 0x43e40. Only a standard device GET_DESCRIPTOR request for private string index 0x47 and language 0x0409 can return motion. The firmware rejects it outside X/A, in the alternate USB personality, or while motion processing is suspended. The upper half of the 64-byte EP0 buffer temporarily holds the answer. The original handler bounds the transfer by the requested length.

| Bytes | Meaning |
|---|---|
| 0–3 | 12 03 47 00 in hex, an 18-byte string starting with G |
| 4–5 | frame counter modulo 256 encoded as U+0100 plus the byte |
| 6–17 | six bytes of signed little-endian Switch gyro X/Y/Z, each encoded the same way |

`motion.c` returns the frame counter and three raw axes. On [Android](https://developer.android.com/reference/android/hardware/usb/UsbDeviceConnection#getFileDescriptor()) it accepts a native descriptor from an authorized USB connection. Games need a compatible reader. The earlier Windows host function is unused by D.

## Linux X

`linux_gyro.py` opens an authorized Linux usbfs node, checks the X-mode IDs and manufacturer, and requests only the private motion descriptor. It leaves the gamepad interface attached to [xpad](https://github.com/torvalds/linux/blob/master/drivers/input/joystick/xpad.c). It does not expose an SDL or Steam gyro automatically.

For a future hardware test with compatible firmware, build `make motion.so`, then use `python3 linux_gyro.py /dev/bus/usb/BBB/DDD` with the actual USB node. Hold still for 100 fresh samples to measure bias. Repeated counters are skipped. A stale stream, failed read or excess movement during calibration stops the helper. Stock firmware lacks this read.

The helper serves motion only on loopback UDP port 26760. Select [DSU/Cemuhook](https://v1993.github.io/cemuhook-protocol/) slot zero for gyro in a compatible emulator and use the normal Linux gamepad for controls. Sensitivity uses [SDL’s Switch fallback](https://github.com/libsdl-org/SDL/blob/release-3.4.22/src/joystick/hidapi/SDL_hidapi_switch.c) until measured. Pitch, yaw and roll follow Dolphin’s [SDL axes](https://github.com/dolphin-emu/dolphin/blob/master/Source/Core/InputCommon/ControllerInterface/SDL/SDLGamepad.h) and [DSU signs](https://github.com/dolphin-emu/dolphin/blob/master/Source/Core/InputCommon/ControllerInterface/DualShockUDPClient/DualShockUDPClient.cpp). Only gyro is supplied. Acceleration fields are zero.

## Evidence limits

The tests use real USB descriptors and captures, synthetic internal frames, and known controls at the report builders. The Switch test covers its motion copy. It skips pairing and the full Switch gamepad handshake. Hardware reconfiguration, ROM memcpy, interrupts and bus timing are outside the emulation. The Linux simulation exercises the C decoder and a real loopback UDP exchange. A separate client built using [Dolphin’s protocol header](https://github.com/dolphin-emu/dolphin/blob/master/Source/Core/InputCommon/ControllerInterface/DualShockUDPClient/DualShockUDPProto.h) validated slot discovery and gyro data. It skips actual USB access and the Dolphin application.

Remaining checks include fresh X/A samples from the other chip, consistency during concurrent reads, descriptor caching and poll rates, Linux and Android USB access, Windows XInput binding on D, calibration, Bluetooth pairing and transport, and D isolation with L/ZL held after a reconnect. The zero-filled space must be confirmed executable on the real device. Container integrity, firmware version matching and recovery to stock must be resolved before considering a hardware trial.
