#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Test CSI / VI / memory geometry with sensor-generated Bayer colour bars."""
from pathlib import Path
import argparse
import json
import re
import subprocess as sp
import sys
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from bench import load_modes  # noqa: E402
PARAM = Path('/sys/module/nv_imx585/parameters/pattern')
MODES = load_modes()
V4L = ['v4l2-ctl', '-d', '/dev/video0']


def pattern(n):
    sp.run(['sudo', '-n', 'tee', str(PARAM)], input=str(n), text=True,
           stdout=sp.DEVNULL, check=True)


def reference(m, pat):
    # 80-pixel bands: white, yellow, cyan, green, magenta, red, blue,
    # black, repeating. R toggles every 2 bands, G every 4, B every 1.
    y, x = np.ogrid[:m['height'], :m['width']]
    bit = np.array([[2, 4], [4, 1]], dtype=np.uint8)[y % 2, x % 2]
    band = ((x if pat == 5 else y) // 80) % 8
    return ((bit & band) == 0).astype(np.uint16) * ((1 << m['bits']) - 1)


def check(m, pat, n, request, negative):
    w, h, b = m['width'], m['height'], m['bits']
    sp.run(V4L + ['-c', f'sensor_mode={m["mode"]},bypass_mode=0,override_enable=1,'
                  f'preferred_stride={request}', f'--set-fmt-video=width={w},height={h},'
                  f'pixelformat=RG{b}'], check=True)
    fmt = sp.check_output(V4L + ['--get-fmt-video'], text=True)
    stride = int(re.search(r'Bytes per Line\s*:\s*(\d+)', fmt)[1])
    expect = request if negative else (max(request, w * 2) + 63) // 64 * 64
    if stride != expect:
        raise ValueError(f'requested stride {request}, expected {expect}, got {stride}')
    ref = reference(m, pat)
    with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp:
        out = Path(tmp)/'bars.raw'
        p = sp.run(V4L + ['-c', f'frame_rate={m["rate"]},exposure=1000,gain=0',
                         '--stream-mmap=8', '--stream-skip=6', f'--stream-count={n}',
                         '--verbose', '--stream-to=' + str(out)], text=True, check=True,
                   stdout=sp.PIPE, stderr=sp.STDOUT, timeout=12)
        dq = [line for line in p.stdout.splitlines() if 'cap dqbuf:' in line]
        seq = [int(re.search(r'seq:\s*(\d+)', s)[1]) for s in dq]
        ts = [float(re.search(r'ts:\s*([0-9.]+)', s)[1]) for s in dq]
        errors = sum('error,' in s for s in dq)
        data = np.memmap(out, dtype='<u2', mode='r').reshape(n, h, stride//2)
        bad = rows = cols = 0
        for frame in data:
            a = frame[:, :w] >> (16 - b)
            mask = a != ref
            bad += int(np.count_nonzero(mask))
            rows += int(mask.any(axis=1).sum())
            cols += int(mask.any(axis=0).sum())
        del data
    cadence = len(seq) >= n and bool(np.all(np.diff(seq) == 1))
    fps = (len(ts)-1)/(ts[-1]-ts[0]) if len(ts)>1 else 0
    passed = (not errors and cadence and abs(fps - m['rate']/1e6) < m['rate']*5e-9
              and (bad > 0 if negative else bad == 0))
    return dict(mode=m['mode'], axis='x' if pat == 5 else 'y', requested_stride=request, stride=stride,
                negative_control=negative, frames=n, pixels=w*h*n, mismatches=bad,
                bad_rows=rows, bad_columns=cols, dq_errors=errors, consecutive=cadence,
                fps=round(fps, 4), passed=passed)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('out', type=Path)
    ap.add_argument('--frames', type=int, default=8)
    ap.add_argument('--negative-control', action='store_true',
                    help='only for old builds without automatic pitch alignment')
    args = ap.parse_args()
    if args.out.exists() or not 2 <= args.frames <= 32:
        ap.error('need fresh output path and 2-32 frames')
    saved = PARAM.read_text().strip()
    results = []
    try:
        for pat in [5, 6]:
            pattern(pat)
            cases = [(m, ((m['width']*2+63)//64)*64, False) for m in MODES[:8]]
            cases.extend([(MODES[1], 7808, False), (MODES[8], 7744, False)])
            if args.negative_control:
                cases.append((MODES[1], 7712, True))
            else:
                cases.extend([(MODES[1], 0, False), (MODES[1], 7712, False),
                              (MODES[3], 0, False)])
            for m, stride, negative in cases:
                try:
                    row = check(m, pat, args.frames, stride, negative)
                except Exception as exc:
                    row = dict(mode=m['mode'], pattern=pat, stride=stride,
                               negative_control=negative, passed=False, error=str(exc))
                results.append(row)
                print(row, flush=True)
                args.out.write_text(json.dumps(results, indent=2) + '\n')
    finally:
        pattern(saved)
        sp.run(V4L + ['-c', 'preferred_stride=0,sensor_mode=0,bypass_mode=0',
                     '--set-fmt-video=width=3840,height=2160,pixelformat=RG10'], check=True)
    return int(any(not r['passed'] for r in results))


if __name__ == '__main__':
    raise SystemExit(main())
