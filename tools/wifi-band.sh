#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Inspect the active channel without changing the radio. Optional explicit
# handoff to an existing, verified NetworkManager profile.
set -euo pipefail
export LC_ALL=C
wifi=${WIFI_IF:-wlP1p1s0}
action=${1:-status}
if [[ $action == switch ]]; then
    profile=${2:-IMX585 5GHz}
    [[ $(nmcli -g 802-11-wireless.band con show "$profile") == a ]] || {
        echo 'Choose a saved 5 GHz-only profile' >&2
        exit 1
    }
    if [[ -n ${SSH_CONNECTION-} ]]; then
        read -r peer _ ourip _ <<< "$SSH_CONNECTION"
        if ip route get "$peer" from "$ourip" | grep -qw "$wifi" ||
            ip -o addr show "$wifi" | grep -Fq " $ourip/"; then
            echo 'Switch from a wired session or local console.' >&2
            exit 1
        fi
    fi
    sudo nmcli -w 30 connection up "$profile" ifname "$wifi"
elif [[ $action != status ]]; then
    echo "Usage: $0 [status | switch [5GHz-profile]]" >&2
    exit 2
fi
link=$(iw dev "$wifi" link)
freq=$(awk '/freq:/{print int($2)}' <<< "$link")
iw dev "$wifi" info | awk '/channel |txpower /'
awk '/signal:|bitrate:/' <<< "$link"
if [[ -z $freq ]]; then
    echo 'No active Wi-Fi link.' >&2
    exit 3
elif (( freq >= 2400 && freq < 2500 )); then
    echo '2.4 GHz active. Channel 6 caused CSI errors under load on this unit.' >&2
    exit 4
elif (( freq != 5745 )); then
    echo 'This channel has not been qualified for the camera.' >&2
    exit 5
fi
echo 'Using the tested 5745 MHz primary channel. Verify your setup under load.'
