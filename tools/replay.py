#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Independently replay a board runs directory or compressed CSV archive."""
import argparse
import csv
import io
import json
from pathlib import Path
import tarfile

from bench import analyze


def check(name, records, reader):
    total = errors = 0
    for item in records:
        filename = name + '/' + item['test'] + '.csv'
        rows = [{k: int(v) for k, v in row.items()}
                for row in csv.DictReader(io.StringIO(reader(filename)))]
        result = analyze(rows, item['requested_buffers'], item['target_microfps'],
                         item['height'] * item['stride'])
        result['passed'] &= item['exit_code'] == 0
        for key, value in result.items():
            if value != item[key]:
                raise ValueError(f'{filename} {key}: {value} != {item[key]}')
        total += len(rows)
        errors += result['error_buffers']
    print(f'{name}: {len(records)} runs, {total} buffers, {errors} errors, summaries match')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('input', type=Path)
    arg = ap.parse_args()
    if arg.input.is_dir():
        files = sorted(arg.input.glob('*/summary.json'))
        if not files:
            ap.error('No test summaries')
        for path in files:
            check(path.parent.name, json.loads(path.read_text()),
                  lambda name: (arg.input / name).read_text())
    else:
        with tarfile.open(arg.input) as archive:
            files = sorted(n for n in archive.getnames() if n.endswith('/summary.json'))
            if not files:
                ap.error('No test summaries')
            # Read data without extracting archive members to disk.
            def read(name):
                return archive.extractfile(name).read().decode()
            for path in files:
                check(path.rsplit('/', 1)[0], json.loads(read(path)), read)


if __name__ == '__main__':
    main()
