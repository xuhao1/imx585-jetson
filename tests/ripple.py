#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Measure row stripes to compare camera power supplies. Default: stripe level per
mode and conversion gain. --scan: step the sensor line period and fit the
interference frequency."""
import argparse
import json
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import threading
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from bench import load_modes  # noqa: E402
MODES = load_modes()
PARAMS = Path('/sys/module/nv_imx585/parameters')
V4L = ['v4l2-ctl', '-d', '/dev/video0']


def param(name, value):
    sp.run(['sudo', '-n', 'tee', str(PARAMS / name)], input=str(value), text=True,
           stdout=sp.DEVNULL, check=True)


def poke(reg, value, size=1):
    data = [hex(value >> 8 * i & 255) for i in range(size)]
    name = Path('/sys/class/video4linux/video0/name').read_text()
    bus = re.search(r'imx585 (\d+)-', name)[1]
    sp.run(['sudo', '-n', 'i2ctransfer', '-f', '-y', bus, f'w{2+size}@0x1a',
            hex(reg >> 8), hex(reg & 255), *data], check=True)


def retime(hmax, us):
    """Restart the running sensor with another line period, 30 fps kept."""
    vmax = round(74.25e6 / hmax / 30 / 2) * 2
    poke(0x3002, 1)
    time.sleep(.036)
    poke(0x3000, 1)
    poke(0x302c, hmax, 2)
    poke(0x3028, vmax, 3)
    poke(0x3050, vmax - max(4, round(us * 74.25 / hmax / 2) * 2), 3)
    poke(0x3000, 0)
    time.sleep(.032)
    poke(0x3002, 0)


def offsets(mode, us, gain, frames=5, hmax=None):
    """Row-pair offsets in RAW10 DN. Scene and fixed pattern are removed."""
    m = MODES[mode]
    w, h, bits = m['width'], m['height'], m['bits']
    sp.run(V4L + ['-c', f'sensor_mode={mode},bypass_mode=0,override_enable=1,preferred_stride=0',
                  f'--set-fmt-video=width={w},height={h},pixelformat=RG{bits}'], check=True)
    info = sp.check_output(V4L + ['--get-fmt-video'], text=True)
    pitch = int(re.search(r'Bytes per Line\s*:\s*(\d+)', info)[1])
    with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp:
        path = Path(tmp) / 'f.raw'
        t = threading.Timer(.05, retime, (hmax, us)) if hmax else None
        if t:
            t.start()
        p = sp.run(V4L + ['-c', f'frame_rate=30000000,exposure={us},gain={gain}', '--verbose',
                          '--stream-mmap=8', f'--stream-skip={16 if hmax else 8}',
                          f'--stream-count={frames}', f'--stream-to={path}'],
                   stdout=sp.PIPE, stderr=sp.STDOUT, text=True, check=True, timeout=12)
        if t:
            t.join()
        a = np.fromfile(path, '<u2').reshape(-1, h, pitch // 2)[:, :, :w] >> (16 - bits)
    r = a.reshape(len(a), h // 2, -1).mean(2) / (1 << (bits - 10))
    return (r - r.mean(0)) * (len(r) / (len(r) - 1))**.5, len(re.findall(r'\(error', p.stdout))


def stripe(r):
    return float(np.diff(r, axis=1).std() / 2**.5)


def scan(mode, us, gain, periods):
    out = []
    for h in periods:
        r, _ = offsets(mode, us, gain, 4, h)
        lag = float(np.mean([np.corrcoef(x[:-1], x[1:])[0, 1] for x in r]))
        out.append((h, stripe(r), lag))
        print('HMAX %d stripe %.2f DN, adjacent correlation %+.2f' % out[-1], flush=True)
    h, _, lag = np.array(out).T
    best = (-1, 0)
    for f in np.arange(100, 900, .5):
        a = np.c_[np.cos(2 * np.pi * f * 2 * h / 74.25e3), np.ones_like(h)]
        c = np.linalg.lstsq(a, lag, rcond=None)[0]
        if c[0] > 0:
            best = max(best, (1 - ((lag - a @ c)**2).sum() / ((lag - lag.mean())**2).sum(), f))
    print('best fit %.1f kHz, R2 %.2f' % best[::-1])
    return dict(points=out, khz=best[1], r2=best[0])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('output', type=Path)
    ap.add_argument('--modes', type=int, nargs='+', default=[0, 8, 11])
    ap.add_argument('--exposure', type=int, default=10000)
    ap.add_argument('--gain', type=int, default=279)
    ap.add_argument('--scan', action='store_true', help='first mode only, about 1 minute')
    args = ap.parse_args()
    if args.output.exists():
        ap.error('Output exists')
    if args.scan:
        fast = MODES[args.modes[0]]['hmax']
        result = scan(args.modes[0], args.exposure, args.gain, range(fast, fast + 340, 14))
    else:
        result, saved = [], (PARAMS / 'auto_hcg').read_text().strip()
        try:
            for mode in args.modes:
                for hcg in (0, 1):
                    param('auto_hcg', hcg)
                    runs = [offsets(mode, args.exposure, args.gain) for _ in range(3)]
                    result.append(dict(mode=mode, exposure=args.exposure, gain=args.gain, hcg=hcg,
                                       stripe_dn=[round(stripe(r), 3) for r, _ in runs],
                                       bad_buffers=sum(e for _, e in runs)))
                    print(result[-1], flush=True)
        finally:
            param('auto_hcg', saved)
    args.output.write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    main()
