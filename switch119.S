/* NS09 CPU1 V1.19. Only the instruction ranges in cpu1.py are copied. */
.option norelax
.text
.org 0x7474
    /* The original selector has already been latched. Preserve unknown modes. */
    addi a4, a5, -1
    li a3, 3
    bgeu a4, a3, stock_check
    li a5, 6
    j stock_switch
.org 0x75e2
stock_check:
.org 0x75e8
stock_switch:

    /* a2 = 6 is both the address length and the Switch profile.
       Clear X's name flag while retaining the physical slot's pairing offsets. */
.org 0x15b04
    li s2, 0
.org 0x15b10
    sb a2, 0x235(a4)
.org 0x15b76
    sb a2, 0x235(a4)
.org 0x15b94
    sb a2, 0x235(a4)
