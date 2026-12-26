"""Run the self-contained matrix browser checks when a browser is available."""

import os
from pathlib import Path
import shutil
import subprocess

import pytest


def _browser() -> str | None:
    for candidate in (
        shutil.which("msedge"),
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        str(Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
        str(Path(os.environ.get("PROGRAMFILES", "")) / "Google" / "Chrome" / "Application" / "chrome.exe"),
    ):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def test_matrix_frontend_in_headless_browser(tmp_path):
    browser = _browser()
    if browser is None:
        pytest.skip("No supported Chromium browser is installed")
    fixture = (Path(__file__).parent / "frontend" / "matrix-test.html").resolve()
    result = subprocess.run(
        [
            browser, "--headless=new", "--disable-gpu", "--no-first-run",
            "--no-default-browser-check", "--disable-background-networking",
            "--host-resolver-rules=MAP * ~NOTFOUND", f"--user-data-dir={tmp_path / 'browser'}",
            "--virtual-time-budget=5000", "--dump-dom", fixture.as_uri(),
        ],
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert '<pre id="result">PASS</pre>' in result.stdout, result.stdout
