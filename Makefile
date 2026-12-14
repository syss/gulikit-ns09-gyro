.PHONY: check
check: gyro.bin motion.so
	python3 -B verify.py "$(UPDATER)" "$(CAPTURES)"

motion.so: motion.c
	$(CC) -std=c11 -Wall -Wextra -Werror -fPIC -shared -o $@ $<

gyro.bin: gyro.S
	clang --target=riscv32 -march=rv32imc -mabi=ilp32 -nostdlib -fuse-ld=lld \
		-Wl,--image-base=0,-Ttext=0,--no-relax,--oformat=binary -o $@ $<
