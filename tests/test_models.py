"""Shared model contract tests (root-owned)."""
from __future__ import annotations

from ayla_cli.models import CommandResult, MediaRef, Page, StatusBar


def test_status_bar_includes_mention_as_group_subset() -> None:
    bar = StatusBar(
        private_unread=3,
        group_unread=17,
        mention_unread=2,
        post_unread=5,
        requests=4,
        clock="14:22:03",
        connection="online",
    )
    text = bar.render()
    assert "●私信 3" in text
    assert "●群 17(@2)" in text
    assert "●帖子 5" in text
    assert "●申请 4" in text
    assert "14:22:03 在线" in text


def test_page_defaults_and_media_ref() -> None:
    page = Page(rev=1, route="/chat/c1", title="私信")
    assert page.media == []
    assert page.loading is False
    assert page.error is None
    ref = MediaRef(ref="m1", kind="image", media_id="abc")
    assert ref.status == "ready"


def test_command_result_keeps_page_on_failure() -> None:
    page = Page(rev=2, route="/chat/c1")
    result = CommandResult(ok=False, command="/text", page=page, error="boom")
    assert result.page.rev == 2
    assert result.error == "boom"
