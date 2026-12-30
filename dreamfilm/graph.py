"""Compile an edit into ordered data edges, readiness barriers and private file inputs."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .project import RATE, require


@dataclass(frozen=True)
class Node:
    key: str
    stage: str
    ext: str
    params: dict = field(default_factory=dict)
    deps: dict[str, str] = field(default_factory=dict)
    assets: dict[str, str] = field(default_factory=dict)
    after: tuple[str, ...] = ()

    def describe(self):
        # Plans expose wiring, never script text, reference paths or command lines.
        d = asdict(self)
        d["assets"] = sorted(self.assets)
        del d["params"]
        return d


def build(project, target=None):
    nodes = {}
    width, height = project["size"]
    fps = project["fps"]
    video = {"fps": fps, "width": width, "height": height}
    total = sum(s["frames"] for s in project["shots"])
    timeline = dict(frames=total, rate=RATE, **video)
    checks = project.get("checks", {})

    def add(key, stage, ext, params, deps=None, assets=None, after=()):
        node = Node(key, stage, ext, params, deps or {}, assets or {}, tuple(after))
        require(key not in nodes, "duplicate node")
        require(all(k in nodes for k in (*node.deps.values(), *after)), "invalid order")
        require(node.assets.keys().isdisjoint(node.deps), "ambiguous input name")
        nodes[key] = node
        return key

    cuts = {}
    for shot in project["shots"]:
        sid, source = shot["id"], shot["source"]
        inputs = shot.get("assets", {})
        spec = {k: shot[k] for k in ("brief", "seed", "in", "out") if k in shot}
        timing = dict(frames=shot["frames"], **video)
        spec.update(timing)
        if source == "wan":
            if "reference" in inputs:
                ref = add(
                    f"{sid}.ref", "import_image", "png", {}, assets={"image": inputs["reference"]}
                )
            else:
                ref = add(f"{sid}.ref", "reference", "png", spec, assets=inputs)
            prev = add(f"{sid}.raw", "wan", "mp4", spec, {"image": ref})
        elif source == "file":
            prev = add(f"{sid}.raw", "import_video", "mp4", {}, assets={"clip": inputs["clip"]})
        else:
            prev = add(f"{sid}.raw", "blender", "mp4", spec, assets=inputs)
        if shot.get("enhance"):
            prev = add(f"{sid}.enhance", "enhance", "mp4", timing, {"video": prev})
        if "face" in shot:
            face = shot["face"]
            prev = add(
                f"{sid}.face",
                "face",
                "mp4",
                dict(actor=face.get("actor"), **timing),
                {"video": prev},
                {"guide": face["guide"]},
            )
        cuts[sid] = add(f"{sid}.cut", "conform", "mp4", timing, {"video": prev})

    # Preserve the editorial order in the hash even when two cuts have identical durations.
    add("lock", "lock", "mp4", dict(order=list(cuts), **timeline), cuts)
    clips, slots, gates = {}, [], []
    for cue in project["cues"]:
        cid, role = cue["id"], cue["role"]
        voice = project["voices"][role]
        script = {
            "role": role,
            "text": cue["text"],
            "direction": cue.get("direction", ""),
            "seed": voice.get("seed", 0),
            "transcript": voice.get("transcript", ""),
        }
        ref = {"reference": voice["reference"]} if "reference" in voice else {}
        if "recording" in cue:
            raw = add(
                f"{cid}.take",
                "import_audio",
                "wav",
                {},
                assets={"recording": cue["recording"]},
                after=("lock",),
            )
        else:
            # 'lock' is a barrier, not a voice input. No picture or guide reaches TTS.
            raw = add(
                f"{cid}.take",
                "voice." + voice["engine"],
                "wav",
                script,
                assets=ref,
                after=("lock",),
            )
        slot = {"id": cid, "role": role, "start": cue["start"], "end": cue["end"]}
        slots.append(slot)
        timing = dict(**slot, fps=fps, rate=RATE, marks=cue.get("marks", []), text=cue["text"])
        aligned = add(f"{cid}.fit", "align", "wav", timing, {"take": raw})
        clips["line_" + cid] = aligned
        if checks.get("speech"):
            gates.append(add(f"{cid}.speech", "speech", "json", timing, {"audio": aligned}, ref))

    beds = {"bed_" + k: v for k, v in project.get("beds", {}).items()}
    mix = add(
        "mix",
        "mix",
        "wav",
        dict(slots=slots, beds=sorted(beds), **timeline),
        clips,
        beds,
        after=gates,
    )
    mux = add("mux", "mux", "mp4", timeline, {"video": "lock", "audio": mix})
    review = {"master": mux, "picture": "lock", "audio": mix}
    if checks.get("sync"):
        review["sync"] = add("sync", "sync", "json", dict(slots=slots, **timeline), {"master": mux})
    add("review", "review", "json", timeline, review)

    require(target is None or target in nodes, "unknown target, see plan")
    needed = {target or "review"}
    for node in reversed(list(nodes.values())):
        if node.key in needed:
            needed.update(node.deps.values())
            needed.update(node.after)
    return [node for key, node in nodes.items() if key in needed]
