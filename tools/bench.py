#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Benchmark useful V4L2 buffers. Save every timestamp, including error buffers."""
import argparse
import csv
import io
import json
import math
from pathlib import Path
import re
import statistics
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
ERROR = 0x40


def percentile(values, q):
    return sorted(values)[math.ceil(len(values) * q) - 1] if values else None


def analyze(rows, expected, rate, size):
    errors = gaps = short = stalls = backwards = 0
    intervals, valid = [], []
    for i, row in enumerate(rows):
        if i:
            prev = rows[i - 1]
            gap = (row['seq'] - prev['seq'] - 1) & 0xffffffff
            gaps += gap
            dt = row['ts_us'] - prev['ts_us']
            backwards += int(dt <= 0)
            stalls += int(dt > 1.5e12 / rate)
            intervals.append(dt)
        errors += int(bool(row['flags'] & ERROR))
        short += int(row['bytes'] != size)
        if not (row['flags'] & ERROR) and row['bytes'] == size:
            valid.append(row)
    duration = (rows[-1]['ts_us'] - rows[0]['ts_us']) / 1e6 if rows else 0
    dq = (rows[-1]['dq_us'] - rows[0]['dq_us']) / 1e6 if rows else 0
    fps = (len(rows) - 1) / duration if duration > 0 else 0
    good_fps = fps * len(valid) / len(rows) if rows else 0
    ok = (len(rows) == expected and not (errors or gaps or short or stalls or backwards)
          and abs(fps - rate/1e6) < .005 * rate / 1e6)
    return dict(requested_buffers=expected, buffers=len(rows), good=len(valid),
                error_buffers=errors, sequence_gaps=gaps, wrong_size=short,
                large_intervals=stalls, nonmonotonic=backwards, span_s=duration,
                first_ms=rows[0]['dq_us']/1000 if rows else None,
                fps=round(fps, 5), useful_fps=round(good_fps, 5),
                dequeue_fps=round((len(rows)-1)/dq, 5) if dq > 0 else 0,
                median_us=statistics.median(intervals) if intervals else None,
                p99_us=percentile(intervals, .99), max_us=max(intervals, default=None),
                passed=ok)


def load_modes(device='/dev/video0'):
    """Mode table of this camera. The device tree endpoint tells its lane count."""
    name = 'modes.json'
    try:
        label = (Path('/sys/class/video4linux') / Path(device).name / 'name').read_text()
        i2c = re.search(r'imx585 (\S+)', label)[1]
        width = Path('/sys/bus/i2c/devices', i2c, 'of_node/ports/port@0/endpoint/bus-width')
        if int.from_bytes(width.read_bytes(), 'big') == 2:
            name = 'modes-2lane.json'
    except (OSError, TypeError):
        pass    # no camera, for example on a build host
    return json.loads((ROOT / 'build' / name).read_text())


def capture_command(m, device, rate, exposure, gain, count):
    return [str(ROOT / 'build/capture'), device, *map(str, (
        m['mode'], m['width'], m['height'], m['bits'], rate, exposure, gain, count))]


def run(m, args, index):
    rate = round(args.fps*1e6) if args.fps else m['rate']
    if rate > m['rate'] or rate < 1000000:
        raise ValueError(f"requested FPS outside mode {m['mode']} bounds")
    count = max(3, math.ceil(args.seconds*rate/1e6) + 1)
    exp = args.exposure or min(10000, int(0.90e12/rate))
    name = f"{index:03}-mode{m['mode']}"
    cmd = capture_command(m, args.device, rate, exp, args.gain, count)
    start = time.monotonic()
    p = subprocess.run(['timeout', '-k', '5', str(args.seconds + 10), *cmd],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    elapsed = time.monotonic() - start
    (args.out / (name + '.csv')).write_text(p.stdout)
    rows = [{k: int(v) for k, v in r.items()} for r in csv.DictReader(io.StringIO(p.stdout))]
    stride = (m['width']*2+63)//64*64
    result = analyze(rows, count, rate, stride*m['height'])
    result.update(m, test=name, target_microfps=rate, exposure_us=exp,
                  gain_tenths_db=args.gain, stride=stride, elapsed_s=round(elapsed, 3),
                  exit_code=p.returncode, stderr=p.stderr[:500])
    result['passed'] &= p.returncode == 0
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--device', default='/dev/video0')
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--seconds', type=float, default=10)
    ap.add_argument('--repeat', type=int, default=1)
    ap.add_argument('--fps', type=float, help='default is maximum for each mode')
    ap.add_argument('--exposure', type=int, help='microseconds')
    ap.add_argument('--gain', type=int, default=330, help='tenths of a dB, multiple of 3')
    ap.add_argument('--modes', nargs='+', type=int)
    args = ap.parse_args()
    modes = load_modes(args.device)
    ids = args.modes or list(range(len(modes)))
    if (min(ids) < 0 or max(ids) >= len(modes) or args.repeat < 1 or args.seconds <= 0
            or not 0 <= args.gain <= 720 or args.gain % 3):
        ap.error('Invalid mode, duration, repetition or gain')
    args.out.mkdir(parents=True, exist_ok=False)
    results = []
    for i, mode in enumerate(ids * args.repeat):
        r = run(modes[mode], args, i)
        results.append(r)
        print(r['test'], 'PASS' if r['passed'] else 'FAIL', r['good'], '/',
              r['buffers'], 'good at', r['useful_fps'], 'fps, max interval',
              r['max_us'], 'us', r['stderr'], flush=True)
        (args.out / 'summary.json').write_text(json.dumps(results, indent=2) + '\n')
    return int(not all(r['passed'] for r in results))


if __name__ == '__main__':
    raise SystemExit(main())
