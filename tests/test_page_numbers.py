"""Visible print page numbers (#16): flag > config, passed on to the EPUB build."""

import pytest
from typer.testing import CliRunner

from pdf2epub import app as core
from pdf2epub import cli
from pdf2epub.config import Settings
from pdf2epub.webui.jobs import job_settings


class _Stop(Exception):
    pass


@pytest.mark.parametrize(
    ("env", "args", "expected"),
    [
        ("true", [], True),
        ("false", [], False),
        ("true", ["--no-page-numbers"], False),
        ("false", ["--page-numbers"], True),
    ],
)
@pytest.mark.parametrize("command", ["build", "run"])
def test_page_numbers_follow_config_unless_flag_given(monkeypatch, tmp_path, command, env, args, expected):
    seen = {}

    def stop(settings, *_a, **_k):
        seen["page_numbers"] = settings.page_numbers
        raise _Stop

    monkeypatch.setattr(core, "resolve_book", stop)
    monkeypatch.setattr(cli, "_convert_steps", stop)
    monkeypatch.setattr(cli, "_source_details", lambda *_: [])
    monkeypatch.setenv("PDF2EPUB_PAGE_NUMBERS", env)
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    result = CliRunner().invoke(cli.app, [command, *([str(pdf)] if command == "run" else []), *args])
    assert isinstance(result.exception, _Stop), result.output
    assert seen["page_numbers"] is expected


@pytest.mark.parametrize(("on", "value"), [(True, "true"), (False, "false")])
def test_web_build_gets_the_resolved_setting(monkeypatch, tmp_path, on, value):
    monkeypatch.setenv("PDF2EPUB_PAGE_NUMBERS", str(not on))  # the resolved setting wins over the raw variable
    assert core.web_env(Settings(page_numbers=on), tmp_path)["PDF2EPUB_PAGE_NUMBERS"] == value


def test_job_without_the_option_uses_the_config(monkeypatch):
    """Conversions paused by an older version have no page_numbers option saved."""
    monkeypatch.setenv("PDF2EPUB_PAGE_NUMBERS", "true")
    assert job_settings({}).page_numbers is True
    assert job_settings({"page_numbers": False}).page_numbers is False
