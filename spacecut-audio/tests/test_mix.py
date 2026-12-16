#!/usr/bin/env python3
"""混音滤镜图、命令拼装、ffprobe 与 loudnorm 输出解析测试（不依赖 ffmpeg）。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import RULES, X

LOUDNORM_SAMPLE = """[Parsed_loudnorm_0 @ 0x1234] 
{
	"input_i" : "-14.10",
	"input_tp" : "-1.20",
	"input_lra" : "3.50",
	"input_thresh" : "-24.80",
	"output_i" : "-14.00",
	"output_tp" : "-1.00",
	"output_lra" : "3.50",
	"output_thresh" : "-24.70",
	"normalization_type" : "dynamic",
	"target_offset" : "0.05"
}
"""

LOUDNORM_OFF = LOUDNORM_SAMPLE.replace('"input_i" : "-14.10"', '"input_i" : "-18.50"')
LOUDNORM_SILENT = LOUDNORM_SAMPLE.replace('"input_i" : "-14.10"', '"input_i" : "-inf"')

FFPROBE_VIDEO = json.dumps(
    {
        "format": {"duration": "10.500000", "size": "12345", "bit_rate": "999"},
        "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 320, "height": 240},
            {"codec_type": "audio", "codec_name": "aac", "channels": 2},
        ],
    }
)
FFPROBE_AUDIO_ONLY = json.dumps(
    {"format": {"duration": "4.000000"}, "streams": [{"codec_type": "audio", "codec_name": "mp3", "channels": 1}]}
)


class TestParsing(unittest.TestCase):
    def test_parse_filters_output(self):
        sample = """
Filters:
  T.. = Timeline support
  .S. = Slice threading
  ..C = Command support
  A = Audio input/output
  V = Video input/output

 T. afade             A->A       Fade in/out input audio.
 .. aloop             A->A       Loop audio samples.
 .. amix              N->A       Audio mixing.
 .. loudnorm          A->A       EBU R128 loudness normalization
 .. sidechaincompress AA->A      Sidechain compressor.
