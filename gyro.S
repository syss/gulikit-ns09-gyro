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
#ifdef CUSTOM
.org 0x7474
    /* This selector runs from the RAM copy. Enter the flash routine absolutely. */
    lui t0, 0x10044
#ifdef V119
    jr 0x40(t0)                /* 0x10044040 */
#else
    jr -0x1c0(t0)              /* 0x10043e40 */
#endif
.org 0x7496
selection_done:
#else
.org 0x747a
    beq a5, a4, stock_x        /* physical D (2) uses X's normal controller path */
.org 0x7484
stock_x:
#endif

.org 0xf904
unsupported:
.org 0xf96e
send_descriptor:

.org 0xfa50
    j read_motion
resume_string:

#ifdef CUSTOM
/* Bluetooth address getter, after it copied the factory address to a0. Stock picks byte 2 by radio
   identity, so modes of one type share an address and a host paired with one mode takes the others.
   Low two bits by physical slot instead, table 0x108d: none yet (0) and Switch (6) keep the factory
   value, D 0 and X 2 as in stock, A 3 (stock gives A X's address). Factory test mode keeps the factory address. */
.org 0x139a8
    lui a5, 0x11
    lbu a5, 0x17(a5)
    bnez a5, 1f
    lui a4, 0x17
    lbu a4, LATCH(a4)
    li a5, 0x108d
    slli a4, a4, 1
    srl a5, a5, a4
    andi a5, a5, 3
    lbu a2, 2(a0)
    andi a2, a2, -4
    or a5, a5, a2
    sb a5, 2(a0)
1:  lw ra, 4(sp)
    lw s0, 0(sp)
    addi sp, sp, 8
    ret
.org 0x139dc

.org 0x15b04
    li s2, FLAG_X
.org 0x15b10
    j radio_x
resume_x:
.org 0x15b48
    j radio_switch
resume_switch:
.org 0x15b76
    j radio_a
resume_a:
#endif
.org 0x15b94
#ifdef CUSTOM
    j radio_d
#else
    j d_radio
#endif
resume_d:

#ifdef CUSTOM
.org 0x16bdc
    j native_gyro
    nop
native_resume:
#endif
.org ROUTINES
#ifdef CUSTOM
select_profile:
    li t0, 6
    beq a5, t0, slot_switch
    li t0, 3
    beq a5, t0, slot_x
    li t0, 1
    beq a5, t0, slot_a
    li t0, 2
    beq a5, t0, slot_d
    lui t0, 0x54
    jr 0x3e2(t0)              /* original unknown-selector path in RAM */
.macro slot name, usb, radio
\name:
    li a3, \usb
    li a4, \radio
    j selected
.endm
    slot slot_switch, USB_SWITCH, BT_SWITCH
    slot slot_x, USB_X, BT_X
    slot slot_a, USB_A, BT_A
    slot slot_d, USB_D, BT_D
selected:
    lui t0, 0x11
    sb a3, 17(t0)
    sb a4, 565(t0)
    lui t0, 0x54
    jr 0x296(t0)              /* resume the original RAM selector */
.macro radio name, identity, flag, resume
\name:
    li t0, \identity
    sb t0, 565(a4)
    li t0, \flag
    sb t0, -7(s1)
    j \resume
.endm
    radio radio_switch, BT_SWITCH, FLAG_SWITCH, resume_switch
    radio radio_x, BT_X, FLAG_X, resume_x
    radio radio_a, BT_A, FLAG_A, resume_a
    radio radio_d, BT_D, FLAG_D, resume_d
#else
d_radio:
    /* Select the same radio profile and name as X, retaining D's pairing slot. */
    li t1, 1
    sb t1, 565(a4)
    sb t1, -7(s1)
    j resume_d
#endif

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
#ifdef CUSTOM
    .option push
    .option norvc               /* same size for every mask: profiles.json patches it */
    li t3, MOTION_MASK
    .option pop
    srl t3, t3, t1
    andi t3, t3, 1
    beqz t3, reject
    lbu t1, 17(t0)
    li t2, 89
    beq t1, t2, reject
#else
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
#endif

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

#ifdef CUSTOM
native_gyro:
    lui t0, 0x11
    lbu t1, 722(t0)
    .option push
    .option norvc
    li t2, NATIVE_MASK
    .option pop
    srl t2, t2, t1
    andi t2, t2, 1
    bnez t2, native_on
    /* Copy acceleration, clear all three gyro samples in report 0x30. */
    li t1, 12
    sb t1, 73(t0)
    addi t1, t0, 768
    addi t0, t0, 74
    li t2, 0
    li t3, 12
    li t4, 6
    li t5, 36
1:
    remu a4, t2, t3
    li a5, 0
    bgeu a4, t4, 2f
    lbu a5, 0(t1)
2:
    sb a5, 0(t0)
    addi t1, t1, 1
    addi t0, t0, 1
    addi t2, t2, 1
    bne t2, t5, 1b
    ret
native_on:
    lui a4, 0x11
    addi a5, a4, 60
    j native_resume
#endif
