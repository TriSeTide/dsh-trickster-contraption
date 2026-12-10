"""Help command parser regression."""
from __future__ import annotations

from ayla_cli.runtime.commands import parse


def test_question_mark_is_help_alias() -> None:
    assert parse("/?").name == "help"
    assert parse("/help").name == "help"
    assert parse("?").name == "help"
