"""Execute inside a headless Blender instance with an explicitly trusted scene."""

import json
import subprocess
import sys
from pathlib import Path


def main():
    import bpy

    ffmpeg, request = sys.argv[sys.argv.index("--") + 1 :]
    job = json.loads(Path(request).read_text("utf-8"))
    if job["version"] != 1 or job["stage"] != "blender":
        raise SystemExit("Wrong stage or protocol")
    scene_file = job["inputs"]["scene"]
    bpy.ops.wm.open_mainfile(filepath=scene_file, load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    if not scene.camera:
        raise RuntimeError("Scene has no active camera")
    p = job["params"]
    folder = Path(job["output"]).parent / "renders"
    folder.mkdir()
    scene.frame_end = scene.frame_start + p["frames"] - 1
    scene.frame_step = 1
    r = scene.render
    r.use_sequencer = False
    r.use_compositing = False
    r.resolution_percentage = 100
    r.resolution_x, r.resolution_y = p["width"], p["height"]
    r.fps, r.fps_base = p["fps"], 1.0
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGB"
    r.use_file_extension = True
    r.filepath = str(folder / "f######")
    if hasattr(scene, "cycles"):
        scene.cycles.seed = p.get("seed", 0) % (2**31 - 1)
    bpy.ops.render.render(animation=True)
    subprocess.run(
        [
            ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-framerate",
            str(p["fps"]),
            "-start_number",
            str(scene.frame_start),
            "-i",
            str(folder / "f%06d.png"),
            "-frames:v",
            str(p["frames"]),
            "-an",
            "-c:v",
            "libx264",
            "-crf",
            "14",
            "-pix_fmt",
            "yuv420p",
            job["output"],
        ],
        check=True,
    )


if __name__ == "__main__":
    main()
