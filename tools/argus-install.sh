#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $EUID == 0 ]] || { echo 'Use sudo' >&2; exit 1; }
dropin=/etc/systemd/system/nvargus-daemon.service.d/85-imx585-csi1.conf
tuning=/var/nvidia/nvcam/settings/wanshi_rear_IMX585.nito
if [[ ${1-} == rollback ]]; then
    if [[ -e "$dropin" ]]; then
        grep -q '^# imx585-csi1 managed$' "$dropin"
        rm -f "$dropin" /run/imx585-argus.env
    fi
else
    grep -q 'R39 .*REVISION: 2.1,' /etc/nv_tegra_release
    test -d /proc/device-tree/bus@0/cam_i2cmux/i2c@1/imx585@1a
    if [[ -e "$dropin" ]]; then
        grep -q '^# imx585-csi1 managed$' "$dropin"
    elif [[ -e "$tuning" ]]; then
        cmp "$tuning" runs/iq/wanshi_rear_IMX585.nito
    fi
    # The first file belongs to the four-lane overlay, the second to the others.
    found=0
    for file in wanshi_rear_IMX585.nito wanshi_IMX585_2lane.nito; do
        if [[ -s runs/iq/$file ]]; then
            install -m644 "runs/iq/$file" "/var/nvidia/nvcam/settings/$file"
            found=1
        fi
    done
    (( found )) || { echo 'Run tools/argus-prepare.sh first' >&2; exit 1; }
    mkdir -p "$(dirname "$dropin")"
    cat >"$dropin.new" <<'UNIT'
# imx585-csi1 managed
[Service]
# Without an IMX585 in the device tree the previous environment stays.
ExecStartPre=/bin/sh -ec 'if test -d /proc/device-tree/bus@0/cam_i2cmux/i2c@1/imx585@1a; then echo NVCAMERA_NITO_PATH=/var/nvidia/nvcam/settings/wanshi_rear_IMX585.nito > /run/imx585-argus.env; else rm -f /run/imx585-argus.env; fi'
# Two-lane layouts have other frame rates and need their own tuning file.
ExecStartPre=/bin/sh -ec 'w=/proc/device-tree/bus@0/cam_i2cmux/i2c@1/imx585@1a/ports/port@0/endpoint/bus-width; if test -e $$w && test $$(od -An -tu1 -j3 -N1 $$w) = 2; then echo NVCAMERA_NITO_PATH=/var/nvidia/nvcam/settings/wanshi_IMX585_2lane.nito > /run/imx585-argus.env; fi'
EnvironmentFile=-/run/imx585-argus.env
UNIT
    mv "$dropin.new" "$dropin"
fi
systemctl daemon-reload
systemctl restart nvargus-daemon
systemctl is-active nvargus-daemon
