#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# The Realtek RTL8822CE driver scans every band about every 45 s to look for a
# better access point, also while connected on 5 GHz. The 2.4 GHz probes cause
# CSI CRC errors on this board, and a single one can end an Argus stream.
# This turns off only that scan. The board no longer moves to a stronger access
# point by itself, reconnecting after a loss still works.
set -euo pipefail
hook=/etc/NetworkManager/dispatcher.d/90-imx585-wifi-roam
flags=(/proc/net/rtl88x2ce/*/roam_flags)
[[ -e ${flags[0]} ]] || { echo 'No RTL8822CE interface' >&2; exit 1; }
set_flags() { for f in "${flags[@]}"; do echo "$1" | sudo tee "$f" >/dev/null; done; }
case ${1:-status} in
status) ;;
install)
    sudo install -m755 /dev/stdin "$hook" <<'HOOK'
#!/bin/sh
# Managed by imx585 tools/wifi-roam.sh. Bit 2 is the periodic roaming scan.
f=/proc/net/rtl88x2ce/$1/roam_flags
if [ "$2" = up ] && [ -w "$f" ]; then echo 0x03 > "$f"; fi
HOOK
    set_flags 0x03
    ;;
remove)
    sudo rm -f "$hook"
    set_flags 0x07
    ;;
*)
    echo "Usage: $0 [status | install | remove]" >&2
    exit 2
    ;;
esac
for f in "${flags[@]}"; do echo "$f $(sudo cat "$f")"; done
[[ -e $hook ]] && echo "$hook installed" || echo 'Not persistent'
