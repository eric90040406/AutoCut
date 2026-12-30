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


class TestMainstoneMode(unittest.TestCase):
    """Mainstone natural mode: long shots, hard cuts, three acts,
    natural-sound mix, letterbox. Synthetic clips carry a sine tone as
    'natural sound' so the mix is measurable."""
    @classmethod
    def setUpClass(cls):
        from core.beats import detect_beats
        from core.combine import combine_scores
        from core.cutter import build_slots
        from core.scoring import analyze_clip

        cls.td = tempfile.mkdtemp()
        cls.clips = []
        for i, (src, freq) in enumerate([("testsrc2=size=640x360:rate=30", 440),
                                          ("smptebars=size=640x360:rate=30", 660),
                                          ("testsrc=size=640x360:rate=30", 880)]):
            path = os.path.join(cls.td, f"long{i}.mp4")
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", src,
                 "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000",
                 "-t", "14", "-c:v", "libx264", "-preset", "ultrafast",
                 "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", path],
                check=True)
            cls.clips.append(path)
        cls.beats = detect_beats(MUSIC)
        analyses = {p: analyze_clip(p) for p in cls.clips}
        cls.slots = build_slots(cls.beats, combine_scores(analyses),
                                mode="mainstone", shot_seconds=4.5)

    def test_long_shots_hard_cuts_three_acts(self):
        self.assertGreaterEqual(len(self.slots), 3)
        for s in self.slots:
            self.assertIsNone(s.transition_in)  # hard cuts only, no xfade
            self.assertGreaterEqual(s.slot_end - s.slot_start, 3.0)
        filled = [s for s in self.slots if s.candidates]
        self.assertGreaterEqual(len(filled), 3)
        self.assertEqual(filled[0].act, "opening")
        self.assertEqual(filled[-1].act, "closing")
        self.assertTrue(any(s.act == "main" for s in filled))

    def test_letterbox_and_natural_mix(self):
        from core.assemble import assemble, letterbox_filter
        from core.make_lut import write_cube

        self.assertIn("pad=1920:1080", letterbox_filter(1920, 1080))
        lut = os.path.join(self.td, "nat.cube")
        write_cube(lut, intensity=0.15)
        outs = {}
        for name, natural_db in [("loud_nat", 0.0), ("muted_nat", -60.0)]:
            out = os.path.join(self.td, name + ".mp4")
            assemble(self.slots, MUSIC, lut, out, os.path.join(self.td, "w_" + name),
                     aspect="16:9", preview=True, natural_db=natural_db,
                     music_db=-60.0, letterbox=True, hard_cuts_only=True,
                     grain_strength=0.0, vignette_strength=0.0)
            outs[name] = out
        info = probe(outs["loud_nat"])
        self.assertEqual((info["streams"][0]["width"], info["streams"][0]["height"]), (960, 540))

        def mean_volume_db(path):
            r = subprocess.run(["ffmpeg", "-i", path, "-af", "volumedetect",
                                "-f", "null", "-"], capture_output=True, text=True)
            for line in r.stderr.splitlines():
                if "mean_volume" in line:
                    return float(line.split("mean_volume:")[1].split("dB")[0])
            raise AssertionError("no volumedetect output")

        # Music is -60dB in both; only natural sound differs -> mix proven.
        self.assertGreater(mean_volume_db(outs["loud_nat"]),
                           mean_volume_db(outs["muted_nat"]) + 10)

        # Top letterbox bar must be (near) black.
        frame = os.path.join(self.td, "frame.png")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "1", "-i", outs["loud_nat"],
                        "-frames:v", "1", frame], check=True)
        import cv2
        img = cv2.imread(frame, cv2.IMREAD_GRAYSCALE).astype(float)
        self.assertLess(img[:40].mean(), 12)
        self.assertGreater(img[200:340].mean(), img[:40].mean() + 5)
