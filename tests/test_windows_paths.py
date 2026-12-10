"""Windows portability: image paths in the IR are POSIX, npm is resolved to its full path (#27)."""

from pdf2epub import runtime
from pdf2epub.ir import ImageRef


def test_image_ref_path_uses_forward_slashes():
    assert ImageRef(path="img\\figs\\p0077-b003.png", width=1, height=1).path == "img/figs/p0077-b003.png"


def test_image_ref_heals_backslashes_from_saved_json():
    raw = '{"path": "img\\\\figs\\\\a.png", "width": 2, "height": 3}'
    assert ImageRef.model_validate_json(raw).path == "img/figs/a.png"


def test_npm_exe_uses_resolved_path(monkeypatch):
    monkeypatch.setattr(runtime.shutil, "which", lambda name: r"C:\nodejs\npm.CMD" if name == "npm" else None)
    assert runtime.npm_exe() == r"C:\nodejs\npm.CMD"


def test_npm_exe_falls_back_to_bare_name(monkeypatch):
    monkeypatch.setattr(runtime.shutil, "which", lambda name: None)
    assert runtime.npm_exe() == "npm"
