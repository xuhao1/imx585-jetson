#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""A preferred_stride left over from another mode must not shift odd rows."""
from pathlib import Path
import re
import subprocess as sp
import tempfile

import numpy as np

from geometry import MODES, V4L, pattern, reference


def fmt(mode):
    m = MODES[mode]
    return f'--set-fmt-video=width={m["width"]},height={m["height"]},pixelformat=RG{m["bits"]}'


def select(mode, stride):
    return ['-c', f'sensor_mode={mode},bypass_mode=0,override_enable=1,preferred_stride={stride}',
            fmt(mode)]


def check(name, commands, mode):
    m = MODES[mode]
    for c in commands:
        sp.run(V4L + c, check=True)
    info = sp.check_output(V4L + ['--get-fmt-video'], text=True)
    stride = int(re.search(r'Bytes per Line\s*:\s*(\d+)', info)[1])
    with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp:
        out = Path(tmp) / 'f.raw'
        sp.run(V4L + ['-c', 'frame_rate=30000000,exposure=1000,gain=0', '--stream-mmap=4',
                      '--stream-skip=6', '--stream-count=1', f'--stream-to={out}'],
               stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=10)
        data = np.fromfile(out, '<u2') if out.exists() else np.empty(0, '<u2')
    bad = -1
    if data.size:
        a = data.reshape(m['height'], stride // 2)[:, :m['width']] >> (16 - m['bits'])
        bad = int((a != reference(m, 5)).sum())
    passed = bad == 0
    print('PASS' if passed else 'FAIL', name, 'stride', stride,
          f'{bad} wrong pixels' if data.size else 'no frame')
    return passed


def main():
    try:
        pattern(5)
        results = [check(f'stale 7680, mode {i}', [select(0, 7680), select(i, 7680)], i)
                   for i in (1, 2, 8)]
        results += [
            check('stale 3904, mode 1', [select(3, 3904), ['-c', 'sensor_mode=1', fmt(1)]], 1),
            check('explicit 7808, mode 1', [select(1, 7808)], 1),
            check('default, mode 1', [select(1, 0)], 1)]
    finally:
        pattern(0)
        sp.run(V4L + select(0, 0), check=True)
    return int(not all(results))


if __name__ == '__main__':
    raise SystemExit(main())
