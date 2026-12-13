"""The installed-tool layout (no repo): user config/cache dirs, init wizard, config commands."""

import os
import subprocess
import sys
import tomllib
from pathlib import Path


def user_dirs(home: Path) -> tuple[Path, Path]:
    """Where the installed tool keeps (config, cache) for a user whose home is `home` (see run())."""
    if sys.platform == "win32":  # platformdirs: %LOCALAPPDATA%\pdf2epub, cache in its Cache folder
        local = home / "AppData" / "Local" / "pdf2epub"
        return local, local / "Cache"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "pdf2epub", home / "Library" / "Caches" / "pdf2epub"
    return home / ".config" / "pdf2epub", home / ".cache" / "pdf2epub"


def run(home: Path, *args: str, env_extra: dict | None = None, cwd: Path | None = None):
    env = {
        k: v for k, v in os.environ.items() if not k.startswith(("LLM_", "PDF2EPUB_", "PADDLE_", "HF_", "PLAYWRIGHT_"))
    }
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),  # Path.home() on Windows
        WIN_PD_OVERRIDE_LOCAL_APPDATA=str(home / "AppData" / "Local"),  # platformdirs on Windows
        XDG_CONFIG_HOME=str(home / ".config"),
        XDG_CACHE_HOME=str(home / ".cache"),
        PDF2EPUB_INSTALLED_LAYOUT="1",
        PDF2EPUB_NO_KEYRING="1",  # CI has no keyring: exercise the file fallback
        **(env_extra or {}),
    )
    return subprocess.run(
        [sys.executable, "-m", "pdf2epub.cli", *args],
        env=env,
        cwd=cwd or home,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def test_init_config_and_uninstall(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    config_dir, cache_dir = user_dirs(home)
    r = run(home, "config", "path")
    cfg = Path(r.stdout.strip())
    assert cfg == config_dir / "config.toml", r.stderr

    r = run(
        home,
        "init",
        "--provider",
        "openai",
        "--model",
        "gpt-test",
        "--api-key-env",
        "MY_KEY",
        "--yes",
        "--no-check",
        env_extra={"MY_KEY": "sk-secret-123"},
    )
    assert r.returncode == 0, r.stderr + r.stdout
    data = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert data["llm"]["base_url"] == "https://api.openai.com/v1"
    assert data["llm"]["model"] == "gpt-test"
    assert data["llm"]["api_key"] == "sk-secret-123"  # no keyring -> file fallback
    if sys.platform != "win32":  # no POSIX modes on Windows; the user profile is private by its ACL
        assert oct(cfg.stat().st_mode & 0o777) == "0o600"

    shown = run(home, "config", "show").stdout
    assert "sk-secret-123" not in shown and "***" in shown
    eff = run(home, "config", "show", "--all").stdout
    assert 'api_key = "set"' in eff and "sk-secret" not in eff
    lines = eff.splitlines()  # the TOML follows a "layout: … config: …" header (wrapped when long)
    paths = tomllib.loads("\n".join(lines[next(i for i, line in enumerate(lines) if " = " in line) :]))
    assert Path(paths["work_dir"]) == cache_dir / "work"  # work dir in the user cache
    assert Path(paths["out_dir"]) == home  # output defaults to the current directory

    assert run(home, "config", "set", "langs", "en,ar").returncode == 0
    assert run(home, "config", "set", "llm.enabled", "false").returncode == 0
    assert run(home, "config", "set", "nope", "1").returncode != 0
    data = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert data["langs"] == ["en", "ar"] and data["llm"]["enabled"] is False

    # per-folder override and env precedence
    (home / "pdf2epub.toml").write_text('[llm]\nmodel = "folder-model"\n', encoding="utf-8")
    eff = run(home, "config", "show", "--all").stdout
    assert 'model = "folder-model"' in eff
    eff = run(home, "config", "show", "--all", env_extra={"LLM_MODEL": "env-model"}).stdout
    assert 'model = "env-model"' in eff

    (cache_dir / "work").mkdir(parents=True)
    r = run(home, "uninstall", "--yes")
    assert r.returncode == 0, r.stderr
    assert not cfg.exists() and not cache_dir.exists()
