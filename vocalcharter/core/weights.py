"""Prepare the upstream model caches before loading weights in a DSP worker."""
import hashlib
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import requests

from .tasks import worker_progress


def _fetch(url: str, directory: Path, checksum: str, stage: str, label: str) -> None:
    target = directory / Path(urlsplit(url).path).name
    if target.is_file():
        with target.open("rb") as cached:
            if hashlib.file_digest(cached, "sha256").hexdigest().startswith(checksum):
                return

    worker_progress(stage, -1, f"Downloading {label}")
    directory.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with requests.get(url, stream=True, timeout=(10, 30)) as response:
            response.raise_for_status()
            total = int(response.headers.get("Content-Length") or 0)
            digest = hashlib.sha256()
            received = 0
            previous = None
            with tempfile.NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as output:
                temporary = Path(output.name)
                for block in response.iter_content(1024 * 1024):
                    output.write(block)
                    digest.update(block)
                    received += len(block)
                    percent = min(99, received * 100 // total) if total else -1
                    progress = percent if total else received // (4 * 1024 * 1024)
                    if progress != previous:
                        amount = f"{percent}%" if total else f"{received / (1024 * 1024):.1f} MiB"
                        worker_progress(stage, percent, f"Downloading {label} · {amount}")
                        previous = progress
        if not digest.hexdigest().startswith(checksum):
            raise RuntimeError(f"The download for {label} failed its checksum. Retry the download.")
        temporary.replace(target)
    except requests.RequestException as exc:
        raise RuntimeError(f"Could not download {label}. Check your internet connection and "
                           f"retry. Offline use requires the weights in {directory}.") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def prepare_whisper(size: str) -> None:
    from whisper import _MODELS

    directory = Path(os.getenv("XDG_CACHE_HOME", Path.home() / ".cache")) / "whisper"
    url = _MODELS[size]
    _fetch(url, directory, urlsplit(url).path.split("/")[-2], "Alignment", f"Whisper {size}")


def prepare_demucs(name: str) -> None:
    import torch
    import yaml
    from demucs.pretrained import REMOTE_ROOT, _parse_remote_files

    urls = _parse_remote_files(REMOTE_ROOT / "files.txt")
    parts = yaml.safe_load((REMOTE_ROOT / f"{name}.yaml").read_text())["models"]
    directory = Path(torch.hub.get_dir()) / "checkpoints"
    for index, signature in enumerate(parts, 1):
        url = urls[signature]
        checksum = Path(urlsplit(url).path).stem.split("-")[1]
        _fetch(url, directory, checksum, "Isolation", f"Demucs {name} ({index}/{len(parts)})")
