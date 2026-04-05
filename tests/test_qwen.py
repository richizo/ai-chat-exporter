"""Testes dos helpers do exportador Qwen (funções puras)."""

import pytest
from ai_chat_exporter.exporters.qwen import _parse_api_response, _parse_thread_from_item
from ai_chat_exporter.models import ThreadMeta


def _thread(cid: str, title: str = "Thread") -> ThreadMeta:
    return ThreadMeta(id=cid, title=title, created_at="", space_id=None, space_name=None)


class TestParseThreadFromItem:
    @pytest.mark.parametrize("id_key", [
        "id", "conversation_id", "conversationId", "chatId", "uuid", "sessionId", "thread_id",
    ])
    def test_all_id_fields(self, id_key):
        item = {id_key: "abc-123", "title": "Test"}
        t = _parse_thread_from_item(item)
        assert t is not None
        assert t["id"] == "abc-123"

    def test_title_fallback_chain(self):
        assert _parse_thread_from_item({"id": "x", "title": "T"})["title"] == "T"
        assert _parse_thread_from_item({"id": "x", "name": "N"})["title"] == "N"
        assert _parse_thread_from_item({"id": "x", "summary": "S"})["title"] == "S"
        assert _parse_thread_from_item({"id": "x", "firstMessage": "FM"})["title"] == "FM"
        assert _parse_thread_from_item({"id": "x", "first_message": "fm"})["title"] == "fm"
        assert _parse_thread_from_item({"id": "x"})["title"] == "Sem título"

    def test_timestamp_fallbacks(self):
        for ts_key in ("created_at", "createdAt", "create_time", "timestamp"):
            item = {"id": "x", ts_key: "2024-03-01"}
            t = _parse_thread_from_item(item)
            assert t is not None
            assert t["created_at"] == "2024-03-01"

    def test_no_space_fields(self):
        t = _parse_thread_from_item({"id": "x"})
        assert t is not None
        assert t["space_id"] is None
        assert t["space_name"] is None

    def test_missing_id_returns_none(self):
        assert _parse_thread_from_item({}) is None
        assert _parse_thread_from_item({"title": "no id anywhere"}) is None

    def test_id_converted_to_str(self):
        t = _parse_thread_from_item({"id": 12345})
        assert t is not None
        assert t["id"] == "12345"


class TestParseApiResponse:
    def test_basic_messages(self):
        thread = _thread("q1")
        resp = {
            "title": "Qwen Chat",
            "messages": [
                {"role": "user",      "content": "What is AI?"},
                {"role": "assistant", "content": "AI stands for..."},
            ],
        }
        conv = _parse_api_response(resp, thread)
        assert conv is not None
        assert conv["id"] == "q1"
        assert conv["title"] == "Qwen Chat"
        assert len(conv["turns"]) == 2

    def test_turns_key(self):
        thread = _thread("q2")
        resp = {"turns": [{"role": "user", "content": "Hello"}]}
        conv = _parse_api_response(resp, thread)
        assert conv is not None
        assert len(conv["turns"]) == 1

    def test_history_key(self):
        thread = _thread("q3")
        resp = {"history": [{"role": "user", "content": "Hi"}]}
        conv = _parse_api_response(resp, thread)
        assert conv is not None

    def test_nested_data_messages(self):
        thread = _thread("q4")
        resp = {"data": {"messages": [{"role": "user", "content": "Test"}]}}
        conv = _parse_api_response(resp, thread)
        assert conv is not None

    def test_multimodal_content_list(self):
        thread = _thread("q5")
        resp = {
            "messages": [
                {"role": "user", "content": [
                    {"type": "text", "text": "Hello"},
                    {"type": "text", "text": " world"},
                ]},
            ]
        }
        conv = _parse_api_response(resp, thread)
        assert conv is not None
        content = conv["turns"][0]["content"]
        assert "Hello" in content
        assert "world" in content

    def test_filters_non_user_assistant_roles(self):
        thread = _thread("q6")
        resp = {
            "messages": [
                {"role": "system",    "content": "You are helpful."},
                {"role": "user",      "content": "Hi"},
                {"role": "assistant", "content": "Hello"},
            ]
        }
        conv = _parse_api_response(resp, thread)
        assert conv is not None
        roles = [t["role"] for t in conv["turns"]]
        assert "system" not in roles
        assert len(conv["turns"]) == 2

    def test_text_field_fallback(self):
        thread = _thread("q7")
        resp = {"messages": [{"role": "user", "text": "Using text field"}]}
        conv = _parse_api_response(resp, thread)
        assert conv is not None
        assert conv["turns"][0]["content"] == "Using text field"

    def test_message_field_fallback(self):
        thread = _thread("q8")
        resp = {"messages": [{"role": "assistant", "message": "Using message field"}]}
        conv = _parse_api_response(resp, thread)
        assert conv is not None
        assert conv["turns"][0]["content"] == "Using message field"

    def test_non_dict_returns_none(self):
        assert _parse_api_response([], _thread("x")) is None
        assert _parse_api_response("str", _thread("x")) is None
        assert _parse_api_response(None, _thread("x")) is None

    def test_no_messages_returns_none(self):
        assert _parse_api_response({}, _thread("x")) is None
        assert _parse_api_response({"messages": []}, _thread("x")) is None

    def test_title_fallback_to_thread(self):
        thread = _thread("q9", title="Thread title")
        resp = {"messages": [{"role": "user", "content": "Hi"}]}
        conv = _parse_api_response(resp, thread)
        assert conv is not None
        assert conv["title"] == "Thread title"

    def test_timestamp_fallbacks(self):
        thread = _thread("q10")
        for ts_key in ("created_at", "createdAt", "create_time"):
            resp = {
                "messages": [{"role": "user", "content": "Hi"}],
                ts_key: "2024-05-01",
            }
            conv = _parse_api_response(resp, thread)
            assert conv is not None
            assert conv["created_at"] == "2024-05-01"
