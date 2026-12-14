/* RV32IMC V1.18 XCOD offsets, loaded into Unicorn only. */
.option norelax
.text
.org 0xf904
unsupported:
.org 0xf96e
send_descriptor:

.org 0xfa50
    j read_motion
resume_string:

.org 0x43e40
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
    lbu t1, 17(t0)
    addi t1, t1, -90           /* Android 90 and Windows 91 only */
    li t2, 1
    bltu t2, t1, reject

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
