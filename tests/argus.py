#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Measure post-ISP NVMM buffers at a GStreamer fakesink with no display sync."""
import argparse
import json
from pathlib import Path
import statistics
import sys
import time

import gi
gi.require_version('Gst', '1.0')
from gi.repository import Gst

Gst.init(None)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from bench import load_modes  # noqa: E402
MODES = load_modes()


def stream(index, fps, seconds, fast=False):
    mode = MODES[index]
    n = int(fps * seconds) + 12
    us = int(min(30000, 920000/fps))
    opts = 'tnr-mode=0 ee-mode=0 ' if fast else ''
    desc = (f'nvarguscamerasrc sensor-id=0 sensor-mode={index} num-buffers={n} {opts}'
            f'exposuretimerange="{us*1000} {us*1000}" gainrange="39.81 39.81" '
            'ispdigitalgainrange="1 1" ! video/x-raw(memory:NVMM),format=NV12,'
            f'width={mode["width"]},height={mode["height"]},framerate={fps}/1 ! '
            'fakesink name=out sync=false signal-handoffs=true enable-last-sample=false')
    pipeline = Gst.parse_launch(desc)
    samples = []

    def on_buffer(_sink, buffer, _pad):
        samples.append((buffer.pts, time.monotonic_ns(),
                        buffer.has_flags(Gst.BufferFlags.CORRUPTED)))

    pipeline.get_by_name('out').connect('handoff', on_buffer)
    error = ''
    try:
        pipeline.set_state(Gst.State.PLAYING)
        msg = pipeline.get_bus().timed_pop_filtered(
            int((seconds*4+12)*Gst.SECOND), Gst.MessageType.ERROR | Gst.MessageType.EOS)
        if not msg:
            error = 'timeout'
        elif msg.type == Gst.MessageType.ERROR:
            error = str(msg.parse_error())
    finally:
        pipeline.set_state(Gst.State.NULL)

    def rate(data, col):
        if len(data) < 2 or data[-1][col] <= data[0][col]:
            return 0
        return round((len(data)-1)*1e9/(data[-1][col]-data[0][col]), 4)

    pts = [b[0] for b in samples]
    intervals = [(q-p)/1e6 for p, q in zip(pts, pts[1:])]
    gaps = sum(d > 1500/fps or d <= 0 for d in intervals)
    bad = sum(bool(b[2]) for b in samples)
    delivered = rate(samples[10:], 1)
    steady = intervals[10:]
    steady_gaps = sum(d > 1500/fps or d <= 0 for d in steady)
    passed = (not error and len(samples) == n and not bad and not gaps
              and abs(rate(samples, 0) - fps) < fps*.01)
    return dict(mode=index, fast=fast, requested_fps=fps, count=len(samples), expected=n,
                pts_fps=rate(samples, 0), downstream_fps=delivered,
                gaps=gaps, steady_gaps=steady_gaps, corrupted=bad, max_ms=max(intervals, default=None),
                median_ms=statistics.median(intervals) if intervals else None,
                error=error, passed=passed)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('output', type=Path)
    ap.add_argument('--fast', action='store_true', help='disable temporal NR and edge enhancement')
    ap.add_argument('--seconds', type=float, default=3)
    ap.add_argument('--pairs', nargs='+', default=['0/30', '0/90', '1/90', '2/59',
                                                  '3/59', '4/176', '5/256', '6/368'])
    args = ap.parse_args()
    if args.output.exists():
        ap.error('Use an unused output path')
    results = []
    for pair in args.pairs:
        i, req = map(int, pair.split('/'))
        if i not in range(7) or not 1 <= req <= MODES[i]['rate']/1e6:
            ap.error('Use tuned sensor_mode IDs 0-6 and legal frame rates')
        r = stream(i, req, args.seconds, args.fast)
        results.append(r)
        print('RESULT', r, flush=True)
        args.output.write_text(json.dumps(results, indent=2) + '\n')
        if r['error']:
            break
    raise SystemExit(int(not all(r['passed'] for r in results)))
