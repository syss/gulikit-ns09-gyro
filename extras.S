/* Optional CPU1 extras, RV32IMC XCOD offsets. Never send this sparse overlay to a loader.
   build_extras.py compiles it once per version into extras.json; cpu1.py copies only the
   regions listed in cpu1.EXTRAS. Routines live in the 510-byte gap 0xa202-0xa400, a blank
   section pad that is identical in V1.18 and V1.19 and has no references. */
#ifdef V119
#define PWM_LEFT 0x3060          /* decoder duty loads, RAM 0x17260 and 0x1727e */
#define PWM_RIGHT 0x307e
#else
#define PWM_LEFT 0x304e          /* RAM 0x1724e and 0x1726c */
#define PWM_RIGHT 0x306c
#endif
#define FLOOR 64                 /* weakest proportional rumble that still runs, 0-255 */

.option norelax
.text

/* ---------------------------------------------------------------- hooks below the routines */

.org PWM_LEFT                    /* c.lui a3 + lhu a3, 0x112d6: fixed Switch rumble duty */
    auipc a3, 0xfff3             /* RAM page 0x17000 + 0xfff3000 = flash page 0x1000a000 */
    c.jalr a3                    /* lands on the trampoline with the same low 12 bits */
.org PWM_RIGHT
    auipc a4, 0xfff3
    c.jalr a4

.org 0x73e8                      /* frame parser, runs from RAM 0x541e8 */
    lui t0, 0x1000a              /* sticks12, absolute: RAM cannot reach flash with jal */
    jr %lo(sticks12)(t0)

/* ---------------------------------------------------------------- routines */

.org 0xa210
battery:                         /* a4 = filtered voltage (<= 620), a5 = 0x11000 */
    li a3, 600
    bgeu a3, a4, 1f
    li a4, 0x60                  /* high: new level between full and the stock middle */
    j store_battery
1:  li a3, 581
    bgeu a3, a4, 2f
    li a4, 0x40                  /* normal, as stock */
    j store_battery
2:  li a3, 544                   /* stock threshold whose two branches both gave 0x20 */
    bgeu a3, a4, 3f
    li a4, 0x20                  /* low */
    j store_battery
3:  li a4, 0                     /* critical */
    j store_battery
battery_end:

/* The PWM entries sit where the RAM call sites land: same low 12 bits as each site. */
#ifdef V119
.org 0xa260
#else
.org 0xa24e
#endif
pwm_left:                        /* return the left PWM duty in a3, keep a4 and a5 */
    lui t1, 0x11
    addi t1, t1, 0x1ca
    jal t2, level
    ret
#ifdef V119
.org 0xa27e
#else
.org 0xa26c
#endif
pwm_right:                       /* return the right PWM duty in a4, keep a5 */
    lui t1, 0x11
    addi t1, t1, 0x1ce
    jal t2, level
    mv a4, a3
    ret
pwm_end:

.org 0xa290
frame_read:                      /* raw main-controller frame on string 0x48 (inputs) and 0x49 (IMU) */
    lui t0, 0x12
    addi t0, t0, -816            /* EP0 state 0x11cd0, setup packet at +32 */
    lhu t1, 32(t0)
    li t2, 0x0680                /* standard device GET_DESCRIPTOR */
    bne t1, t2, unsupported
    lhu t1, 36(t0)
    li t2, 0x0409
    bne t1, t2, unsupported
    lhu t1, 34(t0)
    li a2, 24                    /* 0x48: header, counter, frame bytes 12..32 */
    li t2, 12
    li a3, 0x0348
    beq t1, a3, 1f
    li a2, 15                    /* 0x49: header, counter, frame bytes 0..11 */
    li t2, 0
    li a3, 0x0349
    bne t1, a3, unsupported
1:  lw a1, 8(t0)
    li t1, 0x11c8c               /* the stock 64-byte EP0 buffer, as gyro.S checks */
    bne a1, t1, unsupported
    lui t0, 0x11
    lbu t1, 745(t0)              /* alternate USB personality */
    bnez t1, unsupported
    addi a1, a1, 32              /* stage in the upper half, as the gyro read does */
    sb a2, 0(a1)
    li t1, 3
    sb t1, 1(a1)
    lbu t1, 16(t0)               /* frame counter */
    sb t1, 2(a1)
    addi t0, t0, 0x688           /* frame 0x11688 */
    add t0, t0, t2
    addi t2, a1, 3
    add a3, a1, a2
