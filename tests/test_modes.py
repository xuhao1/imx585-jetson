# SPDX-License-Identifier: GPL-2.0-only
from dataclasses import replace
import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path

from tools.modes import CLOCK, MODES, MODES_2LANE, device_tree, generate, table

spec = importlib.util.spec_from_file_location(
    'install_dm', Path(__file__).resolve().parents[1] / 'tools/install-dm.py')
install_dm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(install_dm)
menu, BASE, LAYOUTS, OVERLAY, PREVIOUS = (getattr(install_dm, n) for n in (
    'menu', 'BASE', 'LAYOUTS', 'OVERLAY', 'PREVIOUS'))


class ModeTest(unittest.TestCase):
    def test_transport(self):
        for mode in MODES + MODES_2LANE:
            props = mode.properties()
            self.assertEqual(mode.max_rate, CLOCK * 10**6 // (mode.hmax * mode.vmax))
            self.assertGreaterEqual(mode.vmax, mode.height + 70)
            self.assertEqual(mode.vmax % 2, 0)
            self.assertGreaterEqual(mode.pixel_clock * mode.hmax, CLOCK * mode.width)
            self.assertEqual(props['num_lanes'], mode.lanes)
            self.assertLessEqual(props['default_framerate'], mode.max_rate)
            self.assertEqual(mode.bits * mode.pixel_clock, mode.lanes * 10**6 * mode.mbps)
            if mode.width >= 3840:
                self.assertNotEqual(mode.mbps, 2079)

    def test_mode_alignment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            generate(root)
            dts = (root / 'cam1-4lane.dts').read_text()
            tag = (root / 'modes.h').read_text().splitlines()[0].split()[-1].rstrip('U')
            self.assertIn(f'soar,mode-set = <{tag}>', dts)
            for i, info in enumerate(json.loads((root / 'modes.json').read_text())):
                self.assertEqual(info['mode'], i)
                dt_mode = dts.split(f'mode{i} {{')[1].split('};')[0]
                self.assertIn(f'max_framerate = "{info["rate"]}"', dt_mode)
                self.assertIn(f'active_w = "{info["width"]}"', dt_mode)

    def test_quiet_table_does_not_change_dt_tag(self):
        header, _, tag = table(MODES, '')
        self.assertEqual(tag, table([replace(m, quiet=0) for m in MODES], '')[2])
        self.assertIn('468, 468, 680', '\n'.join(header))
        self.assertNotIn('quiet', '\n'.join(device_tree(MODES, 'cis1')))

    def test_lane_tables_share_mode_ids(self):
        for a, b in zip(MODES[:8], MODES_2LANE[:8]):
            self.assertEqual((a.width, a.height, a.bits), (b.width, b.height, b.bits))

    def test_overlays_match_their_lanes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            generate(root)
            tags = dict(re.findall(r'#define IMX585_MODE_SET(\w*) (0x\w+)U',
                                   (root / 'modes.h').read_text()))
            two = f'soar,mode-set = <{tags["_2LANE"]}>'
            narrow = (root / 'cam1-2lane.dts').read_text()
            self.assertNotIn('bus-width = <4>', narrow)
            self.assertIn(two, narrow)
            cis0, cis1 = (root / 'dual.dts').read_text().split('i2c@1 {')
            cis0 = cis0.split('cam_i2cmux {')[1]
            for text, port in ((cis0, 'serial_b'), (cis1, 'serial_c')):
                self.assertIn(two, text)
                self.assertIn('bus-width = <2>', text)
                self.assertEqual(set(re.findall(r'tegra_sinterface = "(\w+)"', text)), {port})
                self.assertEqual(set(re.findall(r'num_lanes = "(\d)"', text)), {'2'})
            self.assertEqual(set(re.findall(r'lane_polarity = "(\d)"', cis0)), {'6'})

    def test_preserve_boot_entry(self):
        old = ('DEFAULT dm-board\n\nLABEL dm-board\n  MENU LABEL DM\n'
               f'  FDT {BASE}\n  APPEND root=/dev/example\n  OVERLAYS {PREVIOUS}\n')
        new = menu(old)
        self.assertTrue(new.endswith(old[old.index('LABEL dm-board'):]))
        self.assertEqual(new.count(str(OVERLAY)), 1)
        dual = LAYOUTS['dual'][1]
        self.assertEqual(menu(old, dual).count(str(dual)), 1)
        self.assertEqual(new.count('APPEND root=/dev/example'), 2)
        with self.assertRaises(SystemExit):
            menu(old.replace('dm-board', 'custom'))
