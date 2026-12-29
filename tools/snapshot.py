#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Save a clean RAW buffer and a quick-look RGB preview. No changes to raw values."""
import argparse
import json
from pathlib import Path
import subprocess

import cv2
import numpy as np

from bench import ROOT, capture_command, load_modes


def load_raw(path, mode):
    samples = np.fromfile(path, dtype='<u2').reshape(mode['height'], mode['width'])
    # VI T_R16 replicates high bits at the LSB end. Drop replicated bits.
    return (samples >> (16-mode['bits'])).astype(np.float32)


def row_noise(raw):
    """First differences of row means within a Bayer plane, in native DN."""
    return [float(np.std(np.diff(raw[y::2, x::2].mean(1))) / np.sqrt(2))
            for y in range(2) for x in range(2)]


def pair_offsets(raw, sigma=20):
    """Offset of every row pair, in the units of raw, from one frame.

    The sensor converts rows 2k and 2k+1 together, so interference adds one
    common offset to both rows across the full width. Take the step between
    consecutive pairs in each column tile. The median across tiles ignores
    scene edges that do not span half the width. Integrate the steps and
    drop slow trends, which belong to the scene.
    """
    h, w = raw.shape
    tile = w // 120 // 2 * 2 or 2
    a = raw[:, :w // tile * tile].reshape(h // 2, 2, -1, tile).mean((1, 3))
    step = np.median(np.diff(a, axis=0), axis=1)
    # A step far outside the ripple's spread is a full-width scene edge.
    step[abs(step) > 6 * np.median(abs(step))] = 0
    offset = np.cumsum(np.r_[0, step]).astype(np.float32)
    return offset - cv2.GaussianBlur(offset[:, None], (1, 6*sigma + 1), sigmaX=1,
                                     sigmaY=sigma, borderType=cv2.BORDER_REFLECT)[:, 0]


def suppress_rows(raw, strength):
    if not strength:
        return raw
    return raw - strength * np.repeat(pair_offsets(raw), 2)[:, None]


def preview(raw, bits, strength, wb, target_width):
    # Work in RAW10 units for both input depths.
    black = 50
    a = suppress_rows(raw / (1 << (bits-10)), strength)
    a = np.clip((a-black)*64, 0, 65535).astype(np.uint16)
    bgr = cv2.cvtColor(a, cv2.COLOR_BayerRGGB2BGR)
    if 0 < target_width < bgr.shape[1]:
        ratio = target_width / bgr.shape[1]
        bgr = cv2.resize(bgr, (target_width, round(bgr.shape[0]*ratio)),
                         interpolation=cv2.INTER_AREA)
    # Percentile-based neutral-world estimate. For colour-critical work
    # provide gains measured on a grey patch instead.
    sample = bgr[::4, ::4].astype(np.float32)
    levels = np.maximum(64, np.percentile(sample, 97, axis=(0, 1)))
    scale = np.clip(levels[1] / levels, 0.45, 3.5) if wb is None else np.array(wb[::-1])
    white = max(1024, np.percentile(sample * scale, 99.9))
    rgb = np.clip(bgr.astype(np.float32) * (scale / white).astype(np.float32), 0, 1)
    rgb = np.where(rgb <= 0.0031308, 12.92*rgb, 1.055*rgb**(1/2.4) - 0.055)
    return np.rint(255*rgb).astype(np.uint8), scale[::-1].tolist()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('out', type=Path, help='new output prefix, without suffix')
    ap.add_argument('--device', default='/dev/video0')
    ap.add_argument('--mode', type=int, default=0)
    ap.add_argument('--fps', type=float, default=30)
    ap.add_argument('--gain', type=int, default=279)
    ap.add_argument('--exposure', type=int, default=30000)
    ap.add_argument('--input', type=Path, help='convert an existing tightly packed VI dump')
    ap.add_argument('--width', type=int, default=0)
    ap.add_argument('--row-strength', type=float, default=0., help='optional preview only [0,1]')
    ap.add_argument('--wb', nargs=3, type=float, metavar=('R', 'G', 'B'))
    args = ap.parse_args()
    modes = load_modes(args.device)
    if not 0 <= args.mode < len(modes) or not 0 <= args.row_strength <= 1:
        ap.error('Invalid mode or correction strength')
    mode = modes[args.mode]
    out = args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    raw = args.input or out.with_suffix('.raw')
    png = out.with_suffix('.png')
    log = out.with_suffix('.json')
    if png.exists() or log.exists() or (not args.input and raw.exists()):
        ap.error('Output exists. Use a fresh prefix.')
    info = dict(mode=mode, input=raw.name, row_strength=args.row_strength)
    if not args.input:
        rate = round(args.fps*1e6)
        if (not 1000000 <= rate <= mode['rate'] or args.gain % 3
                or not 0 <= args.gain <= 720 or not 0 < args.exposure < 1e12 / rate):
            ap.error('Invalid frame rate, gain or exposure')
        command = capture_command(mode, args.device, rate, args.exposure, args.gain, 12)
        p = subprocess.run([*command, str(raw)], stdout=subprocess.PIPE, text=True,
                           timeout=10+12/args.fps)
        # capture.c writes only a complete error-free final frame.
        if p.returncode not in (0, 2) or not raw.exists():
            raise SystemExit('No valid final buffer. No preview generated.')
        info.update(exposure_us=args.exposure, gain_tenths_db=args.gain, target_fps=args.fps,
                    earlier_buffer_error=(p.returncode == 2))
    a = load_raw(raw, mode)
    image, wb = preview(a, mode['bits'], args.row_strength, args.wb, args.width)
    info.update(wb_rgb=wb, row_dn_rggb=row_noise(a),
                clipped_fraction=float(np.mean(a == (1 << mode['bits'])-1)))
    if not cv2.imwrite(str(png), image):
        raise SystemExit('Could not save PNG')
    log.write_text(json.dumps(info, indent=2) + '\n')
    print(png, info)


if __name__ == '__main__':
    main()
