#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Install the driver on a DAMIAO DM-ORIN NX V2.X carrier with R39.2.

This carrier has its own device tree, so Jetson-IO does not know it. Other
boards use `make install`, see README.md.

Layouts: csi1 is the validated single camera. csi1-2lane runs the same camera
with two lanes. dual adds a second module on CIS0 and has not been tested.
"""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BOOT = Path('/boot/dm-orin')
CONF = Path('/boot/extlinux/extlinux.conf')
ORIGINAL = BOOT / 'imx585-original.conf'
BASE = BOOT / 'tegra234-dm-orin-nx-v2-p3767-0000-r39.2.1.dtb'
PREVIOUS = BOOT / 'tegra234-p3767-camera-p3768-imx477-A-dm-1080p30.dtbo'
OVERLAY = BOOT / 'imx585-dm-csi1.dtbo'
# CIS number: clock ID, reset GPIO, NVCSI port
CIS = {0: (36, 62, 1), 1: (37, 160, 2)}
# Layout: built overlay, installed overlay and (CIS number, lanes) of each camera
# in VI port order
LAYOUTS = {'csi1': ('imx585-cam1-4lane.dtbo', OVERLAY, [(1, 4)]),
           'csi1-2lane': ('imx585-cam1-2lane.dtbo', BOOT / 'imx585-dm-csi1-2lane.dtbo', [(1, 2)]),
           'dual': ('imx585-dual.dtbo', BOOT / 'imx585-dm-dual.dtbo', [(0, 2), (1, 2)])}
KERNEL = os.uname().release
MODULE = Path('/lib/modules') / KERNEL / 'updates/dm-orin/nv_imx585.ko'


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
        os.fchmod(f.fileno(), 0o644)
        os.fsync(f.fileno())
    os.replace(f.name, path)


def menu(original, overlay=OVERLAY):
    require(re.findall(r'(?m)^LABEL (\S+)', original) == ['dm-board'],
            'Unknown boot menu, refusing to change it')
    require(original.count(f'FDT {BASE}\n') == 1 and
            original.count(f'OVERLAYS {PREVIOUS}\n') == 1 and
            original.count('DEFAULT dm-board\n') == 1, 'Unexpected board configuration')
    prefix, entry = original.split('\nLABEL dm-board\n')
    custom = re.sub(r'(?m)^\s*MENU LABEL .*$', '      MENU LABEL DAMIAO CIS1 IMX585', entry)
    custom = custom.replace(str(PREVIOUS), str(overlay))
    return (prefix.replace('DEFAULT dm-board', 'DEFAULT imx585-csi1') +
            '\nLABEL imx585-csi1\n' + custom + '\nLABEL dm-board\n' + entry)


def validate(layout):
    require(hashlib.sha256(BASE.read_bytes()).hexdigest() ==
            'd08b263898325d4c8035367fcf593df4cfd9192b6dda8d413dadde35e605c103',
            'Unexpected base DTB')
    build = ROOT / 'build'
    ko = build / MODULE.name
    source, _, cameras = LAYOUTS[layout]
    dt = build / source
    require(subprocess.check_output(['modinfo', '-F', 'vermagic', ko], text=True)
            .split()[0] == KERNEL, 'The module was built for another kernel, run make clean and make')
    with tempfile.TemporaryDirectory() as tmp:
        merged = Path(tmp) / 'merged.dtb'
        subprocess.run(['fdtoverlay', '-i', BASE, '-o', merged, dt], check=True)
        def cells(node, prop):
            out = subprocess.check_output(['fdtget', '-t', 'u', merged, node, prop])
            return [int(v) for v in out.split()]
        require(cells('/tegra-capture-vi', 'num-channels') == [len(cameras)], 'Bad channel count')
        for i, (cis, lanes) in enumerate(cameras):
            clock, reset, port = CIS[cis]
            sensor = f'/bus@0/cam_i2cmux/i2c@{cis}/imx585@1a'
            vi = f'/tegra-capture-vi/ports/port@{i}/endpoint'
            require(cells(sensor, 'clocks') == cells('/bpmp', 'phandle') + [clock] and
                    cells(sensor, 'reset-gpios') ==
                    cells('/bus@0/gpio@2200000', 'phandle') + [reset, 1] and
                    cells(sensor + '/ports/port@0/endpoint', 'bus-width') == [lanes] and
                    cells(vi, 'port-index') == [port] and cells(vi, 'bus-width') == [lanes],
                    f'Bad clock, reset or port mapping on CIS{cis}')
    return dt.read_bytes(), ko.read_bytes()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action', choices=['check', 'stage', 'install', 'rollback'])
    ap.add_argument('--layout', choices=LAYOUTS, default='csi1')
    args = ap.parse_args()
    action, overlay = args.action, LAYOUTS[args.layout][1]
    require(re.fullmatch(r'6\.8\.12-\d+-tegra', KERNEL), 'Needs Jetson Linux R39.2')
    original = (ORIGINAL if ORIGINAL.exists() else CONF).read_text()
    new = menu(original, overlay)
    known = [original, *(menu(original, o) for _, o, _ in LAYOUTS.values())]
    require(CONF.read_text() in known, 'Boot menu edited manually, stopping')
    if action != 'rollback':
        dt, ko = validate(args.layout)
    if action == 'check':
        print('DT merge, kernel release and boot menu OK')
        return
    require(os.geteuid() == 0, 'Use sudo')
    if action == 'rollback':
        require(ORIGINAL.exists(), 'Original menu missing')
        atomic(CONF, original.encode())
    else:
        if not ORIGINAL.exists():
            require(not MODULE.exists() and not OVERLAY.exists(), 'Existing installation')
            atomic(ORIGINAL, original.encode())
        atomic(overlay, dt)
        if action == 'install':
            MODULE.parent.mkdir(exist_ok=True)
            atomic(MODULE, ko)
            subprocess.run(['depmod', '-a', KERNEL], check=True)
        atomic(CONF, new.encode())
    os.sync()
    print('Boot menu saved. Reboot to activate. Fallback label: dm-board')


if __name__ == '__main__':
    main()
