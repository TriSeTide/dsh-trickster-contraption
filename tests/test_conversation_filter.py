"""Regression tests for legacy conversation-list type filtering."""
from __future__ import annotations

from ayla_cli.api.chat import ChatAPI


class FakeChat(ChatAPI):
    def __init__(self, rows):
        self.rows = rows
        self.params = None

    def get(self, path, params=None):
        self.params = params
        return self.rows


def test_typed_rows_are_filtered_locally():
    rows = [
        {"id": "c1", "type": "private", "title": "私聊"},
        {"id": "g1", "type": "group", "title": "群"},
    ]
    api = FakeChat(rows)
    assert [row["id"] for row in api.list_conversations("group")] == ["g1"]
    assert [row["id"] for row in api.list_conversations("private")] == ["c1"]


def test_untyped_rows_are_left_alone():
    api = FakeChat([{"id": "c1", "title": "没有类型字段"}])
    assert api.list_conversations("group") == [{"id": "c1", "title": "没有类型字段"}]
