#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Generate matching Tegra DT, driver descriptors and benchmark inputs."""
from dataclasses import asdict, dataclass
from pathlib import Path
import json
import zlib

CLOCK = 74_250_000
# lane Mb/s -> DATARATE_SEL
LINK = {2376: 0, 2079: 1, 1782: 2, 1440: 3, 1188: 4, 891: 5, 720: 6, 594: 7}
FULL = (3856, 2180)
BIN = (1928, 1090)
# CIS0 only has two lanes. Its pairs are crossed on the board like on P3768.
PORTS = {'cis0': dict(sinterface='serial_b', polarity=6),
         'cis1': dict(sinterface='serial_c', polarity=0)}


@dataclass(frozen=True)
class Mode:
    width: int
    height: int
    bits: int
    mbps: int
    hmax: int
    lanes: int = 4
    # Line period with the least row stripes, 0 where not measured. Chosen over
    # 1, 10 and 30 ms exposure in both conversion gains, because the
    # interference frequency moves with all of them. See NOISE.md.
    quiet: int = 0

    @property
    def kind(self):
        return {FULL: 'full', BIN: 'bin'}.get((self.width, self.height), 'roi')

    @property
    def vmax(self):
        return 2250 if self.kind != 'roi' else self.height + 70

    @property
    def max_rate(self):
        return CLOCK * 1_000_000 // (self.hmax * self.vmax)

    @property
    def pixel_clock(self):
        return self.mbps * self.lanes * 1_000_000 // self.bits

    @property
    def x(self):
        return (3856 - self.width) // 2 if self.kind == 'roi' else 0

    @property
    def y(self):
        return ((2180 - self.height) // 8) * 4 if self.kind == 'roi' else 0

    def properties(self, port=PORTS['cis1']):
        if self.kind == 'roi':
            assert 64 <= self.width <= 3856 and self.width % 16 == 0
            assert 240 <= self.height <= 2180 and self.height % 4 == 0
            assert self.x % 2 == self.y % 4 == 0 and min(self.x, self.y) > 0
        assert self.bits in (10, 12) and self.mbps in LINK and self.vmax % 2 == 0
        line = round(self.pixel_clock * self.hmax / CLOCK)
        assert line >= self.width
        assert self.quiet == 0 or self.hmax < self.quiet < 0x10000
        return dict(
            mclk_khz=24000, num_lanes=self.lanes, tegra_sinterface=port['sinterface'],
            phy_mode='DPHY', discontinuous_clk='no', dpcm_enable='false',
            cil_settletime=0, lane_polarity=port['polarity'], active_w=self.width, active_h=self.height,
            mode_type='bayer', pixel_phase='rggb', dynamic_pixel_bit_depth=self.bits,
            csi_pixel_bit_depth=self.bits, readout_orientation=0,
            line_length=line, inherent_gain=1, pix_clk_hz=self.pixel_clock,
            gain_factor=10, framerate_factor=1_000_000, exposure_factor=1_000_000,
            min_gain_val=0, max_gain_val=720, step_gain_val=3, default_gain=0,
            min_hdr_ratio=1, max_hdr_ratio=1, min_framerate=1_000_000,
            max_framerate=self.max_rate, step_framerate=1,
            default_framerate=min(30_000_000, self.max_rate),
            min_exp_time=round(2 * self.hmax * 1_000_000 / CLOCK),
            max_exp_time=999000, step_exp_time=1, default_exp_time=5000,
            embedded_metadata_height=0)


# Keep sensor_mode IDs identical across the DT and the driver.
MODES = [
    # The DM board returns payload CRC errors on every full-width frame
    # at 2079 / HMAX=366. Use the IMX585's 2376 setting for wide RAW10.
    Mode(3840, 2160, 10, 2376, 366, quiet=468),
    Mode(*FULL, 10, 2376, 366, quiet=468),
    Mode(*FULL, 12, 1782, 550, quiet=680),
    Mode(*BIN, 12, 1440, 550),
    Mode(1920, 1080, 10, 2079, 366),
    Mode(1280, 720, 10, 2079, 366),
    Mode(640, 480, 10, 2079, 366),
    Mode(320, 240, 10, 2079, 366),
    Mode(*FULL, 10, 1440, 550, quiet=672),
    Mode(*FULL, 12, 1440, 660),
    Mode(3840, 2160, 10, 1440, 550, quiet=672),
    Mode(3840, 2160, 12, 1782, 550, quiet=680),
    Mode(1920, 1080, 10, 1440, 550),
    Mode(*FULL, 10, 720, 1100),
]


# Two lanes. IDs 0-7 keep the geometry of the four-lane table. Full frames need
# twice the line time. The binned and windowed modes still fit the original one.
MODES_2LANE = [
    Mode(3840, 2160, 10, 2376, 732, 2),
    Mode(*FULL, 10, 2376, 732, 2),
    Mode(*FULL, 12, 1782, 1100, 2),
    Mode(*BIN, 12, 1782, 550, 2),
    Mode(1920, 1080, 10, 2376, 366, 2),
    Mode(1280, 720, 10, 2079, 366, 2),
    Mode(640, 480, 10, 2079, 366, 2),
    Mode(320, 240, 10, 2079, 366, 2),
    Mode(3840, 2160, 10, 1440, 1100, 2),
]


def device_tree(modes, port):
    dt = []
    for i, m in enumerate(modes):
        lines = [f'mode{i} {{', *(f'    {k} = "{v}";' for k, v in m.properties(PORTS[port]).items()), '};']
        dt.extend(' ' * 28 + s for s in lines)
    return dt


def table(modes, suffix):
    """C tables, benchmark metadata and a tag that ties the DT to the module."""
    assert len(modes) <= 30
    cfg = [f'\t{{ {m.width}, {m.height}, {m.x}, {m.y}, {m.bits}, {LINK[m.mbps]}, '
           f'{int(m.kind == "bin")}, {m.hmax}, {m.vmax}, {m.max_rate} }},' for m in modes]
    formats = [f'\t{{ {{ {m.width}, {m.height} }}, (const int[]){{ '
               f'{m.max_rate // 1_000_000} }}, 1, false, {i} }},' for i, m in enumerate(modes)]
    metadata = [dict(mode=i, **asdict(m), kind=m.kind, rate=m.max_rate,
                     min_vmax=m.vmax, x=m.x, y=m.y) for i, m in enumerate(modes)]
    # The port does not change the timing, so both ports share one tag.
    tag = hex(zlib.crc32(''.join(device_tree(modes, 'cis1') + cfg).encode()))
    header = [f'#define IMX585_MODE_SET{suffix.upper()} {tag}U',
              f'static const struct mode modes{suffix}[] = {{', *cfg, '};',
              # Driver-only table. The tag leaves it out, the DT does not depend on it.
              f'static const u16 quiet_hmax{suffix}[] = {{ '
              f'{", ".join(str(m.quiet) for m in modes)} }};',
              f'static const struct camera_common_frmfmt formats{suffix}[] = {{', *formats, '};']
    return header, metadata, tag


def generate(out):
    out.mkdir(exist_ok=True)
    header, metadata, tag = table(MODES, '')
    header2, metadata2, tag2 = table(MODES_2LANE, '_2lane')
    (out / 'modes.h').write_text('\n'.join(header + header2) + '\n')
    (out / 'modes.json').write_text(json.dumps(metadata, indent=2) + '\n')
    (out / 'modes-2lane.json').write_text(json.dumps(metadata2, indent=2) + '\n')

    single = Path('dt/cam1.dts.in').read_text()
    (out / 'cam1-4lane.dts').write_text(
        single.replace('@MODES@', '\n'.join(device_tree(MODES, 'cis1'))).replace('@MODE_SET@', tag))
    # Same connector with half of its lanes, to test two-lane timing without
    # a second camera.
    (out / 'cam1-2lane.dts').write_text(
        single.replace('bus-width = <4>', 'bus-width = <2>')
        .replace('num_csi_lanes = <4>', 'num_csi_lanes = <2>').replace('4-lane"', '2-lane"')
        .replace('@MODES@', '\n'.join(device_tree(MODES_2LANE, 'cis1'))).replace('@MODE_SET@', tag2))
    (out / 'dual.dts').write_text(
        Path('dt/dual.dts.in').read_text()
        .replace('@MODES_CIS0@', '\n'.join(device_tree(MODES_2LANE, 'cis0')))
        .replace('@MODES_CIS1@', '\n'.join(device_tree(MODES_2LANE, 'cis1')))
        .replace('@MODE_SET@', tag2))


if __name__ == '__main__':
    generate(Path('build'))
