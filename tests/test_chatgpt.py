"""Testes dos helpers do exportador ChatGPT (funções puras)."""

import pytest
from ai_chat_exporter.exporters.chatgpt import _parse_backend_response, _ts
from ai_chat_exporter.models import ThreadMeta


def _thread(cid: str, title: str = "Thread") -> ThreadMeta:
    return ThreadMeta(id=cid, title=title, created_at="", space_id=None, space_name=None)


class TestTs:
    def test_unix_timestamp(self):
        result = _ts(1704067200)  # 2024-01-01 00:00:00 UTC
        assert result.startswith("2024-01-01")

    def test_float_timestamp(self):
        result = _ts(1704067200.0)
        assert result.startswith("2024-01-01")

    def test_string_timestamp(self):
        result = _ts("1704067200")
        assert result.startswith("2024-01-01")

    def test_falsy_values_return_empty(self):
        # None, 0 e "" são tratados como "sem timestamp"
        assert _ts(None) == ""
        assert _ts(0) == ""   # 0 == epoch, mas if not val filtra
        assert _ts("") == ""

    def test_invalid_returns_string(self):
        result = _ts("not-a-number")
        assert isinstance(result, str)

    def test_ends_with_z(self):
        result = _ts(1704067200)
        assert result.endswith("Z")


class TestParseBackendResponse:
    def _make_resp(self, messages: list[dict], title: str = "Test") -> dict:
        """Constrói um mapping no formato do backend-api do ChatGPT."""
        mapping = {}
        for i, (role, content) in enumerate(
            (m["role"], m["content"]) for m in messages
        ):
            node_id = f"node-{i}"
            mapping[node_id] = {
                "message": {
                    "author": {"role": role},
                    "content": {"parts": [content]},
                    "create_time": float(i),
                },
                "parent": f"node-{i-1}" if i > 0 else None,
            }
        return {"title": title, "mapping": mapping}

    def test_basic_conversation(self):
        thread = _thread("c1")
        resp = self._make_resp([
            {"role": "user",      "content": "What is Python?"},
            {"role": "assistant", "content": "Python is a programming language."},
        ])
        conv = _parse_backend_response(resp, thread)
        assert conv is not None
        assert conv["id"] == "c1"
        assert len(conv["turns"]) == 2
        assert conv["turns"][0]["role"] == "user"
        assert conv["turns"][0]["content"] == "What is Python?"
        assert conv["turns"][1]["role"] == "assistant"

    def test_title_from_response(self):
        thread = _thread("c2", title="Old title")
        resp = self._make_resp([{"role": "user", "content": "Hi"}], title="New title")
        conv = _parse_backend_response(resp, thread)
        assert conv is not None
        assert conv["title"] == "New title"

    def test_title_fallback_to_thread(self):
        thread = _thread("c3", title="Thread title")
        resp = {"mapping": {
            "n1": {"message": {
                "author": {"role": "user"},
                "content": {"parts": ["Hello"]},
                "create_time": 1.0,
            }}
        }}
        conv = _parse_backend_response(resp, thread)
        assert conv is not None
        assert conv["title"] == "Thread title"

    def test_ordered_by_create_time(self):
        thread = _thread("c4")
        # Cria nodes fora de ordem
        resp = {
            "mapping": {
                "b": {"message": {"author": {"role": "assistant"},
                                  "content": {"parts": ["Answer"]},
                                  "create_time": 2.0}},
                "a": {"message": {"author": {"role": "user"},
                                  "content": {"parts": ["Question"]},
                                  "create_time": 1.0}},
            }
        }
        conv = _parse_backend_response(resp, thread)
        assert conv is not None
        assert conv["turns"][0]["role"] == "user"
        assert conv["turns"][1]["role"] == "assistant"

    def test_filters_system_messages(self):
        thread = _thread("c5")
        resp = {
            "mapping": {
                "sys": {"message": {"author": {"role": "system"},
                                    "content": {"parts": ["system prompt"]},
                                    "create_time": 0.0}},
                "usr": {"message": {"author": {"role": "user"},
                                    "content": {"parts": ["Hello"]},
                                    "create_time": 1.0}},
            }
        }
        conv = _parse_backend_response(resp, thread)
        assert conv is not None
        assert all(t["role"] != "system" for t in conv["turns"])

    def test_filters_empty_parts(self):
        thread = _thread("c6")
        resp = {
            "mapping": {
                "n1": {"message": {"author": {"role": "user"},
                                   "content": {"parts": ["", "  ", "Real content"]},
                                   "create_time": 1.0}},
            }
        }
        conv = _parse_backend_response(resp, thread)
        assert conv is not None
        assert conv["turns"][0]["content"] == "Real content"

    def test_non_dict_returns_none(self):
        assert _parse_backend_response(None, _thread("x")) is None
        assert _parse_backend_response([], _thread("x")) is None

    def test_empty_mapping_returns_none(self):
        assert _parse_backend_response({"mapping": {}}, _thread("x")) is None

    def test_no_mapping_key_returns_none(self):
        assert _parse_backend_response({}, _thread("x")) is None

    def test_nodes_without_message_ignored(self):
        thread = _thread("c7")
        resp = {
            "mapping": {
                "empty": {"parent": None},  # sem chave "message"
                "real": {"message": {"author": {"role": "user"},
                                     "content": {"parts": ["Hello"]},
                                     "create_time": 1.0}},
            }
        }
        conv = _parse_backend_response(resp, thread)
        assert conv is not None
        assert len(conv["turns"]) == 1
