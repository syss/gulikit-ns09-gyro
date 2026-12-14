/* Read-only companion for the offline EP0 experiment. No driver changes. */
#include <stdbool.h>
#include <stdint.h>

enum { MOTION_SIZE = 18, MOTION_VALUE = 0x0347, MOTION_LANG = 0x0409 };

bool decode_motion(const uint8_t *p, unsigned length, int16_t out[4]) {
    if (length != MOTION_SIZE || p[0] != MOTION_SIZE || p[1] != 3 || p[2] != 'G' || p[3])
        return false;
    for (unsigned i = 5; i < MOTION_SIZE; i += 2)
        if (p[i] != 1)
            return false;
    out[0] = p[4];
    for (unsigned i = 0; i < 3; ++i)
        out[1 + i] = (int16_t)(p[6 + 4*i] | (p[8 + 4*i] << 8));
    return true;
}

#ifdef _WIN32
#include <windows.h>
#include <winioctl.h>
#include <usbioctl.h>

/* hub is an open GUID_DEVINTERFACE_USB_HUB handle. Port numbers start at 1. */
bool read_motion(HANDLE hub, ULONG port, int16_t out[4]) {
    struct {
        USB_DESCRIPTOR_REQUEST header;
        uint8_t bytes[MOTION_SIZE];
    } request = {0};
    request.header.ConnectionIndex = port;
    request.header.SetupPacket.bmRequest = 0x80;
    request.header.SetupPacket.bRequest = 6;
    request.header.SetupPacket.wValue = MOTION_VALUE;
    request.header.SetupPacket.wIndex = MOTION_LANG;
    request.header.SetupPacket.wLength = MOTION_SIZE;
    DWORD used = 0;
    const DWORD size = sizeof(request.header) + MOTION_SIZE;
    return DeviceIoControl(hub, IOCTL_USB_GET_DESCRIPTOR_FROM_NODE_CONNECTION,
                           &request, size, &request, size, &used, NULL)
        && used == size && decode_motion(request.bytes, MOTION_SIZE, out);
}
#else
#include <sys/ioctl.h>
#include <linux/usbdevice_fs.h>

/* Linux usbfs descriptor or an authorized Android UsbDeviceConnection fd. */
bool read_motion(int fd, int16_t out[4]) {
    uint8_t bytes[MOTION_SIZE] = {0};
    struct usbdevfs_ctrltransfer transfer = {
        .bRequestType = 0x80, .bRequest = 6, .wValue = MOTION_VALUE, .wIndex = MOTION_LANG,
        .wLength = MOTION_SIZE, .timeout = 100, .data = bytes,
    };
    return ioctl(fd, USBDEVFS_CONTROL, &transfer) == MOTION_SIZE && decode_motion(bytes, MOTION_SIZE, out);
}
#endif
