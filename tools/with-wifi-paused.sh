#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Optional, explicit RF isolation on the DM board. This disconnects ALL
# Wi-Fi interfaces for the duration of the command. Ethernet stays up.
set -euo pipefail
(( $# )) || { echo "Usage: $0 COMMAND [ARG ...]" >&2; exit 2; }
if [[ $(nmcli radio wifi) == disabled ]]; then
    exec "$@"
fi
[[ $(cat /sys/class/net/enP7p1s0/carrier) == 1 ]] || exit 1
if [[ -n ${SSH_CONNECTION-} ]]; then
    read -r peer _ localip _ <<< "$SSH_CONNECTION"
    ip route get "$peer" from "$localip" | grep -qw enP7p1s0 || {
        echo 'SSH is not using the wired interface' >&2
        exit 1
    }
    ip -o addr show enP7p1s0 | grep -Fq " $localip/" || exit 1
fi
sudo -n true 2>/dev/null || sudo -v
unit=imx585-wifi-restore-$$
sudo systemd-run --quiet --unit="$unit" --on-active=10min /usr/bin/nmcli radio wifi on
restore() {
    sudo -n nmcli radio wifi on && sudo -n systemctl stop "$unit.timer" || true
    nmcli radio wifi
}
trap restore EXIT
sudo nmcli radio wifi off
sleep 1
[[ $(nmcli radio wifi) == disabled ]]
"$@"
