#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Pair the two rate profiles by sensor timing. Verify RCE link selection."""
import argparse
import collections
import json
from pathlib import Path
import re


def read(directory, name):
    data = json.loads((directory / name / 'summary.json').read_text())
    rce = (directory / (name + '-rce.txt')).read_text()
    observed = [int(v) for v in re.findall(r'Physical rate:\s*(\d+) Kbps', rce)]
    if [m['mbps']*1000 for m in data] != observed:
        raise ValueError(f'RCE rate mismatch in {name}')
    results = collections.defaultdict(list)
    for m in data:
        if m['exit_code'] not in (0, 2) or m['buffers'] != m['requested_buffers']:
            raise ValueError(f'Unfinished run in {name}')
        if m['kind'] == 'full' and (m['target_microfps'], m['hmax'], m['min_vmax']) != (25000000,1320,2250):
            raise ValueError('Frame or line timing differs')
        key = (m['width'], m['height'], m['bits'], m['mbps'], m['exposure_us'],
               m['gain_tenths_db'], m['target_microfps'], m['hmax'], m['min_vmax'])
        results[key].append(m)
    return results


def aggregate(group):
    return {name: sum(row[name] for row in group) for name in
            ('buffers', 'error_buffers', 'sequence_gaps', 'large_intervals', 'wrong_size')}


def compare(directory):
    first, second = (read(directory, prefix + '-rates') for prefix in ('two', 'five'))
    if set(first) != set(second):
        raise ValueError('Unpaired experiments')
    for key in sorted(first, reverse=True):
        a, b = aggregate(first[key]), aggregate(second[key])
        if len(first[key]) != 2 or len(second[key]) != 2 or a['buffers'] != b['buffers']:
            raise ValueError('Unequal repetitions or counts')
        w, h, depth, rate, exposure, gain, fps, hmax, vmin = key
        yield dict(width=w, height=h, bits=depth, mbps=rate, dphy_clock_mhz=rate/2,
                   exposure_us=exposure, gain_tenths_db=gain, target_microfps=fps,
                   hmax=hmax, min_vmax=vmin, channel_6=a, channel_149=b)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    print(json.dumps(list(compare(parser.parse_args().directory)), indent=2))
