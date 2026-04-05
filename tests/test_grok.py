"""Testes dos helpers do exportador Grok (funções puras)."""

import pytest
from ai_chat_exporter.exporters.grok import (
    _parse_conversation_detail,
    _parse_conversation_list,
)
from ai_chat_exporter.models import ThreadMeta


def _thread(cid: str) -> ThreadMeta:
    return ThreadMeta(id=cid, title="T", created_at="", space_id=None, space_name=None)


class TestParseConversationList:
    def test_with_conversationId(self):
        raw = [{"conversationId": "c1", "title": "First"}]
        result = _parse_conversation_list(raw)
        assert len(result) == 1
        assert result[0]["id"] == "c1"
        assert result[0]["title"] == "First"

    def test_with_id(self):
        raw = [{"id": "c2", "name": "Second"}]
        result = _parse_conversation_list(raw)
        assert result[0]["id"] == "c2"
        assert result[0]["title"] == "Second"

    def test_with_uuid(self):
        raw = [{"uuid": "c3"}]
        result = _parse_conversation_list(raw)
        assert result[0]["id"] == "c3"

    def test_with_chatId(self):
        raw = [{"chatId": "c4", "summary": "Summary title"}]
        result = _parse_conversation_list(raw)
        assert result[0]["id"] == "c4"
        assert result[0]["title"] == "Summary title"

    def test_title_fallback_chain(self):
        # Testa ordem: title > name > firstMessage > summary > "Sem título"
        assert _parse_conversation_list([{"id": "x", "title": "T"}])[0]["title"] == "T"
        assert _parse_conversation_list([{"id": "x", "name": "N"}])[0]["title"] == "N"
        assert _parse_conversation_list([{"id": "x", "firstMessage": "FM"}])[0]["title"] == "FM"
        assert _parse_conversation_list([{"id": "x", "summary": "S"}])[0]["title"] == "S"
        assert _parse_conversation_list([{"id": "x"}])[0]["title"] == "Sem título"

    def test_timestamp_fallbacks(self):
        for ts_key in ("createTime", "created_at", "createdAt", "timestamp"):
            raw = [{"id": "x", ts_key: "2024-01-01"}]
            result = _parse_conversation_list(raw)
            assert result[0]["created_at"] == "2024-01-01"

    def test_skips_items_without_id(self):
        raw = [{"title": "no id"}, {"conversationId": "ok"}]
        result = _parse_conversation_list(raw)
        assert len(result) == 1
        assert result[0]["id"] == "ok"

    def test_empty_input(self):
        assert _parse_conversation_list([]) == []


class TestParseConversationDetail:
    def test_basic_messages(self):
        thread = _thread("c1")
        resp = {
            "title": "Chat 1",
            "messages": [
                {"role": "user",      "content": "Hello"},
                {"role": "assistant", "content": "Hi there"},
            ],
        }
        conv = _parse_conversation_detail(resp, thread)
        assert conv is not None
        assert conv["id"] == "c1"
        assert conv["title"] == "Chat 1"
        assert len(conv["turns"]) == 2
        assert conv["turns"][0] == {"role": "user", "content": "Hello"}
        assert conv["turns"][1] == {"role": "assistant", "content": "Hi there"}

    def test_turns_key(self):
        thread = _thread("c2")
        resp = {"turns": [{"role": "user", "content": "Q"}, {"role": "assistant", "content": "A"}]}
        conv = _parse_conversation_detail(resp, thread)
        assert conv is not None
        assert len(conv["turns"]) == 2

    def test_nested_conversation_key(self):
        thread = _thread("c3")
        resp = {"conversation": {"messages": [{"role": "user", "content": "Test"}]}}
        conv = _parse_conversation_detail(resp, thread)
        assert conv is not None
        assert len(conv["turns"]) == 1

    def test_content_as_list(self):
        thread = _thread("c4")
        resp = {
            "messages": [
                {"role": "user", "content": [{"text": "Hello"}, {"text": " world"}]},
            ]
        }
        conv = _parse_conversation_detail(resp, thread)
        assert conv is not None
        assert "Hello" in conv["turns"][0]["content"]
        assert "world" in conv["turns"][0]["content"]

    def test_sender_field(self):
        thread = _thread("c5")
        resp = {
            "messages": [
                {"sender": "human", "text": "Question"},
                {"sender": "other", "text": "Answer"},
            ]
        }
        conv = _parse_conversation_detail(resp, thread)
        assert conv is not None
        assert conv["turns"][0]["role"] == "user"
        assert conv["turns"][1]["role"] == "assistant"

    def test_non_dict_returns_none(self):
        assert _parse_conversation_detail([], _thread("x")) is None
        assert _parse_conversation_detail("string", _thread("x")) is None

    def test_no_messages_returns_none(self):
        assert _parse_conversation_detail({}, _thread("x")) is None
        assert _parse_conversation_detail({"messages": []}, _thread("x")) is None

    def test_filters_empty_content(self):
        thread = _thread("c6")
        resp = {
            "messages": [
                {"role": "user", "content": "Hello"},
                {"role": "assistant", "content": ""},
                {"role": "assistant", "content": "Response"},
            ]
        }
        conv = _parse_conversation_detail(resp, thread)
        assert conv is not None
        assert len(conv["turns"]) == 2  # linha vazia filtrada

    def test_title_from_thread_fallback(self):
        thread = _thread("c7")
        thread["title"] = "Thread title"
        resp = {"messages": [{"role": "user", "content": "Hi"}]}
        conv = _parse_conversation_detail(resp, thread)
        assert conv is not None
        assert conv["title"] == "Thread title"
