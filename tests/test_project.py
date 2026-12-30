import copy
import json
import os
import tempfile
import unittest
from pathlib import Path

from dreamfilm.graph import build
from dreamfilm.project import REPO, Error, init, outside, read_json, sample, validate
from dreamfilm.runner import Runner, exclusive


class ProjectTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        init(self.root)
        self.p = sample()

    def graph(self):
        return build(validate(self.p, self.root))

    def test_graph_and_barriers(self):
        nodes = {n.key: n for n in self.graph()}
        self.assertEqual(len(nodes), 13)
        self.assertEqual(nodes["s01.raw"].deps, {"image": "s01.ref"})
        self.assertEqual(nodes["lock"].params["order"], ["s01", "s02"])
        self.assertEqual(nodes["c01.take"].after, ("lock",))
        self.assertEqual(nodes["c01.take"].deps, {})
        self.assertNotIn("marks", nodes["c02.take"].params)
        self.assertEqual(nodes["c02.fit"].params["marks"], [42, 55])
        self.assertEqual(nodes["mix"].params["slots"][1]["start"], 40)
        self.assertNotIn(
            "准备", json.dumps([n.describe() for n in nodes.values()], ensure_ascii=False)
        )

    def test_optional_paths(self):
        self.p["shots"][0].update(
            assets={"reference": "picture.png"},
            enhance=True,
            face={"actor": "a", "guide": "guide.wav"},
        )
        self.p["checks"].update(speech=True, sync=True)
        self.p["cues"][1]["recording"] = "read.wav"
        g = {n.key: n for n in self.graph()}
        self.assertEqual(g["s01.ref"].stage, "import_image")
        self.assertEqual(g["s01.face"].deps, {"video": "s01.enhance"})
        self.assertEqual(g["s01.cut"].deps, {"video": "s01.face"})
        self.assertEqual(g["c02.take"].stage, "import_audio")
        self.assertEqual(g["mix"].after, ("c01.speech", "c02.speech"))
        self.assertEqual(g["review"].deps["sync"], "sync")

    def test_partial_graph(self):
        self.assertEqual(len(build(self.p, "lock")), 6)
        keys = [n.key for n in build(self.p, "c01.fit")]
        self.assertIn("lock", keys)
        self.assertNotIn("c02.take", keys)
        with self.assertRaises(Error):
            build(self.p, "absent")

    def test_input_rejections(self):
        for change in (
            lambda p: p.update(fps=29),
            lambda p: p.update(fps=True),
            lambda p: p.update(size=[641, 360]),
            lambda p: p["shots"][1].update(id="s01"),
            lambda p: p["shots"][0].update(frames=0),
            lambda p: p["shots"][0].update(source="file"),
            lambda p: p["shots"][0].update(brief=None),
            lambda p: p["shots"][0]["out"].update(direction="left"),
            lambda p: p["cues"][0].update(role="unknown"),
            lambda p: p["cues"][0].update(start=-1),
            lambda p: p["cues"][0].update(end=73),
            lambda p: p["cues"][0].update(text=" "),
            lambda p: p["cues"][1].update(marks=[41, 41]),
            lambda p: p["cues"][1].update(marks=[66]),
            lambda p: p["cues"][1].update(start=12, role="a"),
            lambda p: p["voices"]["a"].update(engine="../bad"),
            lambda p: p["checks"].update(sync="off"),
            lambda p: p.update(command=["bad"]),
            lambda p: p["shots"][0].update(argv=[]),
            lambda p: p["shots"][0].update(id="con"),
            lambda p: p["cues"][0].update(id="s01"),
        ):
            p = copy.deepcopy(self.p)
            change(p)
            with self.subTest(change=change), self.assertRaises(Error):
                validate(p, self.root)

    def test_multiple_speakers_can_overlap(self):
        self.p["cues"][1]["start"] = 12
        self.graph()

    def test_file_boundary(self):
        for path in (
            "",
            "../outside",
            "a/../x",
            "a//b",
            "/absolute",
            "C:/absolute",
            r"root\bad",
            "name:stream",
            "aux.wav",
            "a/./b",
            "x. /x",
        ):
            self.p["beds"] = {"ambience": path}
            with self.subTest(path=path), self.assertRaises(Error):
                self.graph()
        with self.assertRaises(Error):
            outside(REPO / "outputs")
        with self.assertRaises(Error):
            init(self.root)

    def test_duplicate_json_keys(self):
        p = self.root / "bad.json"
        p.write_text('{"fps":24,"fps":30}', encoding="utf-8")
        with self.assertRaises(Error):
            read_json(p)

    def test_reject_workspace_link(self):
        link = self.root / ".dreamfilm"
        try:
            if os.name == "nt":
                import _winapi

                _winapi.CreateJunction(str(self.root / "inputs"), str(link))
            else:
                link.symlink_to(self.root / "inputs", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("OS denied symlink creation")
        with self.assertRaises(Error):
            Runner(self.root, "demo").execute(self.graph(), report=lambda s: None)
        self.assertFalse(any((self.root / "inputs").iterdir()))

    def test_workspace_lock(self):
        with exclusive(self.root), self.assertRaises(Error), exclusive(self.root):
            self.fail("two writers")

    def simulate(self, verify=False):
        log = []
        Runner(self.root, "demo").execute(self.graph(), verify=verify, report=log.append)
        return [entry.split()[1] for entry in log if entry.startswith("build")]

    def test_edit_one_line(self):
        self.assertEqual(len(self.simulate()), 13)
        self.assertEqual(self.simulate(verify=True), [])
        self.p["cues"][0]["text"] = "再来一次。"
        with self.assertRaisesRegex(Error, "c01.take"):
            self.simulate(verify=True)
        self.assertEqual(self.simulate(), ["c01.take", "c01.fit", "mix", "mux", "review"])

    def test_change_only_timing(self):
        self.simulate()
        self.p["cues"][0]["start"] = 6
        self.assertEqual(self.simulate(), ["c01.fit", "mix", "mux", "review"])

    def test_shot_change_preserves_takes(self):
        self.simulate()
        self.p["shots"][1]["seed"] += 1
        self.assertEqual(self.simulate(), ["s02.raw", "s02.cut", "lock", "mux", "review"])

    def test_repair_tampering(self):
        self.simulate()
        path = self.root / ".dreamfilm" / "demo" / "lock"
        (path / "result.json").write_bytes(b"changed")
        with self.assertRaisesRegex(Error, "lock"):
            self.simulate(verify=True)
        self.assertEqual(self.simulate(), ["lock"])
        (path / "receipt.json").write_bytes(b"{")
        self.assertEqual(self.simulate(), ["lock"])

    def test_reference_content_invalidates_one_voice(self):
        self.p["voices"]["a"]["reference"] = "ref.wav"
        with self.assertRaises(Error):
            self.simulate()
        ref = self.root / "inputs" / "ref.wav"
        ref.write_bytes(b"first")
        self.simulate()
        ref.write_bytes(b"second")
        self.assertEqual(self.simulate(), ["c01.take", "c01.fit", "mix", "mux", "review"])


if __name__ == "__main__":
    unittest.main()
