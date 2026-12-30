"""Run with python -m dreamfilm from the checkout."""

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .graph import build
from .project import Error, child, init, outside, read_json, require, validate
from .runner import Runner


def parser():
    cli = argparse.ArgumentParser(prog="python -m dreamfilm", description=__doc__)
    cli.add_argument("--version", action="version", version=__version__)
    sub = cli.add_subparsers(dest="action", required=True)
    for action, help_text in (
        ("init", "create an external project in an empty directory"),
        ("plan", "show data edges and ordering barriers"),
        ("demo", "run the graph with JSON receipts only"),
        ("smoke", "exercise real FFmpeg with generated test signals"),
        ("doctor", "check local paths and required providers"),
        ("run", "run production jobs using explicitly configured providers"),
        ("verify", "rehash artifacts and compare with the current plan"),
    ):
        cmd = sub.add_parser(action, help=help_text)
        cmd.add_argument("project", type=Path, help="directory outside the checkout")
        cmd.set_defaults(mode={"demo": "demo", "smoke": "smoke"}.get(action, "live"))
        if action != "init":
            cmd.add_argument("--to", metavar="NODE", help="stop at this node and its prerequisites")
        if action == "plan":
            cmd.add_argument("--json", action="store_true", help="machine-readable wiring")
        if action in ("doctor", "verify"):
            cmd.add_argument("--mode", choices=("demo", "smoke", "live"), default="live")
        if action in ("doctor", "run", "verify"):
            cmd.add_argument("--tools", type=Path, help="trusted local tool configuration")
        if action not in ("init", "plan", "demo"):
            cmd.add_argument("--ffmpeg", type=Path, help="absolute path, otherwise search PATH")
            cmd.add_argument("--timeout", type=int, default=3600, help="seconds per subprocess")
    return cli


def main(args=None):
    options = parser().parse_args(args)
    try:
        root = outside(options.project)
        if options.action == "init":
            init(root)
            print("Created project.json and inputs/ outside the checkout.")
            return 0
        if options.action in ("demo", "smoke") and (not root.exists() or not any(root.iterdir())):
            init(root)
        project = validate(read_json(child(root, "project.json")), root)
        nodes = build(project, options.to)
        if options.action == "plan":
            if options.json:
                print(json.dumps([n.describe() for n in nodes], indent=2))
            else:
                for n in nodes:
                    deps = " ".join(n.deps.values()) or "-"
                    wait = f"  wait({', '.join(n.after)})" if n.after else ""
                    print(f"{n.key:22} {n.stage:20} <- {deps}{wait}")
            return 0
        timeout = getattr(options, "timeout", 3600)
        require(timeout > 0, "timeout must be positive")
        runner = Runner(
            root,
            options.mode,
            tools=getattr(options, "tools", None),
            ffmpeg=getattr(options, "ffmpeg", None),
            timeout=timeout,
        )
        if options.action == "doctor":
            runner.doctor(nodes)
            for stage, info in runner.providers.items():
                print(f"{stage:20} {info['kind']}")
            print("Preflight OK. External workers were not executed.")
            return 0
        counts = runner.execute(nodes, verify=options.action == "verify")
        print(f"{options.mode}: {counts['built']} built, {counts['cached']} verified")
        if options.mode == "demo":
            print("Simulation only. No media was produced.")
        elif nodes[-1].key == "review":
            print(f"Technical checks passed: .dreamfilm/{options.mode}/mux/result.mp4")
        else:
            print(f"Partial run through {nodes[-1].key}. Full delivery not verified.")
        return 0
    except Error as exc:
        print(f"error: {exc}", file=sys.stderr)
    except (OSError, ValueError, RuntimeError, OverflowError):
        print("error: invalid input or filesystem failure", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
