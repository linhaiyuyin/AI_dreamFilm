import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from adapters.comfy import bind, fetch
from adapters.speech import distance, normalize
from dreamfilm.graph import build
from dreamfilm.media import invoke
from dreamfilm.project import Error, sample, write_json
from dreamfilm.runner import Runner, environment, read_tools


class WorkerTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(prefix="df test ")
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve()
        self.cfg = self.root / "tools.json"
        self.worker = self.root / "job.py"
        self.tools = {
            "version": 1,
            "tools": {
                "reference": {"argv": [sys.executable, str(self.worker)], "revision": "v1"},
            },
        }
        write_json(self.cfg, self.tools)

    def test_restricted_environment(self):
        with patch.dict(os.environ, {"DF_TEST_VALUE": "synthetic"}):
            self.assertNotIn("DF_TEST_VALUE", environment())
            self.assertEqual(environment(["DF_TEST_VALUE"])["DF_TEST_VALUE"], "synthetic")

    def test_reject_unsigned_settings(self):
        for entry in (
            {"argv": ["tool"], "revision": "v1"},
            {"argv": [sys.executable]},
            {"argv": [sys.executable], "revision": "v1", "env": {"x": "y"}},
            {"argv": [sys.executable], "revision": "v1", "shell": True},
        ):
            self.tools["tools"]["reference"] = entry
            write_json(self.cfg, self.tools)
            with self.assertRaises(Error):
                read_tools(self.cfg)
        write_json(
            self.cfg,
            {"version": 1, "tools": {"review": {"argv": [sys.executable], "revision": "x"}}},
        )
        with self.assertRaises(Error):
            read_tools(self.cfg)

    def test_failed_worker_leaves_no_receipt(self):
        self.worker.write_text("raise SystemExit(3)", encoding="utf8")
        # Replace only preflight to test the worker protocol without installing FFmpeg.
        root = self.root
        runner = Runner(root, "live", tools=self.cfg, ffmpeg=sys.executable)
        with patch.object(runner, "doctor"), self.assertRaisesRegex(Error, "process exited 3"):
            runner.execute(build(sample(), "s01.ref"), report=lambda s: None)
        work = root / ".dreamfilm" / "live" / "s01.ref"
        self.assertEqual(list(work.iterdir()), [])

    def test_worker_request_and_cache(self):
        self.worker.write_text(
            "from pathlib import Path\nimport sys, json\n"
            "q=json.loads(Path(sys.argv[-1]).read_text('utf-8'))\n"
            "assert q['version']==1 and q['stage']=='reference' and not q['inputs']\n"
            "Path(q['output']).write_bytes(b'unit test')\n",
            encoding="utf8",
        )
        nodes = build(sample(), "s01.ref")

        def run():
            runner = Runner(self.root, "live", tools=self.cfg, ffmpeg=sys.executable)
            with patch.object(runner, "doctor"), patch("dreamfilm.runner.Media.probe"):
                return runner.execute(nodes, report=lambda s: None)["built"]

        self.assertEqual(run(), 1)
        self.assertEqual(run(), 0)
        self.tools["tools"]["reference"]["revision"] = "v2"
        write_json(self.cfg, self.tools)
        self.assertEqual(run(), 1)
        with self.worker.open("a") as f:
            f.write("# updated\n")
        self.assertEqual(run(), 1)
        self.assertFalse(list(self.root.rglob("request.json")))

    def test_timeout(self):
        with self.assertRaisesRegex(Error, "timed out"):
            invoke(
                [sys.executable, "-c", "import time; time.sleep(5)"], self.root, environment(), 0.1
            )

    def test_comfy_bind(self):
        job = {
            "version": 1,
            "stage": "wan",
            "params": {"seed": 33},
            "inputs": {"image": str(self.root / "x.png")},
        }
        graph = {"1": {"inputs": {"image": "", "seed": 0, "edge": ["2", 0]}}}
        staging = self.root / "staging"
        staging.mkdir()
        (self.root / "x.png").write_bytes(b"test")
        mapping = {"bind": {"file.image": ["1", "image"], "seed": ["1", "seed"]}}
        bound = bind(graph, mapping, job, staging)
        self.assertEqual(bound["1"]["inputs"]["seed"], 33)
        self.assertEqual(bound["1"]["inputs"]["image"], "staging/1.png")
        self.assertEqual((staging / "1.png").read_bytes(), b"test")
        with self.assertRaises(ValueError):
            bind(graph, {"bind": {}}, job, staging)
        mapping["bind"]["seed"][1] = "edge"
        with self.assertRaises(ValueError):
            bind(graph, mapping, job, staging)

    def test_comfy_output_confined(self):
        folder = self.root / "saved"
        folder.mkdir()
        (self.root / "elsewhere.png").write_bytes(b"no")
        item = {"filename": "../elsewhere.png", "type": "output"}
        entry = {
            "status": {"status_str": "success", "completed": True},
            "outputs": {"2": {"images": [item]}},
        }
        out = self.root / "result.png"
        mapping = {"result": ["2", "images"]}
        with self.assertRaises(ValueError):
            fetch(entry, mapping, folder, out)
        (folder / "ok.png").write_bytes(b"ok")
        item["filename"] = "ok.png"
        fetch(entry, mapping, folder, out)
        self.assertEqual(out.read_bytes(), b"ok")

    def test_asr_distance(self):
        self.assertEqual(normalize("Ａ，Ｂ。 你好！"), "ab你好")
        self.assertEqual(distance("你好", "你们好"), 1)
        self.assertEqual(distance("测试", "是"), 2)
        self.assertEqual(distance("你好", ""), 2)


if __name__ == "__main__":
    unittest.main()
