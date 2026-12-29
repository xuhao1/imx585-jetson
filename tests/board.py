#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exclusive camera tests. Requires sudo for the sensor pattern parameter."""
import argparse
import csv
import io
import json
from pathlib import Path
import statistics
import subprocess as sp
import sys
import tempfile
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from bench import capture_command, analyze, load_modes
from snapshot import load_raw, row_noise

MODES = load_modes()
PATTERN = Path('/sys/module/nv_imx585/parameters/pattern')
HCG = PATTERN.with_name('auto_hcg')


def write_param(path, value):
    sp.run(['sudo', '-n', 'tee', str(path)], input=f'{value}\n', text=True,
           check=True, stdout=sp.DEVNULL)


def grab(i, fps, us, gain, n=12):
    m = MODES[i]
    with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp:
        path = Path(tmp) / 'frame.raw'
        rate = int(fps*1e6) if fps else m['rate']
        cmd = capture_command(m, '/dev/video0', rate, us, gain, n)
        p = sp.run(cmd + [str(path)], timeout=8, text=True, stdout=sp.PIPE, check=True)
        rows = [{k: int(v) for k, v in r.items()} for r in csv.DictReader(io.StringIO(p.stdout))]
        stride = (m['width'] * 2 + 63)//64 * 64
        stats = analyze(rows, n, rate, stride * m['height'])
        if not stats['passed']:
            raise RuntimeError(stats)
        return load_raw(path, m)


def live_rate():
    # Open once, change frame duration on the live sensor and verify both
    # plateaux plus the return to the original rate from measured timestamps.
    cmd = capture_command(MODES[0], '/dev/video0', 30000000, 10000, 279, 192)
    with tempfile.TemporaryFile(mode='w+t') as log:
        p = sp.Popen(cmd, stdout=log)
        try:
            for rate in [60000000, 30000000]:
                time.sleep(1.2)
                if p.poll() is not None:
                    raise RuntimeError('Stream ended before live control')
                sp.run(['v4l2-ctl', '-d', '/dev/video0', '-c', f'frame_rate={rate}'],
                       check=True, timeout=3)
            if p.wait(timeout=8):
                raise RuntimeError('Bad buffers during frame-rate change')
        finally:
            if p.poll() is None:
                p.terminate()
                p.wait(timeout=5)
        log.seek(0)
        rows = list(csv.DictReader(log))
    seq = np.array([int(r['seq']) for r in rows])
    delta = np.diff([int(r['ts_us']) for r in rows])
    freq = [1e6 / np.median(a) for a in (delta[:15], delta[55:75], delta[-15:])]
    return dict(measured_fps=freq, count=len(seq),
                passed=bool(len(seq) == 192 and np.all(np.diff(seq) == 1)
                            and np.allclose(freq, [30, 60, 30], rtol=.002)))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('output', type=Path)
    path = ap.parse_args().output
    if path.exists():
        ap.error('choose a new output file')
    saved = {p: p.read_text().strip() for p in (PATTERN, HCG)}
    results = []

    def record(name, operation):
        try:
            item = dict(test=name, **operation())
        except Exception as exc:
            item = dict(test=name, passed=False, error=str(exc))
        results.append(item)
        path.write_text(json.dumps(results, indent=2)+'\n')
        print(item, flush=True)

    def uniform(i, pat):
        a = grab(i, None, 1000, 0)
        expected = 0 if pat == 1 else (1 << MODES[i]['bits']) - 1
        wrong = int((a != expected).sum())
        return dict(expected=expected, pixels=a.size, min=int(a.min()), max=int(a.max()),
                    bad_pixels=wrong, passed=wrong == 0)

    def contrast(kind):
        if kind == 'exposure':
            inputs = [(3000, 279), (10000, 279), (30000, 279)]
        else:
            inputs = [(10000, 255), (10000, 315), (10000, 375)]
        values = [float(grab(0, 30, e, g).mean()) for e, g in inputs]
        return dict(settings=inputs, mean_dn=values, passed=values[0] < values[1] < values[2])

    def hcg():
        values = []
        for flag in (0, 1):
            write_param(HCG, flag)
            rows = [float(np.mean(row_noise(grab(1, 30, 30000, 279)))) for _ in range(3)]
            values.append(statistics.median(rows))
        return dict(lcg_dn=values[0], hcg_dn=values[1], passed=values[1] < values[0])

    try:
        write_param(HCG, 1)
        for pat, ids in [(2, range(len(MODES))), (1, [0, 1, 2, 3, 7])]:
            write_param(PATTERN, pat)
            for i in ids:
                record(f'pattern{pat}-mode{i}', lambda: uniform(i, pat))
        write_param(PATTERN, 0)
        record('exposure', lambda: contrast('exposure'))
        record('gain', lambda: contrast('gain'))
        record('row-noise', hcg)
        record('live-30-60-30', live_rate)
        time.sleep(7)
        record('idle-reopen', lambda: dict(passed=bool(grab(0, 30, 10000, 279).std() > 0)))
    finally:
        for p, value in saved.items():
            write_param(p, value)
    return int(any(not r['passed'] for r in results))


if __name__ == '__main__':
    raise SystemExit(main())
