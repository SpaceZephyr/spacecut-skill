"""抽帧计划纯函数测试。"""

import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import fc_sampling  # noqa: E402


class SamplingPlanTest(unittest.TestCase):
    def test_mid_bucket_first_frame_and_edges_dense(self):
        plan = fc_sampling.plan_frames(60.0, bucket=3.0, edge_seconds=15.0, edge_fps=2.0)
        times = [t for t, _ in plan]
        names = [n for _, n in plan]
        # 开头 5 桶 * 6 帧 + 中间 10 桶各 1 帧 + 结尾 5 桶 * 6 帧 = 70
        self.assertEqual(len(plan), 70)
        self.assertEqual(times[0], 0.0)
        self.assertEqual(times[-1], 59.5)
        # 开头 15 秒每 0.5 秒一帧
        self.assertEqual(times[:30], [round(i * 0.5, 1) for i in range(30)])
        # 中间只取桶首帧：15, 18, ..., 42
        self.assertEqual(times[30:40], [15.0, 18.0, 21.0, 24.0, 27.0, 30.0, 33.0, 36.0, 39.0, 42.0])
        # 结尾 15 秒每 0.5 秒一帧
        self.assertEqual(times[40], 45.0)
        self.assertEqual(times[40:], [round(45.0 + i * 0.5, 1) for i in range(30)])
        # 时间严格递增，文件名唯一且有序
        self.assertEqual(times, sorted(times))
        self.assertEqual(len(set(times)), len(times))
        self.assertEqual(len(set(names)), len(names))
        self.assertEqual(names, sorted(names))

    def test_short_video_all_dense(self):
        plan = fc_sampling.plan_frames(9.37, bucket=3.0, edge_seconds=15.0, edge_fps=2.0)
        times = [t for t, _ in plan]
        self.assertEqual(times, [round(i * 0.5, 1) for i in range(19)])
        self.assertLess(times[-1], 9.37)
        self.assertTrue(all(t < 9.37 for t in times))

    def test_duration_exactly_two_edge_windows(self):
        plan = fc_sampling.plan_frames(20.0, bucket=3.0, edge_seconds=10.0, edge_fps=2.0)
        times = [t for t, _ in plan]
        # 首尾加密区刚好覆盖全片：每 0.5 秒一帧
        self.assertEqual(times, [round(i * 0.5, 1) for i in range(40)])

    def test_bucket_override_without_edges(self):
        plan = fc_sampling.plan_frames(10.0, bucket=2.0, edge_seconds=0.0, edge_fps=2.0)
        times = [t for t, _ in plan]
        self.assertEqual(times, [0.0, 2.0, 4.0, 6.0, 8.0])

    def test_duration_exact_multiple_takes_bucket_starts(self):
        plan = fc_sampling.plan_frames(12.0, bucket=3.0, edge_seconds=0.0)
        self.assertEqual([t for t, _ in plan], [0.0, 3.0, 6.0, 9.0])

    def test_custom_edge_fps(self):
        plan = fc_sampling.plan_frames(4.0, bucket=3.0, edge_seconds=2.0, edge_fps=4.0)
        times = [t for t, _ in plan]
        # 尾段 2 秒起 4 fps；桶 0 与头段相交整桶加密 0..2.75，桶 3 与尾段相交 3.0..3.75
        self.assertEqual(times, [0.0, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.25, 2.5, 2.75,
                                 3.0, 3.25, 3.5, 3.75])

    def test_filename_deterministic_and_parseable(self):
        plan = fc_sampling.plan_frames(2.0, bucket=3.0, edge_seconds=0.0)
        self.assertEqual(plan, [(0.0, "f_000_0000.0.jpg")])
        plan2 = fc_sampling.plan_frames(7.0, bucket=3.0, edge_seconds=0.0)
        self.assertEqual([n for _, n in plan2],
                         ["f_000_0000.0.jpg", "f_001_0003.0.jpg", "f_002_0006.0.jpg"])
        for t, n in plan2:
            self.assertEqual(fc_sampling.time_from_filename(n), t)
        self.assertIsNone(fc_sampling.time_from_filename("random.jpg"))

    def test_invalid_arguments_raise(self):
        with self.assertRaises(ValueError):
            fc_sampling.plan_frames(0.0)
        with self.assertRaises(ValueError):
            fc_sampling.plan_frames(-3.0)
        with self.assertRaises(ValueError):
            fc_sampling.plan_frames(10.0, bucket=0.0)
        with self.assertRaises(ValueError):
            fc_sampling.plan_frames(10.0, edge_seconds=-1.0)
        with self.assertRaises(ValueError):
            fc_sampling.plan_frames(10.0, edge_fps=0.0)

    def test_non_integer_duration(self):
        plan = fc_sampling.plan_frames(5.2, bucket=3.0, edge_seconds=0.0)
        self.assertEqual([t for t, _ in plan], [0.0, 3.0])
        self.assertTrue(all(t < 5.2 for t, _ in plan))

    def test_plan_summary(self):
        s = fc_sampling.plan_summary(12.345, bucket=2.0, edge_seconds=5.0, edge_fps=4.0)
        self.assertEqual(s["bucket"], 2.0)
        self.assertEqual(s["edge_seconds"], 5.0)
        self.assertEqual(s["edge_fps"], 4.0)
        self.assertEqual(s["duration"], 12.345)


if __name__ == "__main__":
    unittest.main()
