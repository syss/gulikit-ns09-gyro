# KingKong 2 Pro NS09 • CPU1 V1.18

An offline experiment for TASK-190. The new USB read returns three signed gyro counts and a frame counter in X and A. Switch uses its original motion report. D rejects the extra read. No controller has run this code.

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

| Mode | Frame byte | USB / BT selector | VID:PID | Device / config / HID offsets | IN bytes |
|---|---:|---|---|---|---:|
| Switch | 6 | 89 / 6 | 057e:2009 | 107a0 / 10774 / 106a8 | 64 |
| X | 3 | 91 / 1 | 045e:028e | 10810 / 107dc / — | 20 |
| A | 1 | 90 / 1 | 0079:181c | 1097c / 10950 / 108d4 | 9 |
| D | 2 | 92 / 2 | 0079:0122 | 108c0 / 10894 / 10824 | 8 |

At 0x7e40 the firmware copies the first 12 frame bytes. When 0x10fd3 is clear, 0x831e rotates history, swaps the first two axes and reverses the new first axis. The Switch motion copy at 0x16bdc reads 36 bytes from RAM 0x11300. The latest gyro starts at 0x11306. X builds its report at 0xf288, A at 0xf78a and D at 0xf6de.

## Independent read

[XInput gamepad state](https://learn.microsoft.com/en-us/windows/win32/api/xinput/ns-xinput-xinput_gamepad) lacks gyro fields. An earlier emulation placed gyro in X bytes 14–19 and appended six bytes to A. That leaves Windows access unresolved and changes A's report. The current experiment keeps every original input report and all existing descriptors.

The four-byte branch at 0xfa50 goes to 0x43e40 in an observed zero-filled span. Only a standard device GET_DESCRIPTOR request for private string index 0x47 and language 0x0409 can return motion. The firmware rejects it outside X/A, in the alternate USB personality, or while motion processing is suspended. The upper half of the 64-byte EP0 buffer temporarily holds the answer. The original handler bounds the transfer by the requested length.

| Bytes | Meaning |
|---|---|
| 0–3 | 12 03 47 00 in hex, an 18-byte string starting with G |
| 4–5 | frame counter modulo 256 encoded as U+0100 plus the byte |
| 6–17 | six bytes of signed little-endian Switch gyro X/Y/Z, each encoded the same way |

`motion.c` exposes a read function for an already identified controller. On [Windows](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/usbioctl/ni-usbioctl-ioctl_usb_get_descriptor_from_node_connection) pass its parent hub handle and one-based port. On [Android](https://developer.android.com/reference/android/hardware/usb/UsbDeviceConnection#getFileDescriptor()) pass the native descriptor from an authorized USB connection. A successful read fills four signed 16-bit slots with the counter and three raw axes. The caller must detect stale counters and apply calibration. Games need a compatible reader.

## Evidence limits

The tests use real USB descriptors and captures, synthetic internal frames, and known controls at the report builders. The Switch test covers its motion copy. It skips pairing and the full Switch gamepad handshake. Hardware reconfiguration, ROM memcpy, interrupts and bus timing are outside the emulation. The Windows code was cross-compiled. The Linux USB implementation and decoder were built on Linux.

Remaining checks include fresh X/A samples from the other chip, consistency during concurrent reads, descriptor caching and poll rates, actual Windows and Android access, calibration, Bluetooth, and D isolation with L/ZL held after a reconnect. The zero-filled space must be confirmed executable on the real device. Container integrity, firmware version matching and recovery to stock must be resolved before considering a hardware trial.
