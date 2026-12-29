# IMX585 与 Wi-Fi 并发实测

## 结论和当前设置

**补充（2026-12-30）**：只连 5 GHz 还不够。RTL8822CE 驱动的主动漫游每 45 秒左右扫描一次全部频段，扫到 2.4 GHz 时会打坏 3–9 帧。V4L2 只丢这几帧，Argus 会报错并结束整条流。扫描由网卡驱动内部发起，`iw event` 看不到，只能从热点缓存的刷新时间看出。

| 主动漫游 | 采集 | 扫描 | 坏帧 |
|---|---|---:|---:|
| 开（默认，`roam_flags` 0x07） | 全幅 60 fps，56 秒 | 1 次，紧接在坏帧之后 | 6 |
| 关（0x03） | 全幅 60 fps，100 秒 | 0 | 0 |

`tools/wifi-roam.sh install` 关闭这项扫描并在每次连接后重新写入。装好并重启后，Argus 1928×1090 @ 60 fps 连续 62 秒共 3,732 帧无间隔，内核没有 CSI 坏帧记录。

本机已选用同一台路由器的 **5 GHz 主信道 149（5745 MHz）**。系统保留原 2.4 GHz 配置，新增的 NetworkManager 连接名为 `IMX585 5GHz`，限制 5 GHz 频段并绑定实测接入点，自动连接优先级 50。原连接优先级 0。未更改路由器、无线管理域或相机生产时序，未常驻锁定发射功率。当前配置保存在板端，Git 中不包含无线密码。

本次测试在 2.4 GHz 信道 6 的默认无线配置下，无法仅靠改变相机链路速率消除丢帧。切换到 5 GHz 后，相机可以保留全幅 90 fps 时序。只验证了这两个实际接入点。若离开覆盖范围或接入点变更，系统可能退回 2.4 GHz。换无线环境、线缆、天线位置时应重新验收。

```bash
cd ~/AI/imx585-csi1
tools/wifi-band.sh
# 如果已退回 2.4 GHz，在有线 SSH 或本机终端切换
tools/wifi-band.sh switch
```

## 如何分辨频点冲突

在同一块 Orin NX、同一模组与排线上，通过 iperf3 从无线口持续上传 20 Mbit/s，经接入点回到本板以太网口的临时 macvlan 端点。临时端点仅有 IPv6 链路本地地址，位于独立网络命名空间。测试流量留在局域网，结束后删除临时端点。每帧检查 V4L2 的错误标志、长度、序号和时间戳。即使序号连续，带错误标志的缓冲区也计为坏帧。

临时 V4L2 模块同时切换 IMX585 DATARATE_SEL、NVCSI 接收时钟和 VI 模式属性。每轮用传感器寄存器回读及 RCE 的 Physical rate 验证速率。全幅组固定 3856×2180、四通道、HMAX 1320、VMAX 2250、25 fps。ROI 组固定 1920×1080、HMAX 660、VMAX 1150、97.826 fps。均为 10 ms 曝光和 33 dB 增益。每组先正序后逆序，每次请求 3 秒。以下为网卡**默认自动功率**的对照，单元格为错误缓冲区数 / 总数。

| 每通道 Mb/s | D-PHY 时钟 MHz | 输出 | 2437 MHz 信道 6 | 5745 MHz 信道 149 |
|---:|---:|---|---:|---:|
| 594 | 297 | 全幅 RAW10 | 151/152 | 0/152 |
| 720 | 360 | 全幅 RAW10 | 149/152 | 0/152 |
| 1188 | 594 | 全幅 RAW10 | 150/152 | 0/152 |
| 1440 | 720 | 全幅 RAW10 | 148/152 | 0/152 |
| 2079 | 1039.5 | 全幅 RAW10 | 150/152 | 0/152 |
| 2376 | 1188 | 全幅 RAW10 | 151/152 | 0/152 |
| 720 | 360 | 全幅 RAW12 | 147/152 | 0/152 |
| 891 | 445.5 | 全幅 RAW12 | 146/152 | 0/152 |
| 1440 | 720 | 全幅 RAW12 | 148/152 | 0/152 |
| 1782 | 891 | 全幅 RAW12 | 146/152 | 0/152 |
| 1188 | 594 | 1080p 裁切 RAW10 | 335/590 | 0/590 |
| 1440 | 720 | 1080p 裁切 RAW10 | 301/590 | 0/590 |
| 2079 | 1039.5 | 1080p 裁切 RAW10 | 384/590 | 0/590 |
| 2376 | 1188 | 1080p 裁切 RAW10 | 330/590 | 0/590 |

