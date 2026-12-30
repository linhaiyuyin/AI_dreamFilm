"""Review the staged Git snapshot. Never reads untracked files or prints matched values."""

from __future__ import annotations

import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = frozenset(
    [
        ".gitattributes",
        ".gitignore",
        "LICENSE",
        "README.md",
        "adapters/blender.py",
        "adapters/comfy.py",
        "adapters/speech.py",
        "adapters/voice.py",
        "docs/adapters.md",
        "docs/architecture.svg",
        "docs/workflow.md",
        "dreamfilm/__init__.py",
        "dreamfilm/__main__.py",
        "dreamfilm/graph.py",
        "dreamfilm/media.py",
        "dreamfilm/project.py",
        "dreamfilm/runner.py",
        "tests/test_media.py",
        "tests/test_project.py",
        "tests/test_workers.py",
        "tools/check_release.py",
    ]
)

# Conservative tripwires only. Always review source, commit metadata and history by hand.
RULES = {
    "home directory": r"(?i)(?:[A-Z]:[\\/](?:users|documents and settings)[\\/]|/(?:home|Users)/[^/ \n]+/)",
    "private key": r"-{5}BEGIN (?:[A-Z]+ )*PRIVATE KEY-{5}",
    "credential URL": r"(?i)https?://[^\s/@]+@",
    "token": r"(?i)\b(?:github_pat_|gh[pousr]_|sk-|hf_|xox[baprs]-)[a-z0-9_-]{18,}",
    "assigned secret": r"""(?ix)\b(?:password|passwd|api[_-]?key|access[_-]?token|secret)
        ["']?\s*[:=]\s*["'][^"'\s]{6,}["']""",
    "authorization header": r"(?i)\bbearer\s+[a-z0-9._-]{10,}",
    "email": r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}",
    "encoded file": r"(?i)data:[^;\s]{1,80};base64,",
}


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def inspect(path, raw):
    if len(raw) > 256 * 1024 or b"\0" in raw or b"\r" in raw:
        return ["unexpected size, binary data or line endings"]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return ["not UTF-8"]
    issues = [key for key, pattern in RULES.items() if re.search(pattern, text)]
    if path.endswith(".svg"):
        allowed = {"svg", "title", "desc", "style", "defs", "marker", "path", "rect", "text", "g"}
        try:
            doc = ET.fromstring(text)
            for node in doc.iter():
                if node.tag.rsplit("}", 1)[-1] not in allowed:
                    issues.append("unexpected SVG element")
                if any(k.lower().startswith("on") or "href" in k.lower() for k in node.attrib):
                    issues.append("active SVG attribute")
        except ET.ParseError:
            issues.append("invalid SVG")
        if re.search(r"(?i)@import|url\(\s*[^#]|<!DOCTYPE|<\?xml-stylesheet", text):
            issues.append("external SVG resource")
    return issues


def main():
    rows = git("ls-files", "--stage", "-z").split(b"\0")
    files = {}
    for row in filter(None, rows):
        meta, name = row.split(b"\t", 1)
        mode, sha, stage = meta.split()
        if mode != b"100644" or stage != b"0":
            sys.exit("Only regular text files at stage zero are allowed.")
        files[name.decode("utf8")] = sha.decode("ascii")
    if set(files) != PUBLIC:
        sys.exit(
            f"Unexpected files: {len(set(files) - PUBLIC)}, missing: {len(PUBLIC - set(files))}. "
            "Review the Git index and the explicit allowlist."
        )
    failed = False
    for path, sha in sorted(files.items()):
        for issue in inspect(path, git("cat-file", "blob", sha)):
            print(f"BLOCK {path}: {issue}", file=sys.stderr)
            failed = True
    if failed:
        return 1
    print(f"Staged snapshot OK: {len(files)} permitted UTF-8 files. Manual review still required.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
