"""Testes dos helpers do exportador Perplexity (funções puras)."""

import pytest
from ai_chat_exporter.exporters.perplexity import (
    _items_from_response,
    _mine_next_data,
    _parse_space,
    _parse_thread,
)


class TestItemsFromResponse:
    @pytest.mark.parametrize("data, expected_len", [
        ([{"id": "1"}, {"id": "2"}], 2),
        ({"threads": [{"id": "a"}]}, 1),
        ({"items": [{"id": "b"}, {"id": "c"}]}, 2),
        ({"data": [{"id": "d"}]}, 1),
        ({"results": [{"id": "e"}]}, 1),
        ({"conversations": [{"id": "f"}]}, 1),
        ({"collections": [{"id": "g"}]}, 1),
        ({"spaces": [{"id": "h"}]}, 1),
        ({"searches": [{"id": "i"}]}, 1),
        # não-lista ou vazia
        ({}, 0),
        ({"threads": []}, 0),
        (None, 0),
        ("string", 0),
    ])
    def test_formats(self, data, expected_len):
        result = _items_from_response(data)
        assert len(result) == expected_len

    def test_filters_non_dicts_from_list(self):
        result = _items_from_response([{"id": "ok"}, "not a dict", 42, None])
        assert len(result) == 1
        assert result[0]["id"] == "ok"


class TestParseThread:
    def test_with_uuid(self):
        item = {"uuid": "abc-123", "title": "My search", "created_at": "2024-01-01T00:00:00Z"}
        t = _parse_thread(item)
        assert t is not None
        assert t["id"] == "abc-123"
        assert t["title"] == "My search"

    def test_with_id(self):
        item = {"id": "xyz", "query": "What is Python?"}
        t = _parse_thread(item)
        assert t is not None
        assert t["id"] == "xyz"
        assert t["title"] == "What is Python?"  # usa query como fallback

    def test_with_backend_uuid(self):
        item = {"backend_uuid": "bu-001"}
        t = _parse_thread(item)
        assert t is not None
        assert t["id"] == "bu-001"

    def test_with_slug(self):
        item = {"slug": "my-slug-AV9.unQORkes"}
        t = _parse_thread(item)
        assert t is not None
        assert t["id"] == "my-slug-AV9.unQORkes"

    def test_with_space_info(self):
        item = {"uuid": "t1", "title": "Thread"}
        t = _parse_thread(item, space_id="sp1", space_name="Work")
        assert t is not None
        assert t["space_id"] == "sp1"
        assert t["space_name"] == "Work"

    def test_missing_id_returns_none(self):
        assert _parse_thread({}) is None
        assert _parse_thread({"title": "no id"}) is None

    def test_default_title(self):
        item = {"uuid": "t1"}
        t = _parse_thread(item)
        assert t is not None
        assert t["title"] == "Sem título"

    def test_timestamp_fallbacks(self):
        for ts_key in ("created_at", "createdAt", "timestamp"):
            item = {"uuid": "t1", ts_key: "2024-03-01"}
            t = _parse_thread(item)
            assert t is not None
            assert t["created_at"] == "2024-03-01"


class TestParseSpace:
    def test_with_uuid(self):
        item = {"uuid": "sp1", "title": "My Space"}
        sp = _parse_space(item)
        assert sp is not None
        assert sp["id"] == "sp1"
        assert sp["name"] == "My Space"

    def test_with_id(self):
        item = {"id": "sp2", "name": "Work"}
        sp = _parse_space(item)
        assert sp is not None
        assert sp["id"] == "sp2"
        assert sp["name"] == "Work"

    def test_with_collection_id(self):
        item = {"collection_id": "col1", "collection_name": "Research"}
        sp = _parse_space(item)
        assert sp is not None
        assert sp["id"] == "col1"
        assert sp["name"] == "Research"

    def test_missing_id_returns_none(self):
        assert _parse_space({}) is None

    def test_default_name(self):
        item = {"uuid": "sp3"}
        sp = _parse_space(item)
        assert sp is not None
        assert sp["name"] == "Space"


class TestMineNextData:
    def test_flat_threads(self):
        threads, spaces = {}, {}
        data = {"threads": [{"uuid": "t1", "title": "Thread 1"}]}
        _mine_next_data(data, threads, spaces)
        assert "t1" in threads

    def test_nested_threads(self):
        threads, spaces = {}, {}
        data = {
            "pageProps": {
                "initialData": {
                    "threads": [{"uuid": "t2", "title": "Nested"}]
                }
            }
        }
        _mine_next_data(data, threads, spaces)
        assert "t2" in threads

    def test_spaces(self):
        threads, spaces = {}, {}
        data = {"collections": [{"uuid": "sp1", "title": "My Space",
                                  "is_public": True, "description": "desc"}]}
        _mine_next_data(data, threads, spaces)
        assert "sp1" in spaces

    def test_list_with_container(self):
        # Lista no topo só é processada se os itens tiverem chaves container
        # (_items_from_response requer "threads", "items", etc.)
        threads, spaces = {}, {}
        data = [{"threads": [{"uuid": "t3", "title": "T3"}]}]
        _mine_next_data(data, threads, spaces)
        assert "t3" in threads

    def test_bare_list_not_processed(self):
        # Lista de objetos brutos sem chave container não gera threads
        threads, spaces = {}, {}
        _mine_next_data([{"uuid": "t4", "title": "T4"}], threads, spaces)
        assert "t4" not in threads  # comportamento esperado

    def test_no_duplicate_insertion(self):
        threads, spaces = {}, {}
        data = {"threads": [
            {"uuid": "t1", "title": "First"},
            {"uuid": "t1", "title": "Duplicate"},
        ]}
        _mine_next_data(data, threads, spaces)
        assert len(threads) == 1
        assert threads["t1"]["title"] == "First"
