"""Optional real-media tests. Set DREAMFILM_FFMPEG or put FFmpeg on PATH."""

import array
import os
import shutil
import sys
import tempfile
import unittest
import wave
from pathlib import Path

from dreamfilm.graph import build
from dreamfilm.media import Media, wave_frames
from dreamfilm.project import Error, init, read_json, sample, validate, write_json
from dreamfilm.runner import Runner, digest, environment

FF = os.environ.get("DREAMFILM_FFMPEG") or shutil.which("ffmpeg")


@unittest.skipUnless(FF, "set DREAMFILM_FFMPEG to run real-media tests")
class MediaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="df 媒体 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        init(self.root)
        self.p = sample()
        self.p["size"] = [128, 80]

    def path(self, node, ext="mp4", mode="smoke"):
        return self.root / ".dreamfilm" / mode / node / ("result." + ext)

    def execute(self, mode="smoke", tools=None, verify=False):
        log = []
        runner = Runner(self.root, mode, tools=tools, ffmpeg=FF)
        runner.execute(build(validate(self.p, self.root)), report=log.append, verify=verify)
        return [v.split()[1] for v in log if v.startswith("build")]

    def test_invalid_import_is_not_cached(self):
        bad = self.root / "inputs" / "clip.mp4"
        bad.write_bytes(b"invalid media")
        self.p["shots"] = [
            {"id": "s01", "source": "file", "frames": 72, "assets": {"clip": "clip.mp4"}}
        ]
        self.p["cues"] = []
        with self.assertRaisesRegex(Error, "expected .mp4 media"):
            self.execute("live")
        self.assertFalse(self.path("s01.raw", mode="live").exists())

    def test_smoke_and_timeline(self):
        self.assertEqual(len(self.execute()), 13)
        review = read_json(self.path("review", "json"))
        self.assertEqual(review["decoded_frames"], 72)
        self.assertTrue(review["packet_hashes_match"])
        self.assertEqual(review["pcm_samples_per_channel"], 144000)
        with wave.open(str(self.path("mix", "wav")), "rb") as f:
            samples = array.array("h", f.readframes(f.getnframes()))
            if sys.byteorder == "big":
                samples.byteswap()
        left = samples[::2]
        for start in (8000, 80000):
            self.assertEqual(max(map(abs, left[start - 100 : start])), 0)
            self.assertGreater(max(map(abs, left[start : start + 80])), 200)
        self.assertEqual(self.execute(verify=True), [])
        self.p["cues"][1]["start"] += 1
        self.assertEqual(self.execute(), ["c02.fit", "mix", "mux", "review"])
        self.path("mux").write_bytes(b"broken")
        with self.assertRaisesRegex(Error, "mux"):
            self.execute(verify=True)
        self.assertEqual(self.execute(), ["mux"])

    def test_irregular_cut_lengths_and_silence(self):
        self.p["shots"][0]["frames"] = 11
        self.p["shots"][1]["frames"] = 23
        self.p.update(voices={}, cues=[])
        self.execute()
        self.assertEqual(wave_frames(self.path("mix", "wav")), 68000)
        self.assertEqual(read_json(self.path("review", "json"))["decoded_frames"], 34)

    def test_overlong_line_stops_at_fit(self):
        self.p["cues"][0]["end"] = 5
        with self.assertRaisesRegex(Error, "exceeds slot"):
            self.execute()
        self.assertFalse(self.path("mux").exists())
        self.assertTrue(self.path("lock").exists())
        self.p["cues"][0]["end"] = 20
        self.assertEqual(self.execute()[0], "c01.fit")

    def test_real_handoff_and_gate(self):
        self.execute()
        inputs = self.root / "inputs"
        for node, target in (("s01.raw", "source.mp4"), ("c01.take", "take.wav")):
            shutil.copyfile(self.path(node, target.split(".")[1]), inputs / target)
        self.p["shots"] = [
            {"id": "s01", "source": "file", "frames": 48, "assets": {"clip": "source.mp4"}}
        ]
        self.p["cues"] = [dict(self.p["cues"][0], recording="take.wav")]
        self.p["beds"] = {"ambience": "take.wav"}
        self.p["checks"] = {"speech": True, "sync": True}
        with self.assertRaisesRegex(Error, "missing tool"):
            self.execute("live")
        tools = self.root / "tools.json"
        check = self.root / "gate.py"
        cmd = {"argv": [sys.executable, str(check)], "revision": "test"}
        write_json(tools, {"version": 1, "tools": {"speech": cmd, "sync": cmd}})
        template = (
            "import json,sys\nfrom pathlib import Path\n"
            "q=json.loads(Path(sys.argv[-1]).read_text('utf8'))\n"
            "Path(q['output']).write_text(json.dumps({'pass': CHECK}), encoding='utf8')\n"
        )
        check.write_text(template.replace("CHECK", "False"), encoding="utf8")
        with self.assertRaisesRegex(Error, "c01.speech: QC rejected"):
            self.execute("live", tools)
        self.assertFalse(self.path("mix", "wav", "live").exists())
        check.write_text(template.replace("CHECK", "q['stage'] == 'speech'"), encoding="utf8")
        with self.assertRaisesRegex(Error, "sync: QC rejected"):
            self.execute("live", tools)
        self.assertFalse(self.path("review", "json", "live").exists())
        before = digest(self.path("lock", mode="live"))
        check.write_text(template.replace("CHECK", "True"), encoding="utf8")
        self.assertEqual(self.execute("live", tools), ["c01.speech", "sync", "review"])
        self.assertEqual(digest(self.path("lock", mode="live")), before)

    def test_detect_different_picture(self):
        self.execute()
        media = Media(FF, self.root, environment(), 60)
        altered = self.root / "new.mp4"
        p = {"width": 128, "height": 80, "fps": 24, "frames": 72}
        media.ff(
            "-f", "lavfi", "-i", "color=red:s=128x80:r=24:d=3", "-bf", 0, "-c:v", "libx264", altered
        )
        with self.assertRaisesRegex(Error, "picture changed"):
            media.review(
                {"picture": altered, "master": self.path("mux"), "audio": self.path("mix", "wav")},
                p,
            )


if __name__ == "__main__":
    unittest.main()
