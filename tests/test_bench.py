# SPDX-License-Identifier: GPL-2.0-only
import unittest
from tools.bench import analyze, ERROR


class BenchTest(unittest.TestCase):
    @staticmethod
    def rows():
        return [dict(seq=i, ts_us=20000*i, dq_us=20000*i+1000, bytes=4000, flags=0)
                for i in range(5)]

    def test_sequence_wrap(self):
        rows = self.rows()
        for row in rows:
            row['seq'] = (row['seq'] - 2) & 0xffffffff
        result = analyze(rows, 5, 50000000, 4000)
        self.assertTrue(result['passed'])
        self.assertEqual(result['useful_fps'], 50)

    def test_error_buffers_count_even_with_correct_cadence(self):
        rows = self.rows()
        rows[3]['flags'] |= ERROR
        result = analyze(rows, 5, 50000000, 4000)
        self.assertFalse(result['passed'])
        self.assertEqual(result['useful_fps'], 40)

    def test_reject_missing_or_invalid(self):
        for key, value in [('bytes', 3), ('seq', 0), ('ts_us', 20000), ('ts_us', 55555)]:
            rows = self.rows()
            rows[2][key] = value
            self.assertFalse(analyze(rows, 5, 50000000, 4000)['passed'])
        self.assertFalse(analyze([], 5, 50000000, 4000)['passed'])
