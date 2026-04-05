"""Testes dos helpers de browser (funções puras, sem Playwright)."""

import pytest
from ai_chat_exporter.browser import normalize_api_response


class TestNormalizeApiResponse:
    @pytest.mark.parametrize("resp, expected_len", [
        # lista direta
        ([{"id": "1"}, {"id": "2"}], 2),
        # chaves conhecidas
        ({"conversations": [{"id": "a"}, {"id": "b"}]}, 2),
        ({"threads": [{"id": "c"}]}, 1),
        ({"items": [{"id": "d"}, {"id": "e"}, {"id": "f"}]}, 3),
        ({"data": [{"id": "g"}]}, 1),
        ({"results": [{"id": "h"}]}, 1),
        ({"chats": [{"id": "i"}]}, 1),
        ({"collections": [{"id": "j"}]}, 1),
        # sem dados
        ({}, 0),
        ({"unknown_key": [{"id": "z"}]}, 0),
        # tipos inválidos
        (None, 0),
        ("string", 0),
        (42, 0),
    ])
    def test_various_formats(self, resp, expected_len):
        result = normalize_api_response(resp)
        assert isinstance(result, list)
        assert len(result) == expected_len

    def test_prefers_first_matching_key(self):
        # "conversations" deve ter precedência sobre "items" (ordem no código)
        resp = {"conversations": [{"id": "conv"}], "items": [{"id": "item1"}, {"id": "item2"}]}
        result = normalize_api_response(resp)
        assert len(result) == 1
        assert result[0]["id"] == "conv"

    def test_empty_list_falls_through(self):
        # Lista vazia não conta — deve retornar [] sem erro
        resp = {"conversations": [], "items": [{"id": "x"}]}
        result = normalize_api_response(resp)
        assert len(result) == 1
        assert result[0]["id"] == "x"
