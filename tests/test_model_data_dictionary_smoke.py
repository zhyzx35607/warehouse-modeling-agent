import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, UnidentifiedImageError
import pytest

from scripts import smoke_model_data_dictionary as smoke


def test_readable_screenshot_accepts_real_pixels(tmp_path):
    screenshot = tmp_path / "dictionary.png"
    Image.linear_gradient("L").resize((160, 120)).save(screenshot)
    smoke.assert_readable_screenshot(screenshot)


@pytest.mark.parametrize("kind", ["blank", "tiny", "corrupt"])
def test_readable_screenshot_rejects_placeholder(tmp_path, kind):
    screenshot = tmp_path / "dictionary.png"
    if kind == "corrupt":
        screenshot.write_bytes(b"not a screenshot")
    else:
        size = (20, 20) if kind == "tiny" else (160, 120)
        Image.new("RGB", size, "white").save(screenshot)
    with pytest.raises((AssertionError, UnidentifiedImageError)):
        smoke.assert_readable_screenshot(screenshot)


@pytest.mark.parametrize("failure", [
    subprocess.CalledProcessError(23, "node"),
    subprocess.TimeoutExpired("node", 180),
])
def test_browser_failure_preserves_error_and_cleans_isolated_data(tmp_path, monkeypatch, failure):
    (tmp_path / "dashboard/dist").mkdir(parents=True)
    (tmp_path / "dashboard/dist/index.html").touch()
    artifacts = tmp_path / "artifacts"
    monkeypatch.setattr(smoke, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["smoke", "--artifacts-dir", str(artifacts)])
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    server = SimpleNamespace(pid=731, returncode=None)
    server.poll = lambda: server.returncode
    server.terminate = lambda: setattr(server, "returncode", -15)
    server.wait = lambda timeout: server.returncode
    monkeypatch.setattr(smoke.subprocess, "Popen", lambda *args, **kwargs: server)

    def request_json(url, payload=None):
        if url.endswith("/health"):
            return {"status": "ok"}
        if url.endswith("/profile"):
            return {"blueprint": {"tables": [{"name": "ods_orders", "columns": [
                {"name": "order_id", "type": "INTEGER"},
                {"name": "amount", "type": "REAL"},
            ]}]}}
        return {"model_version": {"id": 1}}

    def fail_browser(*args, **kwargs):
        raise failure

    monkeypatch.setattr(smoke, "request_json", request_json)
    monkeypatch.setattr(smoke.subprocess, "run", fail_browser)
    with pytest.raises(type(failure)) as caught:
        smoke.main()
    assert caught.value is failure
    cleanup = json.loads((artifacts / "cleanup.json").read_text(encoding="utf-8"))
    assert cleanup["server_stopped"] is True
    assert cleanup["server_returncode"] == -15
    assert cleanup["browser_returncode"] == getattr(failure, "returncode", None)
    assert cleanup["temporary_directory_removed"] is True
    assert not Path(cleanup["temporary_directory"]).exists()
    assert (artifacts / "browser.stderr.log").is_file()