[逐档结果](data/rf/link-comparison.json)合计 2836/3880 对 0/3880，其中全幅组为 1486/1520 对 0/1520。可用 `python3 tests/compare_links.py docs/data/rf` 对照 [2.4 GHz RCE 记录](data/rf/two-rates-rce.txt) 和 [5 GHz RCE 记录](data/rf/five-rates-rce.txt)，重算上述结果。对应的临时测试模式 ID 只适用于该次扫描。

- **功率混杂因素**。两个 AP 配置下网卡自动上限分别约 15 和 7 dBm。额外指定相同 700 mBm 上限后，网卡的 OFDM 目标读回均为 6.76 dBm。相同 14 组相机参数各做一次，[信道 6](data/rf/two-matched/video/summary.json) 84/1940 错误，[信道 149](data/rf/five-matched/video/summary.json) 0/1940。具体调制方式仍受驱动及区域规则约束，发射上限不等于实测辐射功率。Wi-Fi 带宽分别为 20 和 80 MHz，链路速率、占空比及射频路径也不同。上述试验不能定位某条精确谐波，不能推断所有 2.4 GHz 信道都不可用。
- **接收时序**。在信道 6 上传时，试了自动和不同 T_HS_SETTLE 值（32–53 个时钟周期，含自动共 14 组）。[固件确认的参数](data/rf/two-settle-rce.txt)对应的[测试](data/rf/two-settle/video/summary.json)全部出现错误。[前端增益](data/rf/two-afe/video/summary.json)及[边沿延时](data/rf/two-edge/video/summary.json)请求也没有找到无错误组，RCE 回报的 AFE_HFGAIN 始终是 6，无法确认所有请求实际生效，没有写入正式配置。
- **无线发射**。信道 6 默认功率下，20 Mbit/s 上传时[两档高速 RAW10](data/rf/two-default-load/summary.json)有 510/908 个错误缓冲区。早期在原信道暂时下调无线发射上限时错误明显减少，但可能损失覆盖范围。这些实验参数均已撤销。未屏蔽 CRC 校验，也没有丢弃失败样本来提高帧率数字。

## 正式驱动并发回归

扫频结束后已卸载临时模块，加载已安装的 `nv_imx585`，恢复 Argus 服务。执行 NetworkManager 配置重载，重新激活保存的 5 GHz 连接，网卡发射功率为自动，省电策略未变。通过重新连接验证了配置，未为此次网络调整重启整板。

| 项目 | 无线 TCP 负载 | 相机结果 |
|---|---|---|
| [全幅 RAW10](data/rf/production-full/video/summary.json) | 上下行各 30 Mbit/s | 90.003 秒，90.164 fps，8,116/8,116 帧合格 |
| [14 档 RAW 逐档峰值](data/rf/production-modes/video/summary.json) | 上下行各 40 Mbit/s | 每档 3 秒，6,427/6,427 帧合格 |
| [Argus 3840×2160 NV12](data/rf/production-isp/argus.json) | 上下行各 30 Mbit/s | 30 秒测得 59.997 fps，1,812 帧，无异常间隔或损坏标志 |

三次正式驱动测试未检出 CSI 采集错误。[无线吞吐记录](data/rf/throughput.txt)保留了各轮真实 TCP 传输结果。

合格表示帧率、错误标志、序号、时间戳、尺寸均满足 [RAW 判据](results.md)。TCP 有重传与相机坏帧是两种不同事件。网络回环使用独立的测试流量，摄像头数据在板上验收，未将未压缩 RAW 作为无线载荷。

### 复测和回退

要求无线和有线口在同一二层网络，允许无线至有线互通并支持 IPv6 链路本地地址。板端已具备 iperf3、iproute2、iw、sudo、Python、V4L2 与 GStreamer。选择空闲相机和全新的输出目录。测试脚本不改动路由器或无线连接。

```bash
cd ~/AI/imx585-csi1
tools/wifi-band.sh
tests/wifi-load.sh runs/rf/recheck-full 90 30 both 1
tests/wifi-load.sh runs/rf/recheck-modes 3 40 both 0 1 2 3 4 5 6 7 8 9 10 11 12 13
tests/wifi-load.sh runs/rf/recheck-isp 30 30 both 0/60
```

`tests/wifi-load.sh` 第二个数字表示每个方向的目标 Mbit/s，`both` 表示双向并发。若连接退回 2.4 GHz，在有线管理或本机终端执行 `tools/wifi-band.sh switch`。若要撤销新增连接，请在有线或本地终端先重新连接原 Wi-Fi，再执行 `sudo nmcli connection delete 'IMX585 5GHz'`。该操作只涉及板端新增的连接，原连接保留。

扫频和接收端参数对照用的临时模块已从主线移除，数据保留在 `docs/data/rf/`。需要重做时检出提交 `8e1fdad`，其中的 `make rf-lab` 可生成当时的模块。射频条件改变后需要复测，尤其是信道 1、11 或其他 5 GHz 接入点。
