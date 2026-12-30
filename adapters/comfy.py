"""Bridge a trusted, reader-owned ComfyUI API graph to the v1 worker protocol.

The service must run on loopback and share local input and output directories.
No graph, model, remote address, API token or node package is bundled.
"""

import argparse
import contextlib
import http.client
import json
import re
import shutil
import tempfile
import time
from pathlib import Path


def call(port, path, payload=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    with contextlib.closing(conn):
        body = None if payload is None else json.dumps(payload).encode()
        conn.request(
            "GET" if body is None else "POST",
            path,
            body,
            headers={"Content-Type": "application/json"},
        )
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"ComfyUI returned HTTP {response.status}")
        return json.loads(response.read())


def bind(graph, mapping, job, staging):
    bindings = mapping["bind"]
    needed = {
        "reference": set(),
        "wan": {"file.image"},
        "enhance": {"file.video"},
        "face": {"file.video", "file.guide"},
    }
    if job["version"] != 1 or job["stage"] not in needed:
        raise ValueError("Wrong stage or protocol")
    if not needed[job["stage"]] <= bindings.keys():
        raise ValueError("Missing input binding")
    seen = set()
    for key, (node, field) in bindings.items():
        dest = graph[str(node)]["inputs"]
        if field not in dest or (node, field) in seen or isinstance(dest[field], list):
            raise ValueError("Bind each scalar widget once and never replace a graph edge")
        seen.add((node, field))
        if key.startswith("file."):
            src = Path(job["inputs"][key[5:]])
            if not re.fullmatch(r"\.[a-zA-Z0-9]{1,8}", src.suffix):
                raise ValueError("A simple file extension is required")
            tmp = staging / (str(len(seen)) + src.suffix)
            shutil.copyfile(src, tmp)
            value = staging.name + "/" + tmp.name
        else:
            value = job["params"][key]
            if type(value) not in (str, int, float, bool):
                raise ValueError("Not a scalar parameter")
        dest[field] = value
    return graph


def fetch(entry, mapping, output_dir, out):
    status = entry.get("status", {})
    if status.get("status_str") != "success" or not status.get("completed"):
        raise RuntimeError("Render failed or was interrupted")
    node, field = mapping["result"]
    items = entry["outputs"][str(node)][field]
    if len(items) != 1 or items[0].get("type") != "output":
        raise ValueError("Select exactly one saved result")
    item = items[0]
    root = output_dir.resolve()
    result = (root / item.get("subfolder", "") / item["filename"]).resolve(strict=True)
    if (
        not result.is_relative_to(root)
        or result.suffix.lower() != out.suffix
        or not result.is_file()
    ):
        raise ValueError("Invalid output path or format")
    shutil.copyfile(result, out)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for param in ("graph", "map", "input-dir", "output-dir"):
        ap.add_argument("--" + param, type=Path, required=True)
    ap.add_argument("--port", type=int, default=8188)
    ap.add_argument("--wait", type=float, default=1800)
    ap.add_argument("request", type=Path)
    args = ap.parse_args()
    if not 0 < args.port <= 65535 or not 0 < args.wait <= 86400:
        raise ValueError("Invalid service options")
    if not all(p.is_absolute() for p in (args.graph, args.map, args.input_dir, args.output_dir)):
        raise ValueError("Use absolute paths")
    job, graph, mapping = (
        json.loads(p.read_text("utf-8-sig")) for p in (args.request, args.graph, args.map)
    )
    with tempfile.TemporaryDirectory(prefix="df_", dir=args.input_dir) as temp:
        prompt = bind(graph, mapping, job, Path(temp))
        reply = call(args.port, "/prompt", {"prompt": prompt})
        pid = reply["prompt_id"]
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", pid):
            raise RuntimeError("Invalid job id")
        until = time.monotonic() + args.wait
        while time.monotonic() < until:
            record = call(args.port, "/history/" + pid)
            if pid in record:
                fetch(record[pid], mapping, args.output_dir, Path(job["output"]))
                return
            time.sleep(1)
        raise TimeoutError("Render did not finish. Check the local queue before retrying.")


if __name__ == "__main__":
    main()
