"""Optional offline Mandarin ASR gate. Reports distances, not transcripts."""

import argparse
import json
import os
import unicodedata
from pathlib import Path


def normalize(s):
    return "".join(c for c in unicodedata.normalize("NFKC", s).casefold() if c.isalnum())


def distance(a, b):
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        row = [i]
        for j, y in enumerate(b, 1):
            row.append(min(row[-1] + 1, prev[j] + 1, prev[j - 1] + (x != y)))
        prev = row
    return prev[-1]


def word_spans(folder, audio, params, device):
    """Measure token spans in project samples, independent of the ASR transcript."""
    from qwen_asr import Qwen3ForcedAligner

    model = Qwen3ForcedAligner.from_pretrained(str(folder), **device)
    result = model.align(audio=[audio], text=[params["text"]], language=["Chinese"])[0]
    rate = params["rate"]
    offset = params["start"] * (rate // params["fps"])
    return [
        [offset + round(unit.start_time * rate), offset + round(unit.end_time * rate)]
        for unit in result.items
    ]


def similarity(model, take, reference):
    """Compare two authorized takes locally. Never store or return speaker vectors."""
    import numpy as np
    import onnxruntime as ort
    import soundfile as sf
    import torch
    from torchaudio.compliance.kaldi import fbank
    from torchaudio.functional import resample

    session = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
    feature = session.get_inputs()[0].name

    def encode(path):
        wave, sr = sf.read(path, dtype="float32", always_2d=True)
        signal = resample(torch.from_numpy(wave.mean(axis=1)), sr, 16000)
        active = torch.where(signal.abs() > signal.abs().max() * 0.015)[0]
        if not active.numel():
            raise ValueError("Silent reference or take")
        signal = signal[max(0, int(active[0]) - 800) : int(active[-1]) + 960]
        bank = fbank(signal[None], sample_frequency=16000, num_mel_bins=80, dither=0.0)
        values = (bank - bank.mean(dim=0)).unsqueeze(0).numpy()
        vector = session.run(None, {feature: values})[0].flatten()
        norm = np.linalg.norm(vector)
        if not np.isfinite(norm) or not norm:
            raise ValueError("Invalid speaker features")
        return vector / norm

    return float(encode(take) @ encode(reference))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", required=True, type=Path)
    ap.add_argument("--max-cer", type=float, default=0.0)
    ap.add_argument("--aligner", type=Path, help="local Qwen3-ForcedAligner directory")
    ap.add_argument("--cam", type=Path, help="local CAM++ ONNX file, 80-bin filterbank")
    ap.add_argument("--min-similarity", type=float, help="optional, calibrate per role")
    ap.add_argument("request", type=Path)
    args = ap.parse_args()
    if not args.model.is_absolute() or not args.model.is_dir() or not 0 <= args.max_cer <= 1:
        raise SystemExit("Invalid ASR configuration")
    if args.aligner and not (args.aligner.is_absolute() and args.aligner.is_dir()):
        raise SystemExit("Invalid aligner path")
    if args.cam and not (args.cam.is_absolute() and args.cam.is_file()):
        raise SystemExit("Invalid CAM++ path")
    if args.min_similarity is not None and (not args.cam or not -1 <= args.min_similarity <= 1):
        raise SystemExit("A similarity threshold requires CAM++ and a value in [-1, 1]")
    job = json.loads(args.request.read_text("utf-8"))
    if job["version"] != 1 or job["stage"] != "speech":
        raise SystemExit("Wrong stage or protocol")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    import torch
    from qwen_asr import Qwen3ASRModel

    device = {"device_map": "cuda:0", "dtype": torch.bfloat16, "attn_implementation": "sdpa"}
    model = Qwen3ASRModel.from_pretrained(
        str(args.model), **device, max_inference_batch_size=1, max_new_tokens=256
    )
    result = model.transcribe(audio=[job["inputs"]["audio"]], language="Chinese")[0]
    expected, heard = normalize(job["params"]["text"]), normalize(result.text)
    edits = distance(expected, heard)
    cer = edits / max(1, len(expected))
    report = {
        "pass": bool(expected and heard and cer <= args.max_cer),
        "cer": cer,
        "edits": edits,
        "characters": len(expected),
    }
    del model
    if args.aligner:
        torch.cuda.empty_cache()
        p = job["params"]
        spans = word_spans(args.aligner, job["inputs"]["audio"], p, device)
        report["word_samples"] = spans
        step = p["rate"] // p["fps"]
        report["pass"] &= bool(spans) and all(
            p["start"] * step <= a <= b <= p["end"] * step for a, b in spans
        )
    if args.cam:
        score = similarity(args.cam, job["inputs"]["audio"], job["inputs"]["reference"])
        report["speaker_similarity"] = score
        if args.min_similarity is not None:
            report["pass"] &= score >= args.min_similarity
    Path(job["output"]).write_text(json.dumps(report, allow_nan=False), "utf-8")


if __name__ == "__main__":
    main()
