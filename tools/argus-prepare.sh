#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Run as the camera user after booting the IMX585 overlay. Downloads (or
# uses cached) pinned reference inputs. No system NVIDIA library is replaced.
set -euo pipefail
cd "$(dirname "$0")/.."
test -e /proc/device-tree/bus@0/cam_i2cmux/i2c@1/imx585@1a
grep -q 'R39 .*REVISION: 2\.' /etc/nv_tegra_release
if ! grep -q 'REVISION: 2\.1,' /etc/nv_tegra_release; then
    echo 'NVIDIA made this tuning tool for R39.2.1. It is untested on your release.' >&2
fi
if sudo fuser /dev/video0 /dev/v4l-subdev* 2>/dev/null; then
    echo 'Camera is busy' >&2
    exit 1
fi
# One NITO holds eight mode sets, so each lane count gets its own file.
endpoint=/proc/device-tree/bus@0/cam_i2cmux/i2c@1/imx585@1a/ports/port@0/endpoint
lanes=$(od -An -tu1 -j3 -N1 "$endpoint/bus-width" | tr -d ' ')
case $lanes in
4) name=wanshi_rear_IMX585.nito ;;
2) name=wanshi_IMX585_2lane.nito ;;
*) echo "Unexpected lane count $lanes" >&2; exit 1 ;;
esac
mkdir -p runs/iq
cd runs/iq
base=https://developer.download.nvidia.com/embedded/L4T/r39_Release_v2.1
branch=030d2584ef4c642446ba38f5b114a6e9817fd2f2
if [[ ! -f camera_hotfix.tbz2 ]]; then
    curl -fSL "$base/Jetson_customer_iq_migration_tools_r39.2.1_JP_7.2.1_GA.zip" -o iq.zip
    echo 'cc3ac3cebd833f3aac161d929b5f6aa13fa5726e30165ea46e2f3cd22775946a  iq.zip' | sha256sum -c
    unzip -p iq.zip Jetson_customer_iq_migration_tools/camera_hotfix/camera_hotfix.tbz2 > camera_hotfix.tbz2
fi
if [[ ! -f imx585.isp ]]; then
    curl -fSL "https://raw.githubusercontent.com/framosimaging/framos-jetson-drivers/$branch/isp/IMX585_IRC650.isp" -o imx585.isp
fi

r=$(sudo mktemp -d /run/imx585-iq.XXXXXXXX)
sudo chmod 755 "$r"
cleanup() {
    sudo systemctl stop imx585-calib.service 2>/dev/null || true
    sudo systemctl start nvargus-daemon
    sudo rm -rf -- "$r"
}
trap cleanup EXIT
sudo install -m644 camera_hotfix.tbz2 "$r/"
sudo install -m644 imx585.isp "$r/"
(
    cd "$r"
    echo 'aa4ab59b9a6cdb5292e093943049722fa1846c5d2de9af39bf549f1c09016bb8  camera_hotfix.tbz2' | sha256sum -c
    echo 'b336140075785e1ed06818f839239bdd9ae9d0010dd50b5edd6b044341bd270c  imx585.isp' | sha256sum -c
    sudo tar --no-same-owner --no-overwrite-dir -xjf camera_hotfix.tbz2
    sudo install -m644 imx585.isp var/nvidia/nvcam/settings/camera_overrides.isp
    sudo install -d -m755 output
)
lib=/usr/lib/aarch64-linux-gnu/nvidia
settings=/var/nvidia/nvcam/settings
sudo systemctl stop nvargus-daemon
sudo systemd-run --collect --unit=imx585-calib -p RuntimeMaxSec=5min \
    -p "BindPaths=$r$settings:$settings" \
    -p "BindReadOnlyPaths=$r$lib/libnvscf.so:$lib/libnvscf.so" \
    --setenv=NVCAMERA_NITO_PATH=CONFIG --setenv=NVCAMERA_NITO_DUMP_PATH="$r/output/binary.cfg" \
    /usr/sbin/nvargus-daemon
sleep 1
sudo systemctl is-active --quiet imx585-calib
timeout 10 nvargus_nvraw --lps
mkdir -p "generated-$lanes"
cd "generated-$lanes"
source_file="$r$settings/template.nito"
# Explicit mode IDs. Argus AE rejects 320x240. Do not try to convert its
# incomplete CFG. Higher modes are lower-link-speed V4L2 diagnostics.
exposures=(0.010 0.010 0.010 0.010 0.005 0.003 0.002)
for i in "${!exposures[@]}"; do
    timeout -k 3 20 nvargus_nvraw --file "$PWD/iq-$i.nvraw" --mode "$i" \
        --exp0 "${exposures[$i]}, 39.81" --skipframes 6
    test -s "iq-$i.nvraw"
    "$r/usr/sbin/nvcfg2nito" -t "$r$lib/libnvm_cam_tuning_l4t_cfg2nito.so" \
        -s "$source_file" -i "$r/output/binary_$i.cfg" -o "imx585-$i.nito" -k "$i"
    source_file="imx585-$i.nito"
done
cp "$source_file" "../$name"
sha256sum "../$name"
