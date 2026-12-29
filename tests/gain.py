#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Step the gain across the conversion-gain switch on a running stream and count
frames that flash. Needs a static scene that is neither black nor clipped."""
import argparse
from pathlib import Path
import random
import shutil
import subprocess as sp
import tempfile
import time

import numpy as np

from geometry import MODES, V4L


def levels(mode, fps, us, low, high, steps):
    """Mean level of every frame above black, in native DN."""
    m = MODES[mode]
    w, h = m['width'], m['height']
    pitch = (w * 2 + 63) // 64 * 64
    sp.run(V4L + ['-c', f'sensor_mode={mode},bypass_mode=0,override_enable=1,preferred_stride=0',
                  f'--set-fmt-video=width={w},height={h},pixelformat=RG{m["bits"]}'], check=True)
    count = int(fps * (steps * .1 + 1))
    if count * h * pitch > shutil.disk_usage('/dev/shm').free // 3:
        raise SystemExit(f'{count} frames do not fit in memory, use fewer steps')
    with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp:
        path = Path(tmp) / 'f.raw'
        p = sp.Popen(V4L + ['-c', f'frame_rate={round(fps*1e6)},exposure={us},gain={low}',
                            '--stream-mmap=8', '--stream-skip=20', f'--stream-count={count}',
                            f'--stream-to={path}'], stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        time.sleep(.5 + 20 / fps)
        for i in range(steps):
            sp.run(V4L + ['-c', f'gain={low if i % 2 else high}'], check=True)
            time.sleep(.08 + random.random() / fps)
        p.wait(timeout=20)
        a = np.memmap(path, '<u2', mode='r').reshape(-1, h, pitch // 2)
        a = a[:, h//5:h*4//5:5, w//5:w*4//5:5] >> (16 - m['bits'])
        return a.astype(np.float32).mean((1, 2)) - 50 * (1 << (m['bits'] - 10))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--mode', type=int, default=3)
    ap.add_argument('--fps', type=float, default=60)
    ap.add_argument('--exposure', type=int, default=15000)
    ap.add_argument('--steps', type=int, default=40)
    args = ap.parse_args()
    y = levels(args.mode, args.fps, args.exposure, 252, 255, args.steps)
    mid = np.median(y)
    if mid < 10 << (MODES[args.mode]['bits'] - 10):
        raise SystemExit(f'Scene too dark for this test, median {mid:.1f} DN')
    # A mistimed switch is off by 5.8x. Stay clear of the row interference.
    odd = y[(y > 4 * mid) | (y < mid / 4)]
    print(f'{len(y)} frames, {args.steps} switches, median {mid:.1f} DN, {len(odd)} flashes',
          np.round(odd, 1).tolist())
    return int(len(odd) > args.steps // 20)


if __name__ == '__main__':
    raise SystemExit(main())
