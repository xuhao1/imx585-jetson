# SPDX-License-Identifier: GPL-2.0-only
import sys
import unittest
from pathlib import Path

try:
    import cv2  # noqa: F401
    import numpy as np
except ImportError:
    np = None

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))


@unittest.skipIf(np is None, 'needs numpy and OpenCV (board)')
class DestripeTest(unittest.TestCase):
    def setUp(self):
        from snapshot import suppress_rows
        self.fix = suppress_rows
        self.rng = np.random.default_rng(585)
        y, x = np.mgrid[:1080, :1920].astype(np.float32)
        self.scene = 100 + 30*np.sin(x/300) + 40*np.sin(y/400)
        self.x, self.y = x, y

    def error(self, scene, sigma):
        stripes = np.repeat(self.rng.normal(0, sigma, 540), 2)[:, None]
        noisy = scene + stripes + self.rng.normal(0, 8, scene.shape)
        fixed = self.fix(noisy.astype(np.float32), 1)
        rms = lambda a: float(np.diff((a - scene).mean(1)[::2]).std() / 2**.5)
        return rms(noisy), rms(fixed), fixed

    def test_removes_common_pair_offsets(self):
        before, after, _ = self.error(self.scene, 12)
        self.assertLess(after, before / 15)

    def test_keeps_partial_width_edges(self):
        scene = self.scene + 200*((self.y > 500) & (self.x < 800))
        before, after, _ = self.error(scene, 12)
        self.assertLess(after, before / 10)

    def test_keeps_full_width_edge(self):
        scene = self.scene + 200*(self.y >= 500)
        _, _, fixed = self.error(scene, 1)
        residual = (fixed - scene).mean(1)
        self.assertLess(abs(residual[460:540]).max(), 6)

    def test_no_stripes_no_change(self):
        fixed = self.fix(self.scene, 1)
        self.assertLess(float(abs(fixed - self.scene)[60:-60].max()), .5)


if __name__ == '__main__':
    unittest.main()