2:  lbu t1, 0(t0)
    sb t1, 0(t2)
    addi t0, t0, 1
    addi t2, t2, 1
    bne t2, a3, 2b
    lui a0, 0x12                 /* send_descriptor takes 0x12000, data and length */
    j send_descriptor
unsupported:
    li a0, 0
    ret
frame_read_end:

sticks12:                        /* stock stored 8 of 12 bits: (b13 << 4 | b12 >> 4) << 8 */
    sb a4, 4(s0)                 /* displaced: triggers */
    sb a2, 5(s0)
    lui t1, 0x11
    addi t1, t1, 40              /* sticks u16 at 0x11028: LX, LY, RX, RY */
    addi a1, a5, 12              /* a5 = frame 0x11688, sticks at bytes 12..19 */
    li a7, 0
1:  lbu t0, 0(a1)
    lbu t2, 1(a1)
    slli t2, t2, 8
    or t0, t0, t2
    andi t2, a7, 1
    beqz t2, 2f
    not t0, t0                   /* Y axes inverted, as stock */
2:  slli t0, t0, 20              /* keep 12 bits, left-aligned in 16 */
    srli t0, t0, 16
    sh t0, 0(t1)
    addi a1, a1, 2
    addi t1, t1, 2
    addi a7, a7, 1
    li t2, 4
    bne a7, t2, 1b
    lui t0, 0x54                 /* back to the RAM parser at 0x541f0 */
    jr 0x1f0(t0)
sticks12_end:

rumble_mcu:                      /* a0 = a1 = 0x11000. Timers 0x111a8/0x111c4 mean "on". */
    lbu a5, 0x1a8(a0)
    beqz a5, 1f
    addi t1, a0, 0x1ca           /* left HD rumble data */
    jal t2, level
    mv a5, t0
1:  sb a5, 0x1b0(a0)
    lbu a5, 0x1c4(a0)
    beqz a5, 2f
    addi t1, a0, 0x1ce           /* right */
    jal t2, level
    mv a5, t0
2:  j store_right

/* t1 = 4 HD rumble bytes. Out: t0 = strength 0..255, a3 = PWM duty for it. Link t2. */
level:
    lbu t0, 1(t1)
    srli t0, t0, 1               /* high band amplitude index, 0..100 */
    lbu a3, 3(t1)
    andi a3, a3, 0x7f
    addi a3, a3, -0x40
    bltz a3, 1f
    slli a3, a3, 1               /* low band index: 2 * (byte3 - 0x40) + byte2 bit 7 */
    lbu t1, 2(t1)
    srli t1, t1, 7
    add a3, a3, t1
    bge t0, a3, 1f
    mv t0, a3
1:  li a3, 43                    /* Nintendo's amplitude table is near linear above index 8: */
    mul t0, t0, a3               /* 255 * amplitude ~ (43 * index - 211) / 16 */
    addi t0, t0, -211
    srai t0, t0, 4
    li a3, FLOOR
    bge t0, a3, 2f
    mv t0, a3
2:  li a3, 255
    bge a3, t0, 3f
    mv t0, a3
3:  li a3, 173                   /* stock X-mode duty 345 - (v + 35 v / 100), as 345 - 173 v / 128 */
    mul a3, t0, a3
    srli a3, a3, 7
    li t1, 345
    sub a3, t1, a3
    jr t2
rumble_end:

.org 0xa400                      /* end of the gap */

/* ---------------------------------------------------------------- hooks above the routines */

.org 0xf32a                      /* X report builder: Guide released after 20 reports */
    .option push
    .option norvc
    nop                          /* never take the release branch; 4 bytes like the bltu */
    .option pop

.org 0xf904                      /* USB standard request: unsupported, return 0 */
    j frame_read
.org 0xf96e
send_descriptor:

.org 0x15f60
store_battery:                   /* sb a4, 11(a5); ret */
.org 0x15f7e                     /* battery level below the full threshold */
    j battery

.org 0x1605e                     /* Switch rumble to the main controller: 0xff or 0 */
    j rumble_mcu
    c.nop
.org 0x1607e
store_right:                     /* sb a5, 704(a1); ret */
