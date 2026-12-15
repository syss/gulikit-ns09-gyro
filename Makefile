.PHONY: check overlays
check: overlays motion.so
	python3 -B verify.py "$(UPDATER)" "$(CAPTURES)"

overlays: gyro.bin gyro119.bin switch119.bin

motion.so: motion.c
	$(CC) -std=c11 -Wall -Wextra -Werror -fPIC -shared -o $@ $<

gyro119.bin: CPPFLAGS += -DV119
gyro.bin gyro119.bin: gyro.S Makefile
switch119.bin: switch119.S Makefile
gyro.bin gyro119.bin switch119.bin:
	clang $(CPPFLAGS) --target=riscv32 -march=rv32imc -mabi=ilp32 -nostdlib -fuse-ld=lld \
		-Wl,--image-base=0,-Ttext=0,--no-relax,--oformat=binary -o $@ $<
