# SPDX-License-Identifier: GPL-2.0-only
# Builds for the running kernel. The driver uses private NVIDIA camera
# structures. They come from the installed headers, so a kernel update only
# needs a new build. driver/include/nvidia/conftest.h describes the R39.2 series.
KERNEL ?= $(shell uname -r)
KDIR ?= /lib/modules/$(KERNEL)/build
NV ?= /usr/src/nvidia/nvidia-public
BUILD := $(CURDIR)/build
DTC ?= dtc

.PHONY: all module overlay clean
all: overlay module

OVERLAYS := cam1-4lane cam1-2lane dual
DTS := $(OVERLAYS:%=build/%.dts)
build/modes.h build/modes.json build/modes-2lane.json $(DTS) &: tools/modes.py dt/cam1.dts.in dt/dual.dts.in
	python3 tools/modes.py

overlay: $(OVERLAYS:%=build/imx585-%.dtbo)
build/imx585-%.dtbo: build/%.dts
	$(DTC) -@ -Wno-unit_address_vs_reg -Wno-graph_child_address -I dts -O dtb -o $@ $<

module: build/modes.h
	@test -r "$(NV)/Module.symvers" || { echo "Install nvidia-l4t-kernel-oot-headers"; exit 1; }
	@case "$$(cat $(KDIR)/include/config/kernel.release)" in 6.8.12-*-tegra) ;; \
		*) echo "Needs Jetson Linux R39.2 and its kernel headers, see Supported versions in README.md"; \
		exit 1 ;; esac
	ln -sfn ../driver/nv_imx585.c $(BUILD)/nv_imx585.c
	echo 'obj-m := nv_imx585.o' > $(BUILD)/Kbuild
	$(MAKE) -C $(KDIR) M=$(BUILD) KBUILD_EXTRA_SYMBOLS=$(NV)/Module.symvers \
		ccflags-y="-I$(CURDIR)/driver/include -I$(NV)/include -I$(CURDIR)/driver -I$(BUILD)" modules

clean:
	rm -rf -- build

# Copies the module and the overlays. The boot menu is left alone, select the
# overlay with Jetson-IO or in extlinux.conf.
.PHONY: install
install:
	@test -s build/nv_imx585.ko || { echo "Run make first, without sudo"; exit 1; }
	@test "$$(modinfo -F vermagic build/nv_imx585.ko | cut -d' ' -f1)" = "$$(uname -r)" || \
		{ echo "The module was built for another kernel. Run make clean and make"; exit 1; }
	install -D -m644 build/nv_imx585.ko \
		"$$(modinfo -n nv_imx585 2>/dev/null || echo /lib/modules/$(KERNEL)/updates/nv_imx585.ko)"
	install -m644 $(OVERLAYS:%=build/imx585-%.dtbo) /boot/
	depmod -a $(KERNEL)

.PHONY: test
all: build/capture
build/capture: tools/capture.c
	mkdir -p build
	$(CC) -std=c11 -D_GNU_SOURCE -O2 -Wall -Wextra -Werror -o $@ $<

test: build/capture build/modes.h
	$(CC) -std=c11 -Idriver -Wall -Wextra -Werror -o build/test-timing tests/timing.c
	./build/test-timing
	python3 -m unittest discover -s tests
