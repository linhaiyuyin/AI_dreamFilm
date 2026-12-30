"""FFmpeg bindings for the portable H.264 + stereo reference delivery profile."""

from __future__ import annotations

import csv
import hashlib
import os
import shutil
import subprocess
import wave
from fractions import Fraction
from pathlib import Path

from .project import RATE, Error, require, write_json


def invoke(argv, cwd, env, timeout, capture=False):
    """Never replay a vendor's stderr, which may contain prompts, paths or credentials."""
    try:
        result = subprocess.run(
            [str(v) for v in argv],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise Error("process timed out") from exc
    except (OSError, ValueError) as exc:
        raise Error("cannot start executable") from exc
    require(result.returncode == 0, f"process exited {result.returncode}")
    if capture:
        return result.stdout.decode("utf-8", "replace")


def wave_frames(path):
    try:
        with wave.open(str(path), "rb") as f:
            require(
                (f.getnchannels(), f.getframerate(), f.getsampwidth()) == (2, RATE, 2),
                "expected 48 kHz stereo PCM16 WAV",
            )
            n = f.getnframes()
            require(n > 0, "empty audio")
            f.setpos(n - 1)
            require(len(f.readframes(1)) == 4, "truncated WAV")
            return n
    except (wave.Error, EOFError) as exc:
        raise Error("invalid WAV") from exc


def samples(p):
    return (p["frames"] if "frames" in p else p["end"] - p["start"]) * (RATE // p["fps"])


class Media:
    def __init__(self, exe, cwd, env, timeout):
        self.exe, self.cwd, self.env, self.timeout = exe, cwd, env, timeout

    def ff(self, *args, capture=False):
        return invoke(
            [self.exe, "-nostdin", "-v", "error", "-xerror", "-y", *args],
            self.cwd,
            self.env,
            self.timeout,
            capture,
        )

    def probe(self, path):
        """Reject mislabelled or unreadable handoffs before caching a successful job."""
        with path.open("rb") as src:
            head = src.read(12)
        valid = {
            ".png": head.startswith(b"\x89PNG\r\n\x1a\n"),
            ".mp4": head[4:8] == b"ftyp",
            ".wav": head[:4] in (b"RIFF", b"RF64") and head[8:12] == b"WAVE",
        }
        require(valid.get(path.suffix), f"expected {path.suffix} media")
        kind = "a" if path.suffix == ".wav" else "v"
        self.ff(
            "-abort_on",
            "empty_output",
            "-protocol_whitelist",
            "file",
            "-i",
            path,
            "-map",
            "0:" + kind + ":0",
            "-frames:" + kind,
            1,
            "-f",
            "null",
            "-",
        )

    def hashes(self, clip, kind):
        # Look at exact encoded packets for the lock, decoded frames for technical QC.
        options = {
            "packets": ("-map", "0:v:0", "-c:v", "copy"),
            "frames": ("-map", "0:v:0", "-fps_mode", "passthrough", "-c:v", "rawvideo"),
            "audio": ("-map", "0:a:0", "-c:a", "pcm_s16le"),
        }
        raw = self.ff(
            "-i", clip, *options[kind], "-f", "framehash", "-hash", "sha256", "-", capture=True
        )
        meta, rows = {}, []
        for line in raw.splitlines():
            if line.startswith("#"):
                key, sep, value = line[1:].partition(" 0: ")
                if sep:
                    meta[key] = value.strip()
                continue
            row = next(csv.reader([line], skipinitialspace=True))
            require(len(row) >= 6 and row[0] == "0", "unexpected framehash row")
            rows.append((int(row[1]), int(row[2]), int(row[3]), row[5].strip()))
        require(rows and "tb" in meta, "empty track or missing time base")
        return meta, rows

    def check_video(self, clip, p):
        meta, rows = self.hashes(clip, "packets")
        require(meta.get("dimensions") == f"{p['width']}x{p['height']}", "resolution mismatch")
        require(meta.get("codec_id") == "h264", "expected H.264")
        require(len(rows) == p["frames"], "wrong frame count, check the source duration")
        step = Fraction(1, p["fps"])
        tb = Fraction(meta["tb"])
        for i, (dts, pts, duration, _) in enumerate(rows):
            require(
                dts == pts and pts * tb == i * step and duration * tb == step,
                f"non-CFR packet or incorrect timestamp at frame {i}",
            )
        return rows

    def review(self, inputs, p):
        picture = self.check_video(inputs["picture"], p)
        master = self.check_video(inputs["master"], p)
        require([r[3] for r in picture] == [r[3] for r in master], "picture changed during mux")
        _, decoded = self.hashes(inputs["master"], "frames")
        require(len(decoded) == p["frames"], "decoded frame count mismatch")
        expected = samples(p)
        require(wave_frames(inputs["audio"]) == expected, "PCM length mismatch")
        meta, audio = self.hashes(inputs["master"], "audio")
        require(
            meta.get("sample_rate") == str(RATE)
            and meta.get("channel_layout_name") == "stereo"
            and Fraction(meta["tb"]) == Fraction(1, RATE),
            "unexpected audio format",
        )
        position = 0
        for _, pts, duration, _ in audio:
            require(pts == position and duration > 0, "audio gap or offset")
            position += duration
        require(0 <= position - expected < 1024, "unexpected AAC padding or duration")
        return {
            "pass": True,
            "decoded_frames": len(decoded),
            "fps": p["fps"],
            "pcm_samples_per_channel": expected,
            "aac_padding_samples": position - expected,
            "packet_hashes_match": True,
            "video_sha256": hashlib.sha256("".join(r[3] for r in picture).encode()).hexdigest(),
        }

    def signal(self, stage, p, out):
        """Diagnostic test patterns and non-musical tones, never a model fallback."""
        if stage.startswith("voice."):
            hz = 660 if p["role"] == "a" else 880
            self.ff(
                "-f",
                "lavfi",
                "-i",
                f"sine=f={hz}:r={RATE}:d=0.15",
                "-af",
                "afade=t=out:st=0.1:d=0.05",
                "-c:a",
                "pcm_s16le",
                out,
            )
        elif stage == "reference":
            self.ff("-f", "lavfi", "-i", "smptebars=s=320x180", "-frames:v", 1, out)
        else:
            source = "testsrc2" if stage == "wan" else "testsrc"
            pattern = f"{source}=s={p['width']}x{p['height']}:r={p['fps']}"
            self.ff(
                "-f",
                "lavfi",
                "-i",
                pattern,
                "-frames:v",
                p["frames"],
                "-an",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                out,
            )

    def conform(self, src, p, out):
        w, h, fps = p["width"], p["height"], p["fps"]
        chain = (
            f"fps={fps},scale={w}:{h}:force_original_aspect_ratio=decrease:"
            f"force_divisible_by=2,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1"
        )
        self.ff(
            "-i",
            src,
            "-map",
            "0:v:0",
            "-vf",
            chain,
            "-frames:v",
            p["frames"],
            "-map_metadata",
            -1,
            "-an",
            "-c:v",
            "libx264",
            "-crf",
            16,
            "-bf",
            0,
            "-pix_fmt",
            "yuv420p",
            out,
        )
        self.check_video(out, p)

    def lock(self, inputs, p, out):
        # Only controlled basenames go into the concat file (also on Windows).
        playlist = []
        for i, sid in enumerate(p["order"]):
            item = self.cwd / f"cut{i:05}.mp4"
            try:
                os.link(inputs[sid], item)
            except OSError:
                shutil.copyfile(inputs[sid], item)
            meta, packets = self.hashes(item, "packets")
            duration = sum(r[2] for r in packets) * Fraction(meta["tb"])
            playlist.extend([f"file {item.name}", f"duration {float(duration):.9f}"])
        (self.cwd / "cuts.txt").write_text("\n".join(playlist) + "\n", encoding="ascii")
        self.ff(
            "-f",
            "concat",
            "-safe",
            1,
            "-i",
            "cuts.txt",
            "-map",
            "0:v:0",
            "-map_metadata",
            -1,
            "-an",
            "-c:v",
            "copy",
            out,
        )
        self.check_video(out, p)

    def align(self, take, p, out):
        # A guard, not an aligner. Never accelerate or truncate speech implicitly.
        dry = self.cwd / "dry.wav"
        self.ff("-i", take, "-map", "0:a:0", "-ar", RATE, "-ac", 2, "-c:a", "pcm_s16le", dry)
        n = samples(p)
        require(wave_frames(dry) <= n, "take exceeds slot, retake or configure align")
        self.ff("-i", dry, "-af", f"apad=whole_len={n}", "-c:a", "pcm_s16le", out)

    def mix(self, inputs, p, out):
        n = samples(p)
        argv, filters, labels = [], [], []

        def track(path: Path, delay: int):
            i = len(labels)
            argv.extend(["-i", path])
            filters.append(
                f"[{i}:a:0]aresample={RATE},aformat=channel_layouts=stereo,"
                f"asetpts=PTS-STARTPTS,adelay={delay}S:all=1[a{i}]"
            )
            labels.append(f"[a{i}]")

        for slot in p["slots"]:
            track(inputs["line_" + slot["id"]], slot["start"] * (RATE // p["fps"]))
        for key in p["beds"]:
            track(inputs[key], 0)
        if not labels:
            argv.extend(["-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=stereo"])
            labels.append("[0:a:0]")
        filters.append(
            "".join(labels) + f"amix=inputs={len(labels)}:normalize=0,"
            f"apad=whole_len={n},atrim=end_sample={n},"
            "alimiter=limit=0.95:level=0:latency=1[m]"
        )
        # Use a file to avoid shell quoting and long filter expressions on Windows.
        graph = self.cwd / "mix.txt"
        graph.write_text(";\n".join(filters), "ascii")
        self.ff(
            *argv,
            "-/filter_complex",
            graph,
            "-map",
            "[m]",
            "-ar",
            RATE,
            "-ac",
            2,
            "-c:a",
            "pcm_s16le",
            out,
        )

    def run(self, stage, p, inputs, out):
        if stage == "conform":
            self.conform(inputs["video"], p, out)
        elif stage == "lock":
            self.lock(inputs, p, out)
        elif stage == "align":
            self.align(inputs["take"], p, out)
        elif stage == "mix":
            self.mix(inputs, p, out)
        elif stage == "mux":
            self.ff(
                "-i",
                inputs["video"],
                "-i",
                inputs["audio"],
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-map_metadata",
                -1,
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
                out,
            )
        elif stage == "review":
            write_json(out, self.review(inputs, p))
        else:
            raise Error("unsupported media stage")
