# imx585-jetson

Sony IMX585 (STARVIS 2, 4K) camera driver for NVIDIA Jetson Orin, with V4L2 RAW capture and the Argus/ISP pipeline.

[中文说明](README.zh-CN.md)

- **4 lanes:** 3856×2180 RAW10 at 90 fps, 1920×1080 crop at 176 fps, 320×240 crop at 654 fps
- **2 lanes:** 3840×2160 at 45 fps, full field of view 1928×1090 at 60 fps
- One module for both, the lane count comes from the device tree
- High conversion gain in low light, switched without a flash frame
- Tests that compare sensor colour bars pixel by pixel, not only frame counts

## Compatibility

| Board | State |
|---|---|
| Orin NX 16GB (P3767-0000) on a DAMIAO DM-ORIN NX V2.X, CAM1 connector | **Tested**, 4 and 2 lanes |
| Orin NX or Orin Nano on the NVIDIA P3768 developer kit carrier, CAM1 | Overlay merges with NVIDIA's device trees. Not run on this hardware |
| CAM0 connector, or two cameras | Overlay included. Not run with an IMX585 yet |
| AGX Orin | Same SoC and kernel, but the camera connector is wired differently. Needs its own overlay, see [Porting](#porting-to-agx-orin-or-another-carrier) |

| Requirement | Value |
|---|---|
| Software | JetPack 7.2.x / Jetson Linux R39.2.x, see below |
| Camera | IMX585 module with a 22-pin MIPI connector, I²C address 0x1a |
| Module clock | 24 MHz. The tested module (Wanshi IMX585 V2.0) takes it from the carrier. One with its own 24 MHz oscillator should work but is untested |

### Supported versions

| JetPack | Jetson Linux | Kernel | State |
|---|---|---|---|
| 7.2.1 | R39.2.1 | 6.8.12-1021-tegra | **Tested on hardware.** Recommended |
| 7.2.2 | R39.2.2 | 6.8.12-1029-tegra | Builds from the same source. Not run on hardware yet |
| 7.2 | R39.2.0 | 6.8.12-1021-tegra | Builds from the same source. Not run on hardware yet |
| 6.x | R36.4.7, R36.5.2 | 5.15 | Does not build. The kernel's I²C driver interface differs |
| Others | | | Not tried |

The module belongs to the kernel it was built for. After a kernel update, build and install it again.

## Installation

You need a terminal on the Jetson and a way to pick a boot entry (monitor and keyboard, or the serial console) in case something goes wrong.

### 1. Flash a supported version

Flash JetPack 7.2.1 with NVIDIA's ISO image or SDK Manager. JetPack 7.2.2 has no image of its own. NVIDIA's way there is to flash 7.2.1 and run `sudo apt update && sudo apt dist-upgrade`. Then check:

```bash
cat /etc/nv_tegra_release   # R39 (release), REVISION: 2.1
uname -r                    # 6.8.12-1021-tegra
```

### 2. Install the packages

```bash
sudo apt update
sudo apt install git build-essential device-tree-compiler v4l-utils i2c-tools \
  python3-numpy python3-opencv
V=$(dpkg-query -W -f='${Version}' nvidia-l4t-core)    # the release you flashed
sudo apt install nvidia-l4t-kernel-headers=6.8.12-tegra-$V \
  nvidia-l4t-kernel-oot-headers=6.8.12-tegra-$V nvidia-l4t-camera=$V nvidia-l4t-gstreamer=$V
```

`$V` keeps the headers on the version of your system. Without it, apt takes the newest release and pulls the rest of the system along.

### 3. Build

```bash
git clone https://github.com/xuhao1/imx585-jetson.git
cd imx585-jetson
make -j4
make test
```

This creates `build/nv_imx585.ko` and three overlays:

| Overlay | Name in Jetson-IO | Use |
|---|---|---|
| `imx585-cam1-4lane.dtbo` | IMX585 CAM1 4-lane | One camera on CAM1. Start here |
| `imx585-cam1-2lane.dtbo` | IMX585 CAM1 2-lane | One camera on CAM1 with a two-lane cable |
| `imx585-dual.dtbo` | IMX585 CAM0 + CAM1 2-lane | Two cameras. CAM0 only has two lanes, so both use two |

### 4. Connect the camera

**Shut down and unplug the Jetson first.** The connector carries 3.3 V next to signal pins. Use the CAM1 connector (J21 on the P3768) and a 22-pin cable that connects all four lanes. Check the contact side of the cable at both ends.

### 5. Install the driver and select the overlay

```bash
sudo make install
```

This copies the module and the overlays. It does not change the boot menu. Then use **one** of the following.

**A. NVIDIA developer kit, with Jetson-IO**

```bash
sudo /opt/nvidia/jetson-io/jetson-io.py
```

Choose *Configure Jetson 22pin CSI Connector*, *Configure for compatible hardware*, the overlay from the table above, then save and reboot.

**B. By hand, in `/boot/extlinux/extlinux.conf`**

Back the file up. Copy your current boot entry, give the copy a new label, add the `FDT` and `OVERLAYS` lines, and make it the default. Keep the old entry so that you can still boot it.

```text
DEFAULT imx585

LABEL imx585
      MENU LABEL IMX585 on CAM1
      LINUX /boot/Image
      INITRD /boot/initrd
      FDT /boot/dtb/<your base device tree>.dtb
      OVERLAYS /boot/imx585-cam1-4lane.dtbo
      APPEND <same line as in your current entry>
```

`ls /boot/dtb/` shows the base device tree. If your current entry already has an `FDT` line, keep it. Reboot when done.

**C. DAMIAO DM-ORIN NX V2.X**

This carrier has its own device tree. Use its installer instead of `make install`. It keeps the previous boot entry as a fallback.

```bash
python3 tools/install-dm.py check
sudo python3 tools/install-dm.py install      # --layout csi1-2lane or dual for the others
sudo reboot
```

### 6. Check that it works

```bash
sudo dmesg | grep imx585     # IMX585 24 MHz, 4 lanes, 14 modes
ls /dev/video0
python3 tools/snapshot.py runs/first --mode 0 --fps 30 --exposure 30000 --gain 279 --width 1280
python3 tools/bench.py --out runs/check --modes 1 --seconds 10
```

`snapshot.py` writes `runs/first.png` next to the RAW file. `bench.py` should report `PASS` at 90.16 fps. The module is not signed, so `module verification failed` in the log is expected.

### 7. Colour output through Argus

Argus rejects a sensor without a tuning file. Generate one on your Jetson and install it:

```bash
bash tools/argus-prepare.sh
sudo bash tools/argus-install.sh
```

The first script downloads NVIDIA's IQ migration tool and a FRAMOS reference tuning for the IMX585. Both have their own licence terms and are not part of this repository. The tool is made for R39.2.1 and has not been tried on other releases. Run it again after changing between four and two lanes, because the two have different frame rates. Then:

```bash
gst-launch-1.0 -e nvarguscamerasrc sensor-id=0 sensor-mode=0 num-buffers=300 ! \
  'video/x-raw(memory:NVMM),format=NV12,width=3840,height=2160,framerate=60/1' ! fakesink sync=false
```

The reference tuning was made for another lens and filter. Colours are usable, not calibrated.

### Remove

1. `sudo bash tools/argus-install.sh rollback`
2. Boot the old entry again. In Jetson-IO choose the previous configuration, otherwise set `DEFAULT` back. On the DAMIAO board run `sudo python3 tools/install-dm.py rollback`.
3. After the reboot, delete the file shown by `modinfo -n nv_imx585` and the `imx585-*.dtbo` files in `/boot`.

## Modes

Select a mode with the V4L2 control `sensor_mode` or the Argus property `sensor-mode`. Modes marked *crop* read only the centre of the sensor, so the field of view shrinks. **For 1080p with the full field of view use mode 3.**

| Mode | Size | Bits | Readout | 4 lanes, max fps | 2 lanes, max fps |
|---:|---|---:|---|---:|---:|
| 0 | 3840×2160 | 10 | 4K | 90.97 | 45.49 |
| 1 | 3856×2180 | 10 | full | 90.16 | 45.08 |
| 2 | 3856×2180 | 12 | full | 60.00 | 30.00 |
| 3 | 1928×1090 | 12 | 2×2 binned, full view | 60.00 | 60.00 |
| 4 | 1920×1080 | 10 | crop | 176.41 | 176.41 |
| 5 | 1280×720 | 10 | crop | 256.80 | 256.80 |
| 6 | 640×480 | 10 | crop | 368.85 | 368.85 |
| 7 | 320×240 | 10 | crop, V4L2 only | 654.42 | 654.42 |

Higher mode numbers are the same pictures at lower link rates for weak cables, V4L2 only. `build/modes.json` and `build/modes-2lane.json` list them. All rates were measured with every buffer checked for errors, gaps and size.

Argus delivered 4K at 60 fps and 1928×1090 at 60 fps without gaps. 4K at 90 fps through the ISP was not stable. Use V4L2 for that.

## Use from V4L2

```bash
v4l2-ctl -d /dev/video0 -c sensor_mode=1,bypass_mode=0,override_enable=1,preferred_stride=0 \
  --set-fmt-video=width=3856,height=2180,pixelformat=RG10
v4l2-ctl -d /dev/video0 -c frame_rate=90000000,exposure=10000,gain=120 \
  --stream-mmap=8 --stream-count=100 --stream-to=frames.raw
```

| Control | Unit | Range |
|---|---|---|
| `exposure` | µs | 10 up to the frame time |
| `gain` | 0.1 dB, steps of 3 | 0–720 |
| `frame_rate` | 0.000001 fps | 1000000 up to the mode's maximum |

- Set `sensor_mode` first, then the format, then rate, exposure and gain.
- Samples are 16 bit little endian with the data in the upper bits. Shift RAW10 right by 6 and RAW12 by 4. The black level is 50 in 10-bit units.
- Read rows with the `bytesperline` that `VIDIOC_G_FMT` returns. It is a multiple of 64 and can be longer than the picture.
- Change `preferred_stride` only before setting the format.

Module parameter `auto_hcg` (default on) uses high conversion gain from 25.5 dB. `pattern` selects a sensor test pattern for the next stream.

## Problems

| What you see | What to do |
|---|---|
| No `/dev/video0`, nothing in `dmesg` | The overlay is not active. Check `ls /proc/device-tree/bus@0/cam_i2cmux/` |
| `Remote I/O error` or `IMX585 setup failed` | The sensor does not answer. Check cable, contact side and that the module gets or makes a 24 MHz clock |
| `no timing for N lanes with DTBO mode set` | Module and overlay come from different builds. Run `make` and `sudo make install` again, then reboot |
| `corr_err: discarding frame` or Argus stops with `INVALID_SETTINGS` | CRC errors on the camera link. Shorten or reseat the cable. **2.4 GHz Wi-Fi next to the cable causes this too.** Use 5 GHz, and with an RTL8822CE card run `tools/wifi-roam.sh install`, because its driver scans 2.4 GHz every 45 s even then ([details, Chinese](docs/wifi.md)) |
| Argus says `No cameras available` | The tuning file for this lane count is missing, see step 7 |
| Horizontal stripes in the dark | On the tested module an interference of about 250 kHz enters the analogue side, most likely from its power supply. `tests/ripple.py` measures it ([details, Chinese](docs/noise.md)) |
| Build stops with `Needs Jetson Linux R39.2` | Another release, or the kernel headers are missing. See [Supported versions](#supported-versions) and step 2 |
| The camera is gone after a system update | The kernel changed. Run `make clean`, `make -j4` and the install step again |

## Porting to AGX Orin or another carrier

The module source does not depend on the board. A new carrier only needs an overlay. Copy `dt/cam1.dts.in` and change:

| Property | P3768, CAM1 | AGX Orin developer kit (P3737) |
|---|---|---|
| Connector | 22 pin | 120 pin, needs a camera interposer board |
| I²C path | `cam_i2cmux/i2c@1` | `i2c@3180000`, usually behind a mux on the interposer |
| `port-index`, `tegra_sinterface` | 2, `serial_c` | Depends on the interposer. FRAMOS uses 0, `serial_a` |
| `lane_polarity` | 0 | From the interposer schematic |
| Clock | `<&bpmp 37>` (EXTPERIPH2) | `<&bpmp 36>` (EXTPERIPH1) |
| `reset-gpios` | `<&gpio 160 1>` (AC.00) | Often `<&gpio 62 1>` (H.06) |
| `compatible`, `jetson-header-name` | P3768 list, `Jetson 22pin CSI Connector` | P3737 list, `Jetson AGX CSI Connector` |

The AGX column comes from public overlays, not from a test. `bus-width` in every endpoint must match the wired lanes. The driver selects its timing from it. The Argus scripts look for the sensor at the P3768 path and need the new one.

Reports and overlays for other boards are welcome.

## Tests

`make test` runs on any machine. The others need the camera and a still scene:

| Command | Checks |
|---|---|
| `python3 tools/bench.py --out runs/all --seconds 5` | Rate, errors and gaps of every mode |
| `python3 tests/geometry.py runs/bars.json` | Colour bars, pixel by pixel |
| `python3 tests/stride.py` | No shifted rows after changing modes |
| `python3 tests/gain.py` | No flash when the conversion gain changes |
| `python3 tests/argus.py runs/argus.json --pairs 0/60 3/60` | Frames delivered by the ISP |

Measured results are in [docs/results.md](docs/results.md) (Chinese), with the raw numbers in `docs/data`.

## Licence

GPL-2.0-only, see [LICENSE](LICENSE). The register tables are adapted from [Kurokesu/imx585-jetson-driver](https://github.com/Kurokesu/imx585-jetson-driver), which has the same licence.

[NOTICE](NOTICE) lists the sources. Thanks to Kurokesu, [will127534/imx585-v4l2-driver](https://github.com/will127534/imx585-v4l2-driver) and [FRAMOS](https://github.com/framosimaging/framos-jetson-drivers) for publishing their IMX585 work.

This is an independent project without any affiliation with Sony or NVIDIA.
