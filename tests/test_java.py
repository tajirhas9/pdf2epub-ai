"""Java detection: macOS ships /usr/bin/java as a stub that only says "Unable to locate a Java Runtime"."""

import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from pdf2epub import runtime
from pdf2epub.app import run_epubcheck

STUB = 'echo "The operation couldn\'t be completed. Unable to locate a Java Runtime." >&2\nexit 1\n'
REAL = "echo 'openjdk version \"21.0.10\"' >&2\nexit 0\n"


@pytest.fixture
def java_on_path(tmp_path, monkeypatch):
    """Put a fake `java` (or none) first and alone on PATH."""

    def put(script: str | None):
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir(exist_ok=True)
        if script is not None:
            java = bin_dir / "java"
            java.write_text("#!/bin/sh\n" + script, encoding="utf-8")
            java.chmod(0o755)
        monkeypatch.setenv("PATH", str(bin_dir))

    return put


def test_no_java_on_path(java_on_path):
    java_on_path(None)
    assert runtime.java_available() is False


def test_macos_stub_is_not_java(java_on_path):
    java_on_path(STUB)
    assert runtime.java_available() is False


def test_working_java(java_on_path):
    java_on_path(REAL)
    assert runtime.java_available() is True


def test_stub_skips_validation_instead_of_failing_it(java_on_path, tmp_path):
    java_on_path(STUB)
    valid, message = run_epubcheck(SimpleNamespace(cache_dir=tmp_path / "cache"), tmp_path / "book.epub")
    assert valid is None and "not validated" in message


def test_stub_does_not_download_epubcheck(java_on_path, tmp_path, monkeypatch):
    java_on_path(STUB)
    monkeypatch.setattr(urllib.request, "urlretrieve", lambda *a: pytest.fail("downloaded epubcheck"))
    assert runtime.ensure_epubcheck(SimpleNamespace(cache_dir=Path(tmp_path / "cache"))) is None
