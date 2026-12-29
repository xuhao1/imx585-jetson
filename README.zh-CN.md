# imx585-jetson

NVIDIA Jetson Orin 的索尼 IMX585（STARVIS 2，4K）相机驱动，支持 V4L2 RAW 采集和 Argus/ISP 彩色输出。

[English](README.md)

- **四通道**：3856×2180 RAW10 90 fps，1920×1080 裁切 176 fps，320×240 裁切 654 fps
- **两通道**：3840×2160 45 fps，全视场 1928×1090 60 fps
- 两种接法用同一个模块，通道数由设备树决定
- 暗光下自动启用高转换增益，切换时不闪帧
- 测试逐像素核对传感器彩条，不只看帧数

## 支持情况

| 平台 | 状态 |
|---|---|
| Orin NX 16GB（P3767-0000），达妙 DM-ORIN NX V2.X 载板，CAM1 口 | **已实测**，四通道和两通道 |
| Orin NX 或 Orin Nano，NVIDIA P3768 开发套件载板，CAM1 口 | 设备树能与 NVIDIA 原装设备树合并，未上实机 |
| CAM0 口，或双相机 | 已提供设备树，尚未接 IMX585 实测 |
| AGX Orin | 芯片和内核相同，但相机口接线不同，需要另写设备树，见[移植](#移植到-agx-orin-或其他载板) |

| 要求 | 内容 |
|---|---|
| 软件 | JetPack 7.2.x / Jetson Linux R39.2.x，见下表 |
| 相机 | 22 针 MIPI 接口的 IMX585 模组，I²C 地址 0x1a |
| 模组时钟 | 24 MHz。实测模组（万视 IMX585 V2.0）由载板供给。自带 24 MHz 晶振的模组应该可用，未实测 |

### 支持的版本

| JetPack | Jetson Linux | 内核 | 状态 |
|---|---|---|---|
| 7.2.1 | R39.2.1 | 6.8.12-1021-tegra | **已实测**，推荐 |
| 7.2.2 | R39.2.2 | 6.8.12-1029-tegra | 同一份源码可编译，尚未上实机 |
| 7.2 | R39.2.0 | 6.8.12-1021-tegra | 同一份源码可编译，尚未上实机 |
| 6.x | R36.4.7、R36.5.2 | 5.15 | 无法编译，内核的 I²C 驱动接口不同 |
| 其他 | | | 没有试过 |

模块只能用于编译时对应的内核。内核更新后需要重新编译并安装。

## 安装

请准备好 Jetson 的终端，以及能选择启动项的方式（显示器加键盘，或串口），以防出错。

### 1. 刷入支持的版本

用 NVIDIA 的 ISO 镜像或 SDK Manager 刷入 JetPack 7.2.1。JetPack 7.2.2 没有单独的镜像，NVIDIA 的做法是先刷 7.2.1，再运行 `sudo apt update && sudo apt dist-upgrade`。然后核对：

```bash
cat /etc/nv_tegra_release   # R39 (release), REVISION: 2.1
uname -r                    # 6.8.12-1021-tegra
```

### 2. 安装依赖

```bash
sudo apt update
sudo apt install git build-essential device-tree-compiler v4l-utils i2c-tools \
  python3-numpy python3-opencv
V=$(dpkg-query -W -f='${Version}' nvidia-l4t-core)    # 当前刷入的版本
sudo apt install nvidia-l4t-kernel-headers=6.8.12-tegra-$V \
  nvidia-l4t-kernel-oot-headers=6.8.12-tegra-$V nvidia-l4t-camera=$V nvidia-l4t-gstreamer=$V
```

`$V` 让头文件与当前系统版本一致。不写时，apt 会取最新版本，并连带升级整个系统。

### 3. 编译

```bash
git clone https://github.com/xuhao1/imx585-jetson.git
cd imx585-jetson
make -j4
make test
```

生成 `build/nv_imx585.ko` 和三个设备树覆盖层：

| 覆盖层 | Jetson-IO 中的名称 | 用途 |
|---|---|---|
| `imx585-cam1-4lane.dtbo` | IMX585 CAM1 4-lane | CAM1 单相机，先用这个 |
| `imx585-cam1-2lane.dtbo` | IMX585 CAM1 2-lane | CAM1 单相机，两通道排线 |
| `imx585-dual.dtbo` | IMX585 CAM0 + CAM1 2-lane | 双相机。CAM0 只有两条通道，所以两路都用两通道 |

### 4. 连接相机

**先关机并拔掉电源。** 接口上 3.3 V 紧挨着信号脚。使用 CAM1 口（P3768 上为 J21）和四条通道都连通的 22 针排线，两端都要核对触点朝向。

### 5. 安装驱动并选择覆盖层

```bash
sudo make install
```

这一步复制模块和覆盖层，不改启动菜单。接下来**任选一种**方式。

**A. NVIDIA 开发套件，使用 Jetson-IO**

```bash
sudo /opt/nvidia/jetson-io/jetson-io.py
```

依次选择 *Configure Jetson 22pin CSI Connector*、*Configure for compatible hardware*、上表中的覆盖层，保存并重启。

**B. 手动编辑 `/boot/extlinux/extlinux.conf`**

先备份该文件。复制现有启动项，换一个新标签，加上 `FDT` 和 `OVERLAYS` 两行，并设为默认。保留原启动项，以便随时切回。

```text
DEFAULT imx585

LABEL imx585
      MENU LABEL IMX585 on CAM1
      LINUX /boot/Image
      INITRD /boot/initrd
      FDT /boot/dtb/<你的基础设备树>.dtb
      OVERLAYS /boot/imx585-cam1-4lane.dtbo
      APPEND <与现有启动项相同>
```

用 `ls /boot/dtb/` 查看基础设备树。如果现有启动项已有 `FDT` 行，保持不变。完成后重启。

**C. 达妙 DM-ORIN NX V2.X**

这块载板有自己的设备树，请用专用安装器代替 `make install`。它会保留原启动项作为回退。

```bash
python3 tools/install-dm.py check
sudo python3 tools/install-dm.py install      # 其他布局加 --layout csi1-2lane 或 dual
sudo reboot
```

### 6. 验证

```bash
sudo dmesg | grep imx585     # IMX585 24 MHz, 4 lanes, 14 modes
ls /dev/video0
python3 tools/snapshot.py runs/first --mode 0 --fps 30 --exposure 30000 --gain 279 --width 1280
python3 tools/bench.py --out runs/check --modes 1 --seconds 10
```

`snapshot.py` 会在 RAW 旁边生成 `runs/first.png`。`bench.py` 应显示 `PASS` 和 90.16 fps。模块没有签名，日志里出现 `module verification failed` 属于正常现象。

### 7. Argus 彩色输出

没有调校文件时，Argus 会拒绝该传感器。在 Jetson 上生成并安装：

```bash
bash tools/argus-prepare.sh
sudo bash tools/argus-install.sh
```

第一个脚本会下载 NVIDIA 的 IQ 迁移工具和 FRAMOS 的 IMX585 参考调校。两者各有许可条款，不包含在本仓库中。该工具针对 R39.2.1，其他版本没有试过。四通道和两通道的帧率不同，切换后需要重新运行。然后：

```bash
gst-launch-1.0 -e nvarguscamerasrc sensor-id=0 sensor-mode=0 num-buffers=300 ! \
  'video/x-raw(memory:NVMM),format=NV12,width=3840,height=2160,framerate=60/1' ! fakesink sync=false
```

参考调校针对另一款镜头和滤光片，颜色可用，但没有经过标定。

### 卸载

1. `sudo bash tools/argus-install.sh rollback`
2. 切回原启动项。Jetson-IO 用户选回原来的配置，手动方式改回 `DEFAULT`，达妙载板运行 `sudo python3 tools/install-dm.py rollback`。
3. 重启后，删除 `modinfo -n nv_imx585` 显示的文件和 `/boot` 下的 `imx585-*.dtbo`。

## 模式

用 V4L2 控件 `sensor_mode` 或 Argus 属性 `sensor-mode` 选择。标为“裁切”的模式只读传感器中心，视场会变小。**需要全视场的 1080p 时用模式 3。**

| 模式 | 画面 | 位深 | 读出 | 四通道上限 fps | 两通道上限 fps |
|---:|---|---:|---|---:|---:|
| 0 | 3840×2160 | 10 | 4K | 90.97 | 45.49 |
| 1 | 3856×2180 | 10 | 全幅 | 90.16 | 45.08 |
| 2 | 3856×2180 | 12 | 全幅 | 60.00 | 30.00 |
| 3 | 1928×1090 | 12 | 2×2 合并，全视场 | 60.00 | 60.00 |
| 4 | 1920×1080 | 10 | 裁切 | 176.41 | 176.41 |
| 5 | 1280×720 | 10 | 裁切 | 256.80 | 256.80 |
| 6 | 640×480 | 10 | 裁切 | 368.85 | 368.85 |
| 7 | 320×240 | 10 | 裁切，仅 V4L2 | 654.42 | 654.42 |

更大的编号是同样画面的低链路速率版本，用于质量较差的排线，仅支持 V4L2，见 `build/modes.json` 和 `build/modes-2lane.json`。所有帧率均为实测，每个缓冲区都检查了错误标志、缺号和尺寸。

Argus 实测 4K 60 fps 和 1928×1090 60 fps 无间隔。4K 90 fps 经 ISP 不稳定，请改用 V4L2。

## V4L2 使用

```bash
v4l2-ctl -d /dev/video0 -c sensor_mode=1,bypass_mode=0,override_enable=1,preferred_stride=0 \
  --set-fmt-video=width=3856,height=2180,pixelformat=RG10
v4l2-ctl -d /dev/video0 -c frame_rate=90000000,exposure=10000,gain=120 \
  --stream-mmap=8 --stream-count=100 --stream-to=frames.raw
```

| 控件 | 单位 | 范围 |
|---|---|---|
| `exposure` | µs | 10 到单帧时长 |
| `gain` | 0.1 dB，步进 3 | 0–720 |
| `frame_rate` | 0.000001 fps | 1000000 到该模式上限 |

- 先设 `sensor_mode`，再设格式，最后设帧率、曝光和增益。
- 样本为 16 位小端，数据在高位。RAW10 右移 6 位，RAW12 右移 4 位。黑电平以 10 位计为 50。
- 按 `VIDIOC_G_FMT` 返回的 `bytesperline` 逐行读取。它是 64 的整数倍，可能比画面宽。
- `preferred_stride` 只能在设置格式之前修改。

模块参数 `auto_hcg`（默认开）在 25.5 dB 以上启用高转换增益。`pattern` 选择下一次开流使用的传感器测试图。

## 常见问题

| 现象 | 处理 |
|---|---|
| 没有 `/dev/video0`，`dmesg` 也没有信息 | 覆盖层没有生效，检查 `ls /proc/device-tree/bus@0/cam_i2cmux/` |
| `Remote I/O error` 或 `IMX585 setup failed` | 传感器没有应答。检查排线、触点朝向，以及模组是否有 24 MHz 时钟 |
| `no timing for N lanes with DTBO mode set` | 模块和覆盖层来自不同的编译。重新 `make` 和 `sudo make install`，再重启 |
| `corr_err: discarding frame`，或 Argus 报 `INVALID_SETTINGS` 停流 | 相机链路 CRC 错误。缩短或重插排线。**排线旁的 2.4 GHz Wi-Fi 也会造成**，请用 5 GHz。RTL8822CE 网卡还要运行 `tools/wifi-roam.sh install`，它的驱动连着 5 GHz 时也会每 45 秒扫描 2.4 GHz（[详情](docs/wifi.md)） |
| Argus 提示 `No cameras available` | 缺少当前通道数的调校文件，见第 7 步 |
| 暗处有横纹 | 实测模组的模拟侧混入约 250 kHz 干扰，供电嫌疑最大。用 `tests/ripple.py` 测量（[详情](docs/noise.md)） |
| 编译提示 `Needs Jetson Linux R39.2` | 系统版本不同，或缺少内核头文件，见[支持的版本](#支持的版本)和第 2 步 |
| 系统更新后相机消失 | 内核变了，重新执行 `make clean`、`make -j4` 和安装步骤 |

## 移植到 AGX Orin 或其他载板

模块源码与载板无关，新载板只需要一份设备树覆盖层。复制 `dt/cam1.dts.in`，修改以下内容：

| 属性 | P3768，CAM1 | AGX Orin 开发套件（P3737） |
|---|---|---|
| 接口 | 22 针 | 120 针，需要相机转接板 |
| I²C 路径 | `cam_i2cmux/i2c@1` | `i2c@3180000`，通常经过转接板上的切换芯片 |
| `port-index`、`tegra_sinterface` | 2、`serial_c` | 取决于转接板，FRAMOS 用 0、`serial_a` |
| `lane_polarity` | 0 | 查转接板原理图 |
| 时钟 | `<&bpmp 37>`（EXTPERIPH2） | `<&bpmp 36>`（EXTPERIPH1） |
| `reset-gpios` | `<&gpio 160 1>`（AC.00） | 常见为 `<&gpio 62 1>`（H.06） |
| `compatible`、`jetson-header-name` | P3768 列表、`Jetson 22pin CSI Connector` | P3737 列表、`Jetson AGX CSI Connector` |

AGX 一列来自公开的设备树，没有实测。每个 endpoint 的 `bus-width` 必须等于实际接线的通道数，驱动据此选择时序。Argus 脚本按 P3768 的路径查找传感器，需要一并修改。

欢迎反馈其他平台的测试结果和设备树。

## 测试

`make test` 在任何机器上都能运行，其余需要相机和静止场景：

| 命令 | 检查内容 |
|---|---|
| `python3 tools/bench.py --out runs/all --seconds 5` | 各模式的帧率、错误和缺帧 |
| `python3 tests/geometry.py runs/bars.json` | 彩条逐像素核对 |
| `python3 tests/stride.py` | 切换模式后没有错行 |
| `python3 tests/gain.py` | 转换增益切换时不闪帧 |
| `python3 tests/argus.py runs/argus.json --pairs 0/60 3/60` | ISP 实际交付的帧 |

实测结果见 [docs/results.md](docs/results.md)，原始数据在 `docs/data`。

## 许可

GPL-2.0-only，见 [LICENSE](LICENSE)。寄存器表改编自 [Kurokesu/imx585-jetson-driver](https://github.com/Kurokesu/imx585-jetson-driver)，两者许可相同。

来源见 [NOTICE](NOTICE)。感谢 Kurokesu、[will127534/imx585-v4l2-driver](https://github.com/will127534/imx585-v4l2-driver) 和 [FRAMOS](https://github.com/framosimaging/framos-jetson-drivers) 公开他们的 IMX585 工作。

本项目为独立项目，与索尼和 NVIDIA 无关。
