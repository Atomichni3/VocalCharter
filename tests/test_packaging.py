"""Exercise first-use paths without a model server, GPU, or graphical desktop."""
import hashlib
from contextlib import nullcontext
from unittest.mock import Mock

import pytest
import requests

from vocalcharter.core import weights


def test_default_models_use_upstream_manifests_and_cache_paths(tmp_path, monkeypatch):
    from torch import hub

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setattr(hub, "get_dir", lambda: str(tmp_path / "hub"))
    fetch = Mock()
    monkeypatch.setattr(weights, "_fetch", fetch)
    weights.prepare_whisper("small")
    url, folder, checksum, stage, label = fetch.call_args.args
    assert url.endswith(f"/{checksum}/small.pt") and len(checksum) == 64
    assert (folder, stage, label) == (tmp_path / "whisper", "Alignment", "Whisper small")

    fetch.reset_mock()
    weights.prepare_demucs("htdemucs_ft")
    assert fetch.call_count == 4
    for index, call in enumerate(fetch.call_args_list, 1):
        url, folder, checksum, stage, label = call.args
        assert url.endswith(f"-{checksum}.th")
        assert (folder, stage) == (tmp_path / "hub" / "checkpoints", "Isolation")
        assert label.endswith(f"({index}/4)")


def test_model_download_progress_and_offline_reuse(tmp_path, monkeypatch):
    content = b"weight data"
    checksum = hashlib.sha256(content).hexdigest()
    response = Mock(headers={"Content-Length": str(len(content))})
    response.iter_content.return_value = [content[:5], content[5:]]
    get = Mock(return_value=nullcontext(response))
    progress = Mock()
    monkeypatch.setattr(weights.requests, "get", get)
    monkeypatch.setattr(weights, "worker_progress", progress)
    args = ("https://example.invalid/base.pt", tmp_path, checksum, "Alignment", "Whisper base")
    weights._fetch(*args)
    assert (tmp_path / "base.pt").read_bytes() == content
    assert any(0 < call.args[1] < 100 for call in progress.call_args_list)
    get.side_effect = requests.ConnectionError()
    weights._fetch(*args)
    get.assert_called_once()


@pytest.mark.parametrize("offline", [True, False])
def test_model_download_failure_allows_retry(tmp_path, monkeypatch, offline):
    response = Mock(headers={})
    response.iter_content.return_value = [b"incomplete"]
    get = Mock(return_value=nullcontext(response),
               side_effect=requests.ConnectionError() if offline else None)
    monkeypatch.setattr(weights.requests, "get", get)
    with pytest.raises(RuntimeError, match="internet connection" if offline else "checksum"):
        weights._fetch("https://example.invalid/small.pt", tmp_path, "abcd", "Alignment", "Whisper small")
    assert list(tmp_path.iterdir()) == []


def test_missing_ffmpeg_shows_startup_instructions(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("VOCALCHARTER_HOME", str(tmp_path))
    from vocalcharter.ui import app

    dialog = Mock()
    monkeypatch.setattr(app.shutil, "which", lambda name: None if name == "ffmpeg" else name)
    monkeypatch.setattr(app.QMessageBox, "critical", dialog)
    assert app.main() == 1
    assert "Missing from PATH: ffmpeg." in dialog.call_args.args[2]
    assert "bin folder" in dialog.call_args.args[2]
