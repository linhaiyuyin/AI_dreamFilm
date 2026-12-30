"""Local scheduler. Workspaces and trusted tool declarations live outside the checkout."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .media import Media, invoke, samples, wave_frames
from .project import (
    REPO,
    Error,
    asset_path,
    child,
    fields,
    name,
    outside,
    read_json,
    require,
    text,
    write_json,
)

MEDIA = {"conform", "lock", "align", "mix", "mux", "review"}
EXTERNAL = {"reference", "wan", "blender", "enhance", "face", "align", "speech", "mix", "sync"}
IMPORT = {"import_video", "import_audio", "import_image"}
BASIC_ENV = (
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "TEMP",
    "TMP",
    "TMPDIR",
    "HOME",
    "USERPROFILE",
    "LOCALAPPDATA",
    "APPDATA",
    "LANG",
    "LC_ALL",
    "LD_LIBRARY_PATH",
    "SYSTEMDRIVE",
)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def signature(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def command_file(value):
    text(value)
    p = Path(value)
    require(p.is_absolute() and p.is_file(), "use an existing absolute tool path")
    require(p.suffix.lower() not in (".cmd", ".bat"), "use an executable, not a batch file")
    return p


def read_tools(path):
    if not path:
        return {}
    cfg = read_json(outside(path))
    fields(cfg, "version tools")
    require(
        type(cfg["version"]) is int and cfg["version"] == 1 and isinstance(cfg["tools"], dict),
        "expected tools version 1",
    )
    for stage, entry in cfg["tools"].items():
        if stage.startswith("voice."):
            name(stage[6:])
        else:
            require(stage in EXTERNAL, "unknown or protected tool stage")
        fields(entry, "argv revision", "watch env")
        text(entry["revision"])
        argv = entry["argv"]
        require(isinstance(argv, list) and argv, "expected non-empty argv")
        for arg in argv:
            text(arg)
        command_file(argv[0])
        watched = entry.get("watch", [])
        require(isinstance(watched, list), "watch must be a list of absolute files")
        for item in watched:
            command_file(item)
        names = entry.get("env", [])
        require(isinstance(names, list), "env must be a list of variable names")
        for item in names:
            require(
                isinstance(item, str)
                and re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", item)
                and item in os.environ,
                "missing or invalid environment variable",
            )
    return cfg["tools"]


def environment(extra=()):
    env = {k: os.environ[k] for k in (*BASIC_ENV, *extra) if k in os.environ}
    env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    return env


@contextmanager
def exclusive(base):
    """An OS lock is automatically released on a crash."""
    with child(base, "writer.lock").open("a+b") as stream:
        if not stream.tell():
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Error("workspace busy") from exc
        yield


class Runner:
    def __init__(self, root, mode, *, tools=None, ffmpeg=None, timeout=3600):
        self.root, self.mode, self.timeout = outside(root), mode, timeout
        require(mode in ("demo", "smoke", "live"), "unknown mode")
        require(mode == "live" or not tools, "only live runs accept --tools")
        self.tools = read_tools(tools)
        self.ffmpeg = self.ffhash = None
        if mode != "demo":
            exe = ffmpeg or shutil.which("ffmpeg")
            require(exe, "FFmpeg missing, set --ffmpeg to its absolute path")
            self.ffmpeg = command_file(str(exe))
            self.ffhash = digest(self.ffmpeg)
        self.code = signature({f.name: digest(f) for f in (REPO / "dreamfilm").glob("*.py")})
        self.providers = {}

    def provider(self, stage):
        if stage in self.providers:
            return self.providers[stage]
        if self.mode == "demo":
            info = {"kind": "receipt"}
        elif stage in self.tools:
            cfg = self.tools[stage]
            files = {cfg["argv"][0], *cfg.get("watch", [])}
            files.update(v for v in cfg["argv"][1:] if Path(v).is_absolute() and Path(v).is_file())
            info = {
                "kind": "worker",
                "spec": signature(cfg),
                "files": {f: digest(Path(f)) for f in sorted(files)},
            }
        elif stage in IMPORT:
            info = {"kind": "import", "sha256": self.ffhash}
        elif stage in MEDIA:
            info = {"kind": "ffmpeg", "sha256": self.ffhash}
        elif self.mode == "smoke" and (
            stage in ("reference", "wan", "blender") or stage.startswith("voice.")
        ):
            info = {"kind": "signal", "sha256": self.ffhash}
        else:
            raise Error(f"missing tool for {stage}")
        self.providers[stage] = info
        return info

    def doctor(self, nodes):
        for node in nodes:
            self.provider(node.stage)
            for value in node.assets.values():
                asset_path(self.root, value)
        if self.ffmpeg:
            capabilities = invoke(
                [self.ffmpeg, "-hide_banner", "-encoders"],
                self.root,
                environment(),
                self.timeout,
                True,
            )
            require(
                "libx264 " in capabilities and " aac " in capabilities,
                "FFmpeg needs libx264 and aac",
            )

    def perform(self, node, inputs, out, key):
        kind = self.provider(node.stage)["kind"]
        if kind == "receipt":
            write_json(out, {"simulation": True, "key": node.key, "fingerprint": key})
            return
        if kind == "worker":
            cfg = self.tools[node.stage]
            request = out.parent / "request.json"
            write_json(
                request,
                {
                    "version": 1,
                    "key": node.key,
                    "stage": node.stage,
                    "params": node.params,
                    "inputs": {k: str(v) for k, v in inputs.items()},
                    "output": str(out),
                },
            )
            invoke(
                [*cfg["argv"], request], out.parent, environment(cfg.get("env", ())), self.timeout
            )
        elif kind == "import":
            shutil.copyfile(next(iter(inputs.values())), out)
        else:
            media = Media(self.ffmpeg, out.parent, environment(), self.timeout)
            if kind == "signal":
                media.signal(node.stage, node.params, out)
            else:
                media.run(node.stage, node.params, inputs, out)
        require(
            not out.is_symlink()
            and out.is_file()
            and out.stat().st_size > 0
            and out.stat().st_nlink == 1,
            "missing or unsafe worker output",
        )
        if kind in ("worker", "import") and node.ext in ("mp4", "png", "wav"):
            Media(self.ffmpeg, out.parent, environment(), self.timeout).probe(out)
        if node.stage in ("speech", "sync", "review"):
            report = read_json(out)
            require(isinstance(report, dict) and report.get("pass") is True, "QC rejected")
        if node.stage in ("align", "mix"):
            require(wave_frames(out) == samples(node.params), "incorrect PCM length")

    def execute(self, nodes, *, verify=False, report=print):
        self.doctor(nodes)
        parent = child(self.root, ".dreamfilm")
        base = child(parent, self.mode)
        if verify:
            require(base.is_dir(), "no run to verify")
        else:
            base.mkdir(parents=True, exist_ok=True)
        files, hashes, counts = {}, {}, {"built": 0, "cached": 0}
        with exclusive(base):
            for node in nodes:
                try:
                    work = child(base, node.key)
                    if not verify:
                        work.mkdir(exist_ok=True)
                    ext = "json" if self.mode == "demo" else node.ext
                    out = child(work, "result." + ext)
                    receipt = child(work, "receipt.json")
                    inputs = {k: files[v] for k, v in node.deps.items()}
                    values = {k: hashes[v] for k, v in node.deps.items()}
                    for k, path in node.assets.items():
                        inputs[k] = asset_path(self.root, path)
                        values[k] = digest(inputs[k])
                    key = signature(
                        {
                            "core": self.code,
                            "mode": self.mode,
                            "key": node.key,
                            "stage": node.stage,
                            "params": node.params,
                            "inputs": values,
                            "provider": self.provider(node.stage),
                        }
                    )
                    valid = False
                    if receipt.is_file() and out.is_file():
                        try:
                            old = read_json(receipt)
                            valid = (
                                isinstance(old, dict)
                                and old.get("fingerprint") == key
                                and old.get("sha256") == digest(out)
                            )
                        except Error:
                            valid = False
                    if valid:
                        sha = old["sha256"]
                        counts["cached"] += 1
                        report(f"cache  {node.key}")
                    else:
                        require(not verify, "missing, stale or modified result")
                        report(f"build  {node.key}")
                        with tempfile.TemporaryDirectory(dir=work) as temp:
                            result = Path(temp) / out.name
                            self.perform(node, inputs, result, key)
                            sha = digest(result)
                            record = Path(temp) / "receipt.json"
                            write_json(record, {"fingerprint": key, "sha256": sha})
                            os.replace(result, out)
                            os.replace(record, receipt)
                        counts["built"] += 1
                    files[node.key], hashes[node.key] = out, sha
                except Error as exc:
                    raise Error(f"{node.key}: {exc}") from exc
                except (OSError, ValueError) as exc:
                    raise Error(f"{node.key}: invalid result or filesystem error") from exc
        return counts
