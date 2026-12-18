.PHONY: check overlays
check: overlays motion.so
	python3 -B verify.py "$(UPDATER)" "$(CAPTURES)"

overlays: gyro.bin gyro119.bin switch119.bin

# Custom profiles for firmware.py. Put the printed SHA-256 into cpu1.PROFILE_TEMPLATE.
profiles.json: gyro.S build_profiles.py
	python3 -B build_profiles.py

# Optional extras for firmware.py. UPDATERS = both stock updaters (V1.18 and V1.19).
# Put the printed SHA-256 into cpu1.EXTRAS_TEMPLATE, then run test_extras.py.
extras.json: extras.S build_extras.py
	python3 -B build_extras.py $(UPDATERS)

motion.so: motion.c
	$(CC) -std=c11 -Wall -Wextra -Werror -fPIC -shared -o $@ $<

gyro119.bin: CPPFLAGS += -DV119
gyro.bin gyro119.bin: gyro.S Makefile
switch119.bin: switch119.S Makefile
gyro.bin gyro119.bin switch119.bin:
	clang $(CPPFLAGS) --target=riscv32 -march=rv32imc -mabi=ilp32 -nostdlib -fuse-ld=lld \
		-Wl,--image-base=0,-Ttext=0,--no-relax,--oformat=binary -o $@ $<
