"""Content-addressed, atomic Demucs two-stem cache."""
from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path

from .model import Settings
from .tasks import Task, compute, ffmpeg, worker_progress
from .weights import prepare_demucs


def device_name(selected: str) -> str:
    import torch
    if selected == "auto":
        if torch.cuda.is_available():
            return "cuda"
        if torch.backends.mps.is_available():
            return "mps"
        return "cpu"
    if selected == "cuda" and not torch.cuda.is_available():
        raise ValueError("CUDA is unavailable in the installed PyTorch build.")
    if selected == "mps" and not torch.backends.mps.is_available():
        raise ValueError("MPS is unavailable on this machine.")
    return selected


def _demix(source: Path, destination: Path, model_name: str, device: str) -> None:
    import soundfile as sf
    import torch
    from demucs.apply import apply_model
    from demucs.pretrained import get_model

    device = device_name(device)
    prepare_demucs(model_name)
    worker_progress("Isolation", 20, f"Loading {model_name} on {device}")
    model = get_model(model_name).eval()
    samples, sr = sf.read(source, dtype="float32", always_2d=True)
    if sr != model.samplerate or samples.shape[1] != model.audio_channels:
        raise ValueError("The selected model requires stereo 44.1 kHz input.")
    mix = torch.from_numpy(samples.T.copy())
    ref = mix.mean(0)
    mean, std = ref.mean(), ref.std().clamp_min(1e-8)
    worker_progress("Isolation", -1, f"Separating stereo audio on {device}")
    with torch.inference_mode():
        stems = apply_model(model, ((mix - mean) / std)[None], device=device,
                            shifts=1, split=True, overlap=.25, progress=False)[0] * std + mean
    idx = model.sources.index("vocals")
    voices = stems[idx]
    backing = sum(stems[i] for i in range(len(stems)) if i != idx)
    scale = max(1., float(voices.abs().max()), float(backing.abs().max()))
    worker_progress("Isolation", 90, "Writing isolated stems")
    for name, tensor in [("vocals", voices), ("instrumental", backing)]:
        sf.write(destination / f"{name}.wav", (tensor / scale).cpu().numpy().T, sr, subtype="PCM_24")


def separate(source: Path, settings: Settings, task: Task) -> tuple[Path, Path]:
    task.report("Isolation", 2, "Checking stem cache")
    digest = hashlib.sha256()
    with source.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            task.check()
            digest.update(block)
    if settings.model not in {"htdemucs", "htdemucs_ft", "mdx_extra"}:
        raise ValueError("Unsupported Demucs model.")
    parent = settings.cache / settings.model
    parent.mkdir(parents=True, exist_ok=True)
    target = parent / ("v1-" + digest.hexdigest())
    vocals, backing = target / "vocals.wav", target / "instrumental.wav"
    if vocals.is_file() and backing.is_file():
        task.report("Isolation", 100, "Using cached stems")
        return vocals, backing
    with tempfile.TemporaryDirectory(dir=parent) as working:
        temp = Path(working)
        task.report("Isolation", 12, "Decoding stereo audio")
        decoded = temp / "input.wav"
        ffmpeg(task, source, decoded, "-ar", "44100", "-ac", "2", "-c:a", "pcm_f32le")
        result = temp / "stems"
        result.mkdir()
        task.report("Isolation", -1, f"Separating vocals with {settings.model} ({settings.device})")
        compute(task, _demix, decoded, result, settings.model, settings.device)
        task.check()
        try:
            result.rename(target)
        except OSError:
            if not (vocals.is_file() and backing.is_file()):
                raise
    task.report("Isolation", 100, "Vocal and instrumental stems ready")
    return vocals, backing
