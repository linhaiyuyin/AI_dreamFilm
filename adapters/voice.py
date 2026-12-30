"""Thin, local-only CUDA adapter for VoxCPM2 or Qwen3-TTS Base.

Use only reference recordings you are authorized to use. No enrollment or network API.
"""

import argparse
import json
import os
import random
from pathlib import Path


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", required=True, type=Path)
    ap.add_argument("--icl", action="store_true", help="use Qwen reference audio and transcript")
    ap.add_argument("request", type=Path)
    args = ap.parse_args()
    if not args.model.is_absolute() or not args.model.is_dir():
        raise SystemExit("Supply a local model directory")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    job = json.loads(args.request.read_text("utf-8"))
    if job["version"] != 1 or job["stage"] not in ("voice.voxcpm2", "voice.qwen"):
        raise SystemExit("Wrong stage or protocol")
    p = job["params"]
    ref = job["inputs"].get("reference")
    if job["stage"] == "voice.qwen" and (not ref or (args.icl and not p["transcript"])):
        raise SystemExit("Qwen3-TTS Base requires a reference and --icl also needs a transcript")

    import numpy as np
    import soundfile as sf
    import torch

    torch.set_grad_enabled(False)
    seed = p["seed"]
    random.seed(seed)
    torch.manual_seed(seed)
    np.random.seed(seed)
    text = p["text"]
    if job["stage"] == "voice.voxcpm2":
        from voxcpm import VoxCPM

        model = VoxCPM(str(args.model), enable_denoiser=False, optimize=False, device="cuda")
        prompt = f"({p['direction']}){text}" if p["direction"] else text
        audio = model.generate(
            text=prompt,
            reference_wav_path=ref,
            cfg_value=1.85,
            inference_timesteps=16,
            min_len=2,
            max_len=max(34, 4 * len(text) + 18),
            retry_badcase=False,
        )
        rate = model.tts_model.sample_rate
    else:
        from qwen_tts import Qwen3TTSModel

        model = Qwen3TTSModel.from_pretrained(
            str(args.model), device_map="cuda:0", dtype=torch.bfloat16, attn_implementation="sdpa"
        )
        takes, rate = model.generate_voice_clone(
            text=text,
            language="Chinese",
            ref_audio=ref,
            ref_text=p["transcript"] if args.icl else None,
            x_vector_only_mode=not args.icl,
            max_new_tokens=max(68, 6 * len(text) + 20),
        )
        audio = takes[0]
    signal = np.asarray(audio, dtype="float32").reshape(-1)
    if not signal.size or not np.isfinite(signal).all() or np.max(np.abs(signal)) < 1e-5:
        raise SystemExit("No valid take")
    sf.write(job["output"], signal, rate, subtype="FLOAT", format="WAV")


if __name__ == "__main__":
    main()