"""
        names = X.parse_filters_output(sample)
        for name in ("afade", "aloop", "amix", "loudnorm", "sidechaincompress"):
            self.assertIn(name, names)
        self.assertNotIn("Filters:", names)
        missing = X.missing_filters(names, RULES)
        self.assertEqual(missing, [])
        missing2 = X.missing_filters({"amix", "afade"}, RULES)
        self.assertIn("loudnorm", missing2)
        self.assertIn("sidechaincompress", missing2)

    def test_parse_loudnorm_json(self):
        raw = X.parse_loudnorm_json("noise\n" + LOUDNORM_SAMPLE)
        self.assertEqual(raw["input_i"], "-14.10")
        self.assertEqual(raw["input_tp"], "-1.20")
        with self.assertRaises(Exception):
            X.parse_loudnorm_json("no json here")


class TestFilterGraph(unittest.TestCase):
    def graph(self, **kwargs):
        base = dict(duration=10.0, has_video_audio=True, bgm="bgm.mp3", voice=None, rules=RULES)
        base.update(kwargs)
        return X.build_filter_graph(**base)

    def test_bgm_with_video_audio_ducks_by_default(self):
        g = self.graph()
        self.assertEqual(g["foreground"], "video")
        self.assertEqual(g["bgm_index"], 1)
        self.assertIsNone(g["voice_index"])
        self.assertTrue(g["duck"])
        self.assertEqual(g["bgm_db"], -23.0)
        self.assertEqual(g["fade_in"], 1.0)
        self.assertEqual(g["fade_out"], 1.0)
        text = ";".join(g["filters"])
        self.assertIn("volume=-23.00dB", text)
        self.assertIn("afade=t=in:st=0:d=1.000", text)
        self.assertIn("afade=t=out:st=9.000:d=1.000", text)
        self.assertIn("[fg]asplit=2[fgmix][fgkey]", text)
        self.assertIn("sidechaincompress=threshold=0.03:ratio=8:attack=20:release=300", text)
        self.assertIn("[fgmix][bgd]amix=inputs=2:normalize=0", text)
        self.assertIn("loudnorm=I=-14.0:TP=-1.0:LRA=11.0", text)
        self.assertIn("atrim=start=0:end=10.000", text)

    def test_bgm_only_without_foreground(self):
        g = self.graph(has_video_audio=False)
        self.assertIsNone(g["foreground"])
        self.assertFalse(g["duck"])
        self.assertEqual(g["bgm_db"], -14.0)
        text = ";".join(g["filters"])
        self.assertNotIn("sidechaincompress", text)
        self.assertNotIn("[fg]", text)
        self.assertIn("[bg]atrim=start=0:end=10.000,loudnorm=I=-14.0", text)

    def test_voice_input_index_and_precedence(self):
        g = self.graph(voice="voice.mp3", has_video_audio=True)
        self.assertEqual(g["foreground"], "voice")
        self.assertEqual(g["voice_index"], 2)
        text = ";".join(g["filters"])
        self.assertIn("[2:a]aresample=48000", text)
        self.assertNotIn("[0:a]", text)
        g2 = self.graph(voice="voice.mp3", has_video_audio=True, bgm=None)
        self.assertEqual(g2["foreground"], "voice")
        self.assertEqual(g2["voice_index"], 1)
        self.assertFalse(g2["duck"])
        self.assertEqual(g2["bgm_db"], None)
        text2 = ";".join(g2["filters"])
        self.assertIn("[1:a]aresample=48000", text2)
        self.assertIn("[fg]atrim=start=0:end=10.000,loudnorm=I=-14.0", text2)

    def test_no_inputs_error(self):
        with self.assertRaises(Exception):
            self.graph(bgm=None, voice=None, has_video_audio=False)
        with self.assertRaises(Exception):
            self.graph(duration=0)

    def test_duck_disabled(self):
        g = self.graph(duck=False)
        self.assertFalse(g["duck"])
        text = ";".join(g["filters"])
        self.assertNotIn("sidechaincompress", text)
        self.assertIn("[fg][bg]amix=inputs=2:normalize=0", text)

    def test_fade_custom_and_clamp(self):
        g = self.graph(fade_in=1.0, fade_out=2.0)
        text = ";".join(g["filters"])
        self.assertIn("afade=t=out:st=8.000:d=2.000", text)
        g_short = self.graph(duration=1.0)
        self.assertLessEqual(g_short["fade_in"], 1.0 / 3.0 + 1e-9)
        self.assertLessEqual(g_short["fade_out"], 1.0 / 3.0 + 1e-9)
        g_tiny = self.graph(duration=0.4)
        self.assertEqual(g_tiny["fade_in"], 0.0)
        self.assertEqual(g_tiny["fade_out"], 0.0)
        text_tiny = ";".join(g_tiny["filters"])
        self.assertNotIn("afade=", text_tiny)

    def test_missing_sidechain_degrades_bgm_db(self):
        g = self.graph(missing=["sidechaincompress"])
        self.assertFalse(g["duck"])
        self.assertEqual(g["bgm_db"], -27.0)
        self.assertTrue(g["warnings"])
        self.assertTrue(g["degraded"])
        self.assertNotIn("sidechaincompress", ";".join(g["filters"]))

    def test_missing_loudnorm_degrades(self):
        g = self.graph(missing=["loudnorm"])
        self.assertFalse(g["use_loudnorm"])
        text = ";".join(g["filters"])
        self.assertNotIn("loudnorm=", text)
        self.assertTrue(any("loudnorm" in w for w in g["warnings"]))
        self.assertIn("[fgmix][bgd]amix=inputs=2:normalize=0,atrim=start=0:end=10.000[aout]", text)

    def test_missing_afade_degrades(self):
        g = self.graph(missing=["afade"])
        self.assertEqual(g["fade_in"], 0.0)
        self.assertEqual(g["fade_out"], 0.0)
        self.assertNotIn("afade=", ";".join(g["filters"]))
        self.assertTrue(any("afade" in w for w in g["warnings"]))

    def test_missing_amix_errors(self):
        with self.assertRaises(Exception) as ctx:
            self.graph(missing=["amix"])
        self.assertIn("amix", str(ctx.exception))

    def test_duck_requested_without_foreground_warns(self):
        g = self.graph(has_video_audio=False, duck=True)
        self.assertFalse(g["duck"])
        self.assertTrue(any("压音" in w for w in g["warnings"]))


class TestCommandBuilder(unittest.TestCase):
    def _plan(self, **kwargs):
        params = dict(duration=10.0, has_video_audio=True, bgm="bgm.mp3", voice=None, rules=RULES)
        params.update(kwargs)
        g = X.build_filter_graph(**params)
        g["duration"] = 10.0
        g["bgm_path"] = "/tmp/bgm.mp3" if params.get("bgm") else None
        g["voice_path"] = "/tmp/voice.mp3" if params.get("voice") else None
        return g

    def test_command_with_bgm_and_video_audio(self):
        plan = self._plan()
        with mock.patch("au_mix.shutil.which", return_value="/fake/ffmpeg"):
            cmd = X.build_ffmpeg_command("/tmp/in.mp4", "/tmp/out.mp4", plan, RULES)
        self.assertEqual(cmd[0], "/fake/ffmpeg")
        self.assertIn("-stream_loop", cmd)
        self.assertIn("-i", cmd)
        self.assertIn("/tmp/in.mp4", cmd)
        self.assertIn("/tmp/bgm.mp3", cmd)
        f_idx = cmd.index("-filter_complex")
        self.assertIn("sidechaincompress", cmd[f_idx + 1])
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "copy")
        self.assertEqual(cmd[cmd.index("-c:a") + 1], "aac")
        self.assertEqual(cmd[cmd.index("-b:a") + 1], "192k")
        self.assertEqual(cmd[cmd.index("-map")], "-map")
        self.assertIn("0:v:0", cmd)
        self.assertIn("[aout]", cmd)
        self.assertIn("-movflags", cmd)
        self.assertEqual(cmd[-1], "/tmp/out.mp4")

    def test_command_with_voice_no_loop_mov(self):
        plan = self._plan(voice="voice.mp3", has_video_audio=False, loop_bgm=False)
        with mock.patch("au_mix.shutil.which", return_value="/fake/ffmpeg"):
            cmd = X.build_ffmpeg_command("/tmp/in.mov", "/tmp/out.mov", plan, RULES)
        self.assertNotIn("-stream_loop", cmd)
        self.assertIn("/tmp/voice.mp3", cmd)
        self.assertIn("-movflags", cmd)

    def test_command_without_ffmpeg(self):
        plan = self._plan()
        with mock.patch("au_mix.shutil.which", return_value=None):
            with self.assertRaises(Exception):
                X.build_ffmpeg_command("/tmp/in.mp4", "/tmp/out.mp4", plan, RULES)


class TestProbeAndLoudness(unittest.TestCase):
    def test_probe_media_parses_json(self):
        with tempfile.TemporaryDirectory() as td:
            media = Path(td) / "video.mp4"
            media.write_bytes(b"fake")
            fake_res = {"returncode": 0, "stdout": FFPROBE_VIDEO, "stderr": "", "elapsed": 0.1}
            with mock.patch("au_mix.shutil.which", return_value="/fake/ffprobe"), mock.patch(
                "au_model.run_with_timeout", return_value=fake_res
            ):
                info = X.probe_media(media)
            self.assertEqual(info["duration"], 10.5)
            self.assertTrue(info["has_audio"])
            self.assertTrue(info["has_video"])
            self.assertEqual(info["audio_codec"], "aac")
            self.assertEqual(info["video_codec"], "h264")
            self.assertEqual(info["video_width"], 320)

    def test_probe_missing_file_does_not_need_ffprobe(self):
        with self.assertRaises(Exception) as ctx:
            X.probe_media("/definitely/missing.mp4")
        self.assertIn("找不到", str(ctx.exception))

    def _measure(self, stderr_text: str, probe: dict | None = None):
        with tempfile.TemporaryDirectory() as td:
            media = Path(td) / "audio.m4a"
            media.write_bytes(b"fake")
            fake_res = {"returncode": 0, "stdout": "", "stderr": stderr_text, "elapsed": 0.1}
            probe_info = {
                "path": str(media),
                "duration": 10.0,
                "has_audio": True,
                "has_video": False,
                "audio_codec": "aac",
                "video_codec": None,
            }
            if probe is not None:
                probe_info.update(probe)
            with mock.patch("au_mix.shutil.which", return_value="/fake/ffmpeg"), mock.patch(
                "au_mix.probe_media", return_value=probe_info
            ), mock.patch("au_model.run_with_timeout", return_value=fake_res):
                return X.measure_loudness(media, RULES)

    def test_measure_within_tolerance(self):
        res = self._measure(LOUDNORM_SAMPLE)
        self.assertAlmostEqual(res["integrated_lufs"], -14.10)
        self.assertAlmostEqual(res["true_peak_db"], -1.20)
        self.assertEqual(res["target_lufs"], -14.0)
        self.assertAlmostEqual(res["delta_lu"], -0.1)
        self.assertTrue(res["within_tolerance"])
        self.assertEqual(res["warnings"], [])

    def test_measure_out_of_tolerance(self):
        res = self._measure(LOUDNORM_OFF)
        self.assertFalse(res["within_tolerance"])
        self.assertTrue(any("偏离目标" in w for w in res["warnings"]))

    def test_measure_silence_warns(self):
        res = self._measure(LOUDNORM_SILENT)
        self.assertFalse(res["within_tolerance"])
        self.assertTrue(any("静音" in w for w in res["warnings"]))

    def test_measure_no_audio_errors(self):
        with tempfile.TemporaryDirectory() as td:
            media = Path(td) / "video.mp4"
            media.write_bytes(b"fake")
            fake_res = {"returncode": 0, "stdout": FFPROBE_AUDIO_ONLY, "stderr": "", "elapsed": 0.1}
            probe_info = {"has_audio": False}
            with mock.patch("au_mix.shutil.which", return_value="/fake/ffmpeg"), mock.patch(
                "au_mix.probe_media", return_value=probe_info
            ), mock.patch("au_model.run_with_timeout", return_value=fake_res):
                with self.assertRaises(Exception) as ctx:
                    X.measure_loudness(media, RULES)
            self.assertIn("没有音轨", str(ctx.exception))

    def test_measure_missing_file_input_error(self):
        with self.assertRaises(Exception) as ctx:
            X.measure_loudness("/definitely/missing.m4a", RULES)
        self.assertIn("找不到", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
