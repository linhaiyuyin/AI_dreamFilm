"""Strict, data-only project format. No commands are read from a project."""

from __future__ import annotations

import json
import re
from pathlib import Path

RATE = 48_000
REPO = Path(__file__).resolve().parents[1]
NAME = re.compile(r"[a-z][a-z0-9_]{0,39}\Z")
DEVICE = re.compile(r"(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?$", re.I)


class Error(Exception):
    """An actionable diagnostic safe to show at the CLI."""


def require(ok, message):
    if not ok:
        raise Error(message)


def _entries(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def read_json(path):
    try:
        return json.loads(path.read_text("utf-8-sig"), object_pairs_hook=_entries)
    except (OSError, ValueError, RecursionError) as exc:
        raise Error(f"cannot read JSON: {path.name}") from exc


def write_json(path, data):
    with path.open("w", encoding="utf-8", newline="\n") as file:
        json.dump(data, file, ensure_ascii=False, indent=2, allow_nan=False)
        file.write("\n")


def outside(path):
    resolved = path.expanduser().resolve()
    require(not resolved.is_relative_to(REPO), "keep private work outside this checkout")
    return resolved


def child(root, name):
    """Refuse links / junctions in all components used for writes."""
    path = root / name
    require(not path.is_symlink() and path.resolve() == path, "unsafe workspace link")
    return path


def asset_path(root, name, *, exists=True):
    require(isinstance(name, str), "input path must be a string")
    parts = name.split("/")
    require(
        all(
            part
            and not part.endswith((".", " "))
            and not DEVICE.fullmatch(part)
            and not re.search(r'[<>:"|?*\\\x00-\x1f]', part)
            for part in parts
        ),
        "use relative input paths with / and no parent links",
    )
    path = child(root, "inputs")
    for part in parts:
        path = child(path, part)
    if exists:
        require(path.is_file() and path.stat().st_size > 0, "missing or empty input in inputs/")
    return path


def name(value):
    require(
        isinstance(value, str) and NAME.fullmatch(value) and not DEVICE.fullmatch(value),
        "expected a portable lowercase identifier",
    )
    return value


def text(value):
    require(
        isinstance(value, str) and value.strip() and "\x00" not in value, "expected non-empty text"
    )


def fields(obj, required, optional=""):
    keys = set(required.split())
    require(
        isinstance(obj, dict) and keys <= obj.keys() <= keys | set(optional.split()),
        f"expected fields [{required}], optional [{optional}]",
    )


def number(value, low=0, high=2**31 - 1):
    require(type(value) is int and low <= value <= high, f"expected integer {low}..{high}")


def sample():
    """Small original timing fixture. Never copy an episode into the source tree."""
    return {
        "version": 1,
        "fps": 24,
        "size": [640, 360],
        "shots": [
            {
                "id": "s01",
                "source": "wan",
                "frames": 48,
                "seed": 10,
                "brief": "Wide view, moving left to right",
                "out": {"direction": "right"},
            },
            {
                "id": "s02",
                "source": "blender",
                "frames": 24,
                "seed": 11,
                "brief": "Cut to the moving object",
                "in": {"direction": "right"},
            },
        ],
        "voices": {"a": {"engine": "voxcpm2"}, "b": {"engine": "qwen"}},
        "cues": [
            {"id": "c01", "role": "a", "start": 4, "end": 24, "text": "准备好了吗？"},
            {
                "id": "c02",
                "role": "b",
                "start": 40,
                "end": 66,
                "text": "开始吧。",
                "marks": [42, 55],
            },
        ],
        "beds": {},
        "checks": {"speech": False, "sync": False},
    }


def init(root):
    root.mkdir(parents=True, exist_ok=True)
    require(not any(root.iterdir()), "init needs an empty directory")
    child(root, "inputs").mkdir()
    write_json(child(root, "project.json"), sample())


def validate(project, root):
    fields(project, "version fps size shots voices cues", "beds checks")
    number(project["version"], 1, 1)
    fps = project["fps"]
    number(fps, 1, 120)
    require(RATE % fps == 0, "fps must divide 48000 exactly")
    size = project["size"]
    require(isinstance(size, list) and len(size) == 2, "expected [width, height]")
    for v in size:
        number(v, 16, 8192)
        require(v % 2 == 0, "use even dimensions")
    checks = project.get("checks", {})
    fields(checks, "", "sync speech")
    require(all(type(v) is bool for v in checks.values()), "checks must be booleans")

    def paths(mapping):
        require(isinstance(mapping, dict), "expected named inputs")
        for key, value in mapping.items():
            name(key)
            asset_path(root, value, exists=False)

    paths(project.get("beds", {}))
    require(isinstance(project["shots"], list) and project["shots"], "shots required")
    ids, previous, length = set(), {}, 0
    for shot in project["shots"]:
        fields(shot, "id source frames", "brief seed assets in out enhance face")
        sid = name(shot["id"])
        require(sid not in ids, "duplicate shot id")
        ids.add(sid)
        require(shot["source"] in ("wan", "blender", "file"), "unknown source")
        number(shot["frames"], 1)
        length += shot["frames"]
        number(shot.get("seed", 0), high=2**63 - 1)
        if "brief" in shot:
            text(shot["brief"])
        paths(shot.get("assets", {}))
        if shot["source"] == "file":
            require("clip" in shot.get("assets", {}), "file source needs assets.clip")
        require(type(shot.get("enhance", False)) is bool, "enhance must be boolean")
        if "face" in shot:
            fields(shot["face"], "guide", "actor")
            asset_path(root, shot["face"]["guide"], exists=False)
            if "actor" in shot["face"]:
                name(shot["face"]["actor"])
        for state in (shot.get("in", {}), shot.get("out", {})):
            require(isinstance(state, dict), "expected shot state")
            for k, v in state.items():
                name(k)
                text(v)
        for k, v in shot.get("in", {}).items():
            require(previous.get(k, v) == v, f"{sid}: continuity conflict for {k}")
        previous = shot.get("out", {})

    voices = project["voices"]
    require(isinstance(voices, dict), "expected voices object")
    for key, voice in voices.items():
        name(key)
        fields(voice, "engine", "reference transcript seed")
        if "transcript" in voice:
            require("reference" in voice, "transcript requires reference")
            text(voice["transcript"])
        number(voice.get("seed", 0))
        name(voice["engine"])
        if "reference" in voice:
            asset_path(root, voice["reference"], exists=False)

    require(isinstance(project["cues"], list), "expected list of cues")
    ends = {}
    for cue in project["cues"]:
        fields(cue, "id role start end text", "direction marks recording")
        cid, role = name(cue["id"]), name(cue["role"])
        require(cid not in ids and role in voices, "duplicate id or unknown role")
        ids.add(cid)
        text(cue["text"])
        if "direction" in cue:
            text(cue["direction"])
        if "recording" in cue:
            asset_path(root, cue["recording"], exists=False)
        start, end = cue["start"], cue["end"]
        number(start, 0, length - 1)
        number(end, start + 1, length)
        require(start >= ends.get(role, 0), f"{cid}: same-role overlap or out of order")
        ends[role] = end
        marks = cue.get("marks", [])
        require(isinstance(marks, list), "expected mark frames")
        last = start - 1
        for mark in marks:
            number(mark, last + 1, end - 1)
            last = mark
    require(
        project["cues"] or not any(checks.values()), "speech/sync checks require at least one cue"
    )
    return project
