import unittest

import helpers
import cv_timemap


class TimeMapTests(unittest.TestCase):
    def test_no_cuts_speed_one(self):
        tm = cv_timemap.TimeMap({"duration": 10.0, "cuts": [], "speed": 1.0})
        self.assertEqual(tm.segments, [(0.0, 10.0)])
        self.assertAlmostEqual(tm.output_duration, 10.0)
        self.assertAlmostEqual(tm.source_to_output(3.0), 3.0)
        self.assertAlmostEqual(tm.output_to_source(3.0), 3.0)
        self.assertAlmostEqual(tm.source_to_output(99.0), 10.0)
        self.assertAlmostEqual(tm.output_to_source(99.0), 10.0)

    def test_cuts_source_to_output(self):
        # 剪掉 2 到 4，保留 0 到 2 和 4 到 10
        tm = cv_timemap.TimeMap({"duration": 10.0, "cuts": [{"start": 2.0, "end": 4.0}], "speed": 1.0})
        self.assertEqual(tm.segments, [(0.0, 2.0), (4.0, 10.0)])
        self.assertAlmostEqual(tm.edited_duration, 8.0)
        self.assertAlmostEqual(tm.output_duration, 8.0)
        self.assertAlmostEqual(tm.source_to_output(0.0), 0.0)
        self.assertAlmostEqual(tm.source_to_output(1.0), 1.0)
        self.assertAlmostEqual(tm.source_to_output(2.0), 2.0)
        # 剪掉区间内的源时间吸附到剪切点
        self.assertAlmostEqual(tm.source_to_output(2.5), 2.0)
        self.assertAlmostEqual(tm.source_to_output(3.5), 2.0)
        self.assertAlmostEqual(tm.source_to_output(4.0), 2.0)
        self.assertAlmostEqual(tm.source_to_output(6.0), 4.0)
        self.assertAlmostEqual(tm.output_to_source(2.0), 2.0)
        self.assertAlmostEqual(tm.output_to_source(3.0), 5.0)
        self.assertAlmostEqual(tm.output_to_source(8.0), 10.0)
        self.assertTrue(tm.in_cut(3.0))
        self.assertFalse(tm.in_cut(4.5))

    def test_speed_divides_output_time(self):
        tm = cv_timemap.TimeMap({"duration": 10.0, "cuts": [], "speed": 2.0})
        self.assertAlmostEqual(tm.output_duration, 5.0)
        self.assertAlmostEqual(tm.source_to_output(4.0), 2.0)
        self.assertAlmostEqual(tm.output_to_source(2.0), 4.0)
        self.assertAlmostEqual(tm.output_to_source(5.0), 10.0)

    def test_cuts_and_speed(self):
        # 剪掉 2 到 4，保留 8 秒，倍速 1.6，成片 5 秒
        tm = cv_timemap.TimeMap({"duration": 10.0, "cuts": [{"start": 2.0, "end": 4.0}], "speed": 1.6})
        self.assertAlmostEqual(tm.output_duration, 5.0)
        self.assertAlmostEqual(tm.source_to_output(4.0), 2.0 / 1.6)
        self.assertAlmostEqual(tm.source_to_output(10.0), 5.0)
        self.assertAlmostEqual(tm.output_to_source(tm.source_to_output(7.3)), 7.3, places=6)
        self.assertAlmostEqual(tm.output_to_source(tm.source_to_output(1.3)), 1.3, places=6)

    def test_speed_clamped_and_cuts_normalized(self):
        tm = cv_timemap.TimeMap({"duration": 10.0, "cuts": [
            {"start": 2.0, "end": 3.0}, {"start": 2.5, "end": 4.5}, {"start": 20.0, "end": 30.0}
        ], "speed": 99})
        self.assertAlmostEqual(tm.speed, 4.0)
        self.assertEqual(tm.cuts, [(2.0, 4.5)])
        # 几乎全剪掉时归一化为无剪切，保证至少留 0.2 秒
        tm2 = cv_timemap.TimeMap({"duration": 10.0, "cuts": [{"start": 0.0, "end": 9.95}], "speed": 1})
        self.assertEqual(tm2.cuts, [])
        self.assertEqual(tm2.segments, [(0.0, 10.0)])

    def test_source_ranges(self):
        tm = cv_timemap.TimeMap({"duration": 10.0, "cuts": [{"start": 2.0, "end": 4.0}], "speed": 1.0})
        # 成片 1.5 到 3.5 对应源时间 1.5-2 和 4-5.5
        ranges = tm.source_ranges(1.5, 3.5)
        self.assertEqual(len(ranges), 2)
        self.assertAlmostEqual(ranges[0][0], 1.5)
        self.assertAlmostEqual(ranges[0][1], 2.0)
        self.assertAlmostEqual(ranges[1][0], 4.0)
        self.assertAlmostEqual(ranges[1][1], 5.5)

    def test_frame_command_uses_output_seconds(self):
        cmd = cv_timemap.frame_command("/tmp/p.srproj", 3.4567, "/tmp/out.png", "/Apps/SpaceCut")
        self.assertEqual(cmd, ["/Apps/SpaceCut", "--frame", "/tmp/p.srproj", "3.457", "/tmp/out.png"])


if __name__ == "__main__":
    unittest.main()
