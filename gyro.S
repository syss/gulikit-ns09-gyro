/* RV32IMC XCOD offsets. Never send this sparse overlay to a loader. */
#ifdef V119
#define ROUTINES 0x44040
#define LATCH 0x59e
#else
#define ROUTINES 0x43e40
#define LATCH 0x58a
#endif

.option norelax
.text
.org 0x747a
    beq a5, a4, stock_x        /* physical D (2) uses X's normal controller path */
.org 0x7484
stock_x:

.org 0xf904
unsupported:
.org 0xf96e
send_descriptor:

.org 0xfa50
    j read_motion
resume_string:

.org 0x15b94
    j d_radio
resume_d:

.org ROUTINES
d_radio:
    /* Select the same radio profile and name as X, retaining D's pairing slot. */
    li t1, 1
    sb t1, 565(a4)
    sb t1, -7(s1)
    j resume_d

read_motion:
    andi a5, a5, 255           /* displaced instruction */
    li t0, 0x47
    bne a5, t0, stock
    lhu t0, 32(a1)             /* standard device GET_DESCRIPTOR */
    li t1, 0x0680
    bne t0, t1, reject
    lhu t0, 36(a1)
    li t1, 0x0409
    bne t0, t1, reject
    lui t0, 0x11
    lbu t1, 745(t0)            /* alternate USB personality */
    bnez t1, reject
    lbu t1, -45(t0)            /* stock motion processing suspended */
    bnez t1, reject
    /* X, A and D answer. Reject stale or mismatched selectors mid-switch. */
    lbu t1, 722(t0)            /* most recent frame */
    lui t2, 0x17
    lbu t2, LATCH(t2)          /* selector latched for configuration */
    bne t1, t2, reject
    li t3, 91                  /* X and D share the Xbox 360 identity */
    li t2, 3
    beq t1, t2, check_usb      /* X, Linux */
    li t2, 2
    beq t1, t2, check_usb      /* D, Windows */
    li t2, 1
    bne t1, t2, reject         /* A, Android */
    li t3, 90
check_usb:
    lbu t1, 17(t0)
    bne t1, t3, reject

    /* Stage in the upper half of the 64-byte EP0 buffer. The stock
       handler copies at most 18 bytes to the start, honoring wLength. */
    lw t1, 8(a1)
    li t2, 0x11c8c
    bne t1, t2, reject
    addi a1, t1, 32
    li t1, 0x0312
    sh t1, 0(a1)
    li t1, 'G'
    sh t1, 2(a1)
    lbu t1, 16(t0)             /* frame counter, then six gyro bytes */
    addi t0, t0, 774
    addi t2, a1, 4
    addi t3, a1, 16
1:  ori t1, t1, 0x100          /* each byte becomes U+0100..U+01FF */
    sh t1, 0(t2)
    beq t2, t3, ready
    lbu t1, 0(t0)
    addi t0, t0, 1
    addi t2, t2, 2
    j 1b
ready:
    li a2, 18
    j send_descriptor
stock:
    j resume_string
reject:
    j unsupported
