"""`--keep-work` only overrides the config when it is given (#27 follow-up)."""

import pytest
from typer.testing import CliRunner

from pdf2epub import app as core
from pdf2epub import cli


class _Stop(Exception):
    pass


@pytest.fixture
def captured(monkeypatch):
    seen = {}

    def fake_resolve_book(settings, book):
        seen["keep_work"] = settings.keep_work
        raise _Stop

    monkeypatch.setattr(core, "resolve_book", fake_resolve_book)
    return seen


@pytest.mark.parametrize(
    ("env", "args", "expected"),
    [
        ("true", [], True),  # config value applies when no flag is given
        ("false", [], False),
        ("true", ["--no-keep-work"], False),  # the flag wins over the config
        ("false", ["--keep-work"], True),
    ],
)
def test_build_keep_work_follows_config_unless_flag_given(monkeypatch, captured, env, args, expected):
    monkeypatch.setenv("PDF2EPUB_KEEP_WORK", env)
    result = CliRunner().invoke(cli.app, ["build", *args])
    assert isinstance(result.exception, _Stop), result.output
    assert captured["keep_work"] is expected
