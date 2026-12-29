#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Separate stride effects from row offsets on a fixed, dim scene."""
import argparse
import json
from pathlib import Path
import re
import subprocess as sp
import tempfile

import numpy as np

from geometry import V4L, PARAM, pattern, reference, MODES

HCG = PARAM.with_name('auto_hcg')


def frames(mode, pitch, fps, us, gain, count):
    sp.run(V4L + ['-c', f'sensor_mode={mode},bypass_mode=0,override_enable=1,'
                  f'preferred_stride={pitch}', '--set-fmt-video=width=3856,height=2180,'
                  'pixelformat=RG10'], check=True)
    fmt = sp.check_output(V4L + ['--get-fmt-video'], text=True)
    actual = int(re.search(r'Bytes per Line\s*:\s*(\d+)', fmt)[1])
    with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp:
        path = Path(tmp) / 'frames.raw'
        p = sp.run(V4L + ['-c', f'frame_rate={fps},exposure={us},gain={gain}',
                         '--verbose', '--stream-mmap=8', '--stream-skip=10',
                         f'--stream-count={count}', '--stream-to=' + str(path)],
                   stdout=sp.PIPE, stderr=sp.STDOUT, text=True, timeout=10, check=True)
        seq = [int(v) for v in re.findall(r'cap dqbuf:.*?seq:\s*(\d+)', p.stdout)]
        if len(seq) < count or '(error,' in p.stdout or not np.all(np.diff(seq) == 1):
            raise RuntimeError('Bad buffer or sequence in scene sample')
        return np.memmap(path, dtype='<u2', mode='r').reshape(count, 2180, actual//2)[:, :, :3856], actual


def describe(stack):
    # Each same-colour difference has equal Bayer phase. Ignore both edges
    # for the noise metric, so tail padding cannot contribute.
    a = stack[:, :, 64:-64:4].astype(np.float32) / 64
    left, right = np.split(a, 2, axis=2)
    dl = np.diff(left[:, ::2, :].mean(2), axis=1)
    dr = np.diff(right[:, ::2, :].mean(2), axis=1)
    d = (dl + dr)/2
    return dict(
        row_difference_dn=float(np.median(d.std(axis=1))/np.sqrt(2)),
        left_right_r=float(np.median([np.corrcoef(l, r)[0, 1] for l, r in zip(dl, dr)])),
        temporal_r=float(np.median([np.corrcoef(a, b)[0, 1] for a, b in zip(d, d[1:])])),
        identical_neighbor_rows=int(np.all(stack[:, 2:, :] == stack[:, :-2, :], axis=2).sum()),
        zero_tails=int(np.all(stack[:, :, -16:] == 0, axis=2).sum()),
        mean_dn=float(a.mean()))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('output', type=Path)
    args = ap.parse_args()
    if args.output.exists():
        ap.error('Output exists')
    saved = {p: p.read_text().strip() for p in (HCG, PARAM)}
    records = []
    try:
        pattern(5)
        ref = reference(MODES[1], 5)
        for pitch in [7712, 7744, 7808]:
            bars, actual_stride = frames(1, pitch, 90163934, 1000, 0, 2)
            actual = bars[-1] >> 6
            entry = dict(pattern='X', requested_stride=pitch, stride=actual_stride)
            for k in range(2):
                a, b = actual[k::2, 32:-32], ref[k::2]
                entry[f'parity{k}_mismatch'] = {
                    str(offset): int((a != b[:, 32+offset:3856-32+offset]).sum())
                    for offset in [-16, 0, 16]}
            print(entry, flush=True)
            records.append(entry)
        pattern(0)
        for i, fps, us in [(1, 30000000, 30000), (8, 30000000, 30000), (1, 90163934, 9981)]:
            for pitch in [7712, 7744, 7808]:
                for hcg in [0, 1]:
                    sp.run(['sudo', '-n', 'tee', str(HCG)], input=str(hcg), text=True,
                           stdout=sp.DEVNULL, check=True)
                    record = dict(mode=i, fps=fps/1e6, exposure=us, gain=279, stride=pitch,
                                  auto_hcg=hcg, frames=8)
                    stack, actual_stride = frames(i, pitch, fps, us, 279, 8)
                    record.update(requested_stride=pitch, stride=actual_stride)
                    record.update(describe(stack))
                    del stack
                    print(record, flush=True)
                    records.append(record)
                    args.output.write_text(json.dumps(records, indent=2)+'\n')
    finally:
        for p, value in saved.items():
            sp.run(['sudo', '-n', 'tee', str(p)], input=value, text=True,
                   stdout=sp.DEVNULL, check=True)
        sp.run(V4L + ['-c', 'preferred_stride=0,sensor_mode=0,bypass_mode=0',
                     '--set-fmt-video=width=3840,height=2160,pixelformat=RG10'], check=True)
        sp.run(V4L + ['-c', 'frame_rate=30000000,exposure=30000,gain=279'], check=True)


if __name__ == '__main__':
    main()
