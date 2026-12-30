"""End-to-end + unit checks on the synthetic fixtures in this folder.

Run:  python -m pytest tests/ -q      (or plain unittest)
Needs ffmpeg/ffprobe on PATH and the backend deps installed.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)

CLIPS = [os.path.join(HERE, "clipA.mp4"), os.path.join(HERE, "clipB.mp4")]
MUSIC = os.path.join(HERE, "click_120bpm.wav")


def probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-show_entries", "format=duration",
         "-of", "json", path], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


class TestPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from core.beats import detect_beats
        from core.combine import combine_scores
        from core.cutter import build_slots
        from core.scoring import analyze_clip

        cls.beats = detect_beats(MUSIC)
        cls.analyses = {p: analyze_clip(p) for p in CLIPS}
        cls.scored = combine_scores(cls.analyses)
        cls.slots = build_slots(cls.beats, cls.scored)

    def test_beats_and_waveform(self):
        self.assertGreater(len(self.beats.beat_times), 4)
        self.assertAlmostEqual(self.beats.tempo_bpm, 120, delta=25)
        self.assertGreater(self.beats.duration, 0)
        self.assertGreater(len(self.beats.waveform), 50)
        self.assertLessEqual(float(self.beats.waveform.max()), 1.0)

    def test_motion_and_scene_cuts_present(self):
        for clip in self.scored:
            self.assertIsNotNone(clip.motion)
            self.assertEqual(len(clip.motion), len(clip.combined))
            self.assertIsNotNone(clip.analysis.scene_cuts)

    def test_slots_have_candidates(self):
        filled = [s for s in self.slots if s.candidates]
        self.assertGreater(len(filled), 0)
        for s in filled:
            cand = s.candidates[s.chosen]
            self.assertGreater(cand.out_time, cand.in_time)

    def test_render_aspects_and_preview(self):
        from core.assemble import assemble
        from core.make_lut import write_cube

        with tempfile.TemporaryDirectory() as td:
            lut = os.path.join(td, "t.cube")
            write_cube(lut, intensity=1.0)
            for aspect, (w, h) in {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080)}.items():
                out = os.path.join(td, f"out_{aspect.replace(':', 'x')}.mp4")
                assemble(self.slots, MUSIC, lut, out, os.path.join(td, "w" + aspect),
                         aspect=aspect, preview=True)
                info = probe(out)
                stream = info["streams"][0]
                self.assertEqual((stream["width"], stream["height"]), (w // 2, h // 2), aspect)
                self.assertGreater(float(info["format"]["duration"]), 1.0)


if __name__ == "__main__":
    unittest.main()
