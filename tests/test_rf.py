# SPDX-License-Identifier: GPL-2.0-only
import json
import tempfile
import unittest
from pathlib import Path

from compare_links import read


class RfSweepTest(unittest.TestCase):
    def test_reject_receiver_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'test').mkdir()
            (root/'test/summary.json').write_text(json.dumps([dict(mbps=1440)]))
            (root/'test-rce.txt').write_text('[RCE] Physical rate: 720000 Kbps')
            with self.assertRaisesRegex(ValueError, 'RCE rate mismatch'):
                read(root, 'test')
