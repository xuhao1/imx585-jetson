#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Run a camera test during real traffic through the AP and back through
# Ethernet. The peer exists for this invocation in an isolated namespace.
set -euo pipefail
export LC_ALL=C
if (( $# < 5 )); then
    echo "Usage: $0 OUT SECONDS MBPS {up|down|both} MODE [MODE ...] (or MODE/FPS for Argus)" >&2
    exit 2
fi
out=$1 seconds=$2 mbps=$3 direction=$4
shift 4
wifi=${WIFI_IF:-wlP1p1s0}
wired=${WIRED_IF:-enP7p1s0}
[[ $seconds =~ ^[0-9]+$ && $mbps =~ ^[0-9]+$ && ! -e $out ]] || exit 2
[[ $seconds -ge 1 && $mbps -ge 1 && $mbps -le 100 ]] || exit 2
case "$direction" in
    up) flags=() ;;
    down) flags=(-R) ;;
    both) flags=(--bidir) ;;
    *) echo "Use up, down or both" >&2; exit 2 ;;
esac
root=$(cd "$(dirname "$0")/.." && pwd)
ns=imx585-peer-$$
port=$((50000+$$%12000))
duration=$(((seconds+1)*$#+4))
isp=0
if [[ $1 == */* ]]; then
    isp=1
    duration=$(((seconds+3)*$#+8))
fi
for item in ip iw sudo iperf3 setpriv python3; do command -v "$item" >/dev/null; done
test "$(cat "/sys/class/net/$wired/carrier")" = 1
iw dev "$wifi" link | grep -q 'freq:'
sudo -n true 2>/dev/null || sudo -v
mkdir -p "$out"
peer() { sudo -n ip netns exec "$ns" "$@"; }
cleanup() {
    if [[ -n ${client_pid:-} ]]; then kill "$client_pid" 2>/dev/null || true; fi
    # Kill only processes remaining in the transient, newly created namespace.
    sudo -n ip netns pids "$ns" | xargs -r sudo -n kill || true
    sudo -n ip netns del "$ns"
}
record() {
    date --iso-8601=ns
    iw dev "$wifi" info | grep -E 'channel|txpower'
    iw dev "$wifi" link | grep -E 'freq:|signal:|bitrate:'
    for key in rx_bytes tx_bytes rx_packets tx_packets; do
        echo "$key $(cat "/sys/class/net/$wifi/statistics/$key")"
    done
}
sudo -n ip netns add "$ns"
trap cleanup EXIT
sudo -n ip link add link "$wired" name campeer netns "$ns" type macvlan mode bridge
peer ip link set lo up
peer ip link set campeer up
for _ in {1..10}; do
    sleep .5
    addr=$(peer ip -o -6 address show dev campeer scope link |
        awk '!/tentative|dadfailed/ {split($4,a,"/"); print a[1]; exit}')
    [[ $addr == fe80:* ]] && break
done
[[ $addr == fe80:* ]] || { echo 'No link-local IPv6 address' >&2; exit 1; }
ping -6 -q -n -c 2 -W1 "$addr%$wifi" > "$out/route-check.txt"
peer setpriv --reuid="$(id -u)" --regid="$(id -g)" --clear-groups \
    timeout "$((duration+10))" iperf3 -6 -s -1 --idle-timeout 6 \
    -B "$addr%campeer" -p "$port" > "$out/peer.log" 2>&1 &
server_pid=$!
sleep .4
record | tee "$out/before.txt"
since=$(date --iso-8601=seconds)
timeout "$((duration+7))" iperf3 -6 -c "$addr%$wifi" --connect-timeout 2000 \
    -p "$port" -t "$duration" -b "${mbps}M" "${flags[@]}" --forceflush \
    > "$out/traffic.log" 2>&1 &
client_pid=$!
sleep 1.3
kill -0 "$client_pid" || { cat "$out/traffic.log"; exit 1; }
rc=0
if (( isp )); then
    python3 -u "$root/tests/argus.py" "$out/argus.json" --seconds "$seconds" \
        --pairs "$@" >"$out/gst.log" 2>&1 || rc=$?
    grep RESULT "$out/gst.log" || tail -10 "$out/gst.log"
else
    python3 "$root/tools/bench.py" --out "$out/video" --seconds "$seconds" \
        --modes "$@" || rc=$?
fi
if ! kill -0 "$client_pid" 2>/dev/null; then
    echo "Network load stopped before video test finished" >&2
    exit 1
fi
wait "$client_pid"
unset client_pid
wait "$server_pid"
record | tee "$out/after.txt"
tail -8 "$out/traffic.log"
sudo -n journalctl -b -k --since "$since" -o cat --no-pager |
    awk '/corr_err:|imx585.*(failed|error)|timed out|Physical rate:/' > "$out/vi.log"
if (( isp )); then
    sudo -n journalctl -b -u nvargus-daemon --since "$since" -o cat --no-pager |
        awk '/corr_err:|SCF: Error|timed out/' >> "$out/vi.log"
fi
if grep -Eq 'corr_err:|failed|timed out|SCF: Error' "$out/vi.log"; then rc=1; fi
exit "$rc"
