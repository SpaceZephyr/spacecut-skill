"""识别结果解析测试：不调用 Swift 与 ffmpeg。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import fc_ocr  # noqa: E402


class ParseRecognitionTest(unittest.TestCase):
    def test_parse_probe_line_normalizes_fields(self):
        raw = {
            "frame": "/tmp/frames/f_003_0001.5.jpg",
            "width": 1080, "height": 608,
            "text_lines": [
                {"text": "  第二行  ", "conf": 0.5, "box": [0.1, 0.5, 0.2, 0.05]},
                {"text": "", "conf": 0.9, "box": [0, 0, 1, 1]},
                {"text": "第一行", "conf": 1.7, "box": [-0.1, 0.2, 0.5, 0.05]},
            ],
            "barcodes": [
                {"sym": "VNBarcodeSymbologyQR", "payload": "https://a.com/pay", "conf": 1, "box": [0.4, 0.4, 0.2, 0.2]},
            ],
            "visual": {
                "mean_luma": 0.4, "dominant_ratio": 0.3, "black_ratio": 0.01,
                "is_black": False, "is_solid": False,
                "desktop": {"untrimmed_score": 0.7, "is_untrimmed": True, "menubar": 1.2},
                "bands": [
                    {"edge": "top", "y0": 0.0, "y1": 0.1, "color": [10, 20, 30], "uniformity": 0.9},
                    {"edge": "left", "y0": 0.0, "y1": 0.1},
                    {"edge": "bottom", "y0": 0.9, "y1": 0.8},
                ],
            },
        }
        fr = fc_ocr.parse_recognition(raw)
        self.assertEqual(fr["frame"], "/tmp/frames/f_003_0001.5.jpg")
        self.assertEqual(fr["time"], 1.5)  # 从文件名推断
        self.assertEqual(len(fr["text_lines"]), 2)
        self.assertEqual(fr["text_lines"][0]["text"], "第一行")
        self.assertLessEqual(fr["text_lines"][0]["conf"], 1.0)
        self.assertEqual(fr["text_lines"][0]["box"][0], 0.0)  # 负数被裁剪
        self.assertEqual(fr["text_lines"][1]["text"], "  第二行  ")
        self.assertEqual(fr["barcodes"][0]["sym"], "QR")
        self.assertEqual(fr["barcodes"][0]["payload"], "https://a.com/pay")
        vis = fr["visual"]
        self.assertEqual(vis["desktop"]["menubar"], 1.0)  # 超过 1 被裁剪
        self.assertEqual(len(vis["bands"]), 1)
        self.assertEqual(vis["bands"][0]["edge"], "top")
        self.assertTrue(fr["_has_visual_key"])
        self.assertTrue(fr["_has_barcodes_key"])

    def test_parse_requires_frame_and_time(self):
        with self.assertRaises(fc_ocr.InputError):
            fc_ocr.parse_recognition({"text_lines": []})
        with self.assertRaises(fc_ocr.InputError):
            fc_ocr.parse_recognition({"frame": "unknown.jpg", "text_lines": []})
        fr = fc_ocr.parse_recognition({"frame": "x.jpg", "time": 2.5, "text_lines": []})
        self.assertEqual(fr["time"], 2.5)
        self.assertFalse(fr["_has_barcodes_key"])
        self.assertIsNone(fr["visual"])

    def test_parse_bbox_missing_and_bad(self):
        fr = fc_ocr.parse_recognition({"frame": "f_000_0000.0.jpg", "time": 0, "text_lines": [
            {"text": "无坐标"}, {"text": "坏坐标", "box": [1, 2]},
        ]})
        self.assertEqual(fr["text_lines"][0]["box"], [0.0, 0.0, 1.0, 1.0])
        self.assertEqual(fr["text_lines"][1]["box"], [0.0, 0.0, 1.0, 1.0])


class LoadOcrJsonTest(unittest.TestCase):
    def _write(self, content, suffix=".jsonl"):
        tmp = tempfile.NamedTemporaryFile("w", suffix=suffix, delete=False, encoding="utf-8")
        tmp.write(content)
        tmp.close()
        self.addCleanup(lambda: Path(tmp.name).unlink(missing_ok=True))
        return tmp.name

    def test_jsonl_with_inferred_time(self):
        lines = [
            {"frame": "f_000_0000.0.jpg", "text_lines": [{"text": "你好", "conf": 0.9, "box": [0.1, 0.1, 0.2, 0.1]}],
             "barcodes": [], "visual": {"mean_luma": 0.5, "dominant_ratio": 0.2, "black_ratio": 0, "bands": []}},
            {"frame": "f_003_0001.5.jpg", "time": 1.5, "text_lines": [], "barcodes": []},
        ]
        path = self._write("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n")
        loaded = fc_ocr.load_ocr_json(path)
        self.assertEqual(len(loaded["frames"]), 2)
        self.assertEqual(loaded["frames"][0]["time"], 0.0)
        self.assertEqual(loaded["frames"][1]["time"], 1.5)
        self.assertTrue(loaded["has_barcodes"])
        self.assertTrue(loaded["has_visual"])

    def test_jsonl_missing_fields_detected(self):
        lines = [
            {"frame": "f_000_0000.0.jpg", "time": 0.0, "text_lines": []},
            {"frame": "f_001_0002.0.jpg", "time": 2.0, "text_lines": [{"text": "全部字段", "conf": 0.8}], "barcodes": [],
             "visual": {"mean_luma": 0.5, "dominant_ratio": 0.1, "black_ratio": 0.0, "bands": []}},
        ]
        path = self._write("\n".join(json.dumps(x, ensure_ascii=False) for x in lines))
        loaded = fc_ocr.load_ocr_json(path)
        self.assertFalse(loaded["has_barcodes"])
        self.assertTrue(loaded["has_visual"])

    def test_wrapper_json_format(self):
        doc = {
            "video": "demo.mp4", "duration": 6.5, "width": 1080, "height": 1920,
            "frames": [
                {"frame": "f_000_0000.0.jpg", "time": 0.0, "text_lines": [], "barcodes": [],
                 "visual": {"mean_luma": 0.5, "dominant_ratio": 0.2, "black_ratio": 0.0, "bands": []}},
                {"frame": "f_001_0000.5.jpg", "time": 0.5, "text_lines": [], "barcodes": [],
                 "visual": {"mean_luma": 0.5, "dominant_ratio": 0.2, "black_ratio": 0.0, "bands": []}},
            ],
        }
        path = self._write(json.dumps(doc, ensure_ascii=False), suffix=".json")
        loaded = fc_ocr.load_ocr_json(path)
        self.assertEqual(len(loaded["frames"]), 2)
        self.assertEqual(loaded["meta"]["duration"], 6.5)
        self.assertEqual(loaded["meta"]["video"], "demo.mp4")
        self.assertTrue(loaded["has_visual"])

    def test_sorted_by_time(self):
        lines = [
            {"frame": "b.jpg", "time": 5.0, "text_lines": []},
            {"frame": "a.jpg", "time": 1.0, "text_lines": []},
        ]
        path = self._write("\n".join(json.dumps(x) for x in lines))
        loaded = fc_ocr.load_ocr_json(path)
        self.assertEqual([f["time"] for f in loaded["frames"]], [1.0, 5.0])

    def test_bad_inputs_raise_input_error(self):
        with self.assertRaises(fc_ocr.InputError):
            fc_ocr.load_ocr_json("/definitely/not/here.jsonl")
        path = self._write("")
        with self.assertRaises(fc_ocr.InputError):
            fc_ocr.load_ocr_json(path)
        path = self._write("{not json}\n")
        with self.assertRaises(fc_ocr.InputError):
            fc_ocr.load_ocr_json(path)
        path = self._write('{"frame": "x.jpg", "time": 0}\nnot-json\n')
        with self.assertRaises(fc_ocr.InputError):
            fc_ocr.load_ocr_json(path)
        path = self._write('{"frames": "nope"}\n')
        with self.assertRaises(fc_ocr.InputError):
            fc_ocr.load_ocr_json(path)

    def test_video_frames_from_probe_attach_plan_time(self):
        plan = [(0.0, "f_000_0000.0.jpg"), (0.5, "f_001_0000.5.jpg")]
        probe = {
            "f_000_0000.0.jpg": {"frame": "f_000_0000.0.jpg", "width": 1080, "height": 608,
                                 "text_lines": [], "barcodes": [], "visual": {"mean_luma": 0.5, "dominant_ratio": 0.1, "black_ratio": 0.0, "bands": []}},
            "f_001_0000.5.jpg": {"frame": "f_001_0000.5.jpg", "width": 1080, "height": 608,
                                 "text_lines": [], "barcodes": [], "visual": {"mean_luma": 0.5, "dominant_ratio": 0.1, "black_ratio": 0.0, "bands": []}},
        }
        frames, has_b, has_v = fc_ocr.video_frames_from_probe(plan, probe)
        self.assertEqual([f["time"] for f in frames], [0.0, 0.5])
        self.assertEqual(frames[1]["frame"], "f_001_0000.5.jpg")
        self.assertTrue(has_b)
        self.assertTrue(has_v)
        self.assertNotIn("_has_barcodes_key", frames[0])

    def test_parse_rate(self):
        self.assertEqual(fc_ocr.parse_rate("60/1"), 60.0)
        self.assertEqual(fc_ocr.parse_rate("30000/1001"), 29.97)
        self.assertEqual(fc_ocr.parse_rate("25"), 25.0)
        self.assertIsNone(fc_ocr.parse_rate("0/0"))
        self.assertIsNone(fc_ocr.parse_rate(None))


if __name__ == "__main__":
    unittest.main()
