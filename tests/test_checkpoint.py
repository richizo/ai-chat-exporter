"""Testes do sistema de checkpoint."""

import json
from pathlib import Path

import pytest
from ai_chat_exporter import checkpoint
from ai_chat_exporter.models import Conversation, ThreadMeta


def _make_conv(cid: str, platform: str = "Test") -> Conversation:
    return Conversation(
        id=cid, title=f"Conv {cid}", url=f"https://example.com/c/{cid}",
        created_at="2024-01-01T00:00:00Z", exported_at="2024-06-01T00:00:00Z",
        space_id=None, space_name=None, turns=[], sources=[],
    )


def _make_thread(tid: str) -> ThreadMeta:
    return ThreadMeta(id=tid, title=f"Thread {tid}", created_at="",
                      space_id=None, space_name=None)


class TestSaveLoad:
    def test_roundtrip(self, tmp_path):
        convs = [_make_conv("1"), _make_conv("2")]
        failed = [_make_thread("3")]
        path = tmp_path / "checkpoint.json"

        checkpoint.save(convs, failed, path)
        loaded_convs, loaded_failed = checkpoint.load(path)

        assert len(loaded_convs) == 2
        assert len(loaded_failed) == 1
        assert loaded_convs[0]["id"] == "1"
        assert loaded_failed[0]["id"] == "3"

    def test_load_missing_file(self, tmp_path):
        convs, failed = checkpoint.load(tmp_path / "nonexistent.json")
        assert convs == []
        assert failed == []

    def test_load_corrupted_file(self, tmp_path):
        path = tmp_path / "checkpoint.json"
        path.write_text("not valid json", encoding="utf-8")
        convs, failed = checkpoint.load(path)
        assert convs == []
        assert failed == []

    def test_load_partial_keys(self, tmp_path):
        path = tmp_path / "checkpoint.json"
        path.write_text(json.dumps({"conversations": [{"id": "x"}]}), encoding="utf-8")
        convs, failed = checkpoint.load(path)
        assert len(convs) == 1
        assert failed == []

    def test_save_overwrites(self, tmp_path):
        path = tmp_path / "checkpoint.json"
        checkpoint.save([_make_conv("a")], [], path)
        checkpoint.save([_make_conv("b"), _make_conv("c")], [], path)
        convs, _ = checkpoint.load(path)
        assert len(convs) == 2
        assert convs[0]["id"] == "b"


class TestDelete:
    def test_delete_existing(self, tmp_path):
        path = tmp_path / "checkpoint.json"
        path.write_text("{}", encoding="utf-8")
        assert path.exists()
        checkpoint.delete(path)
        assert not path.exists()

    def test_delete_missing_is_noop(self, tmp_path):
        path = tmp_path / "checkpoint.json"
        checkpoint.delete(path)  # deve passar sem exceção


class TestLoadExportedIds:
    def _write_export(self, path: Path, platform: str, conv_ids: list[str],
                      space_ids: dict[str, list[str]] | None = None) -> None:
        data = {
            "platform": platform,
            "conversations": [{"id": cid} for cid in conv_ids],
            "by_space": {
                k: [{"id": sid} for sid in ids]
                for k, ids in (space_ids or {}).items()
            },
        }
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_collects_ids_from_conversations(self, tmp_path):
        self._write_export(tmp_path / "chatgpt_20240101.json", "chatgpt", ["a", "b", "c"])
        ids = checkpoint.load_exported_ids(tmp_path, "chatgpt")
        assert ids == {"a", "b", "c"}

    def test_collects_ids_from_by_space(self, tmp_path):
        self._write_export(
            tmp_path / "perplexity_20240101.json", "perplexity",
            conv_ids=["x"],
            space_ids={"Space A": ["y", "z"]},
        )
        ids = checkpoint.load_exported_ids(tmp_path, "perplexity")
        assert ids == {"x", "y", "z"}

    def test_accumulates_across_multiple_files(self, tmp_path):
        self._write_export(tmp_path / "chatgpt_20240101.json", "chatgpt", ["a", "b"])
        self._write_export(tmp_path / "chatgpt_20240201.json", "chatgpt", ["c", "d"])
        ids = checkpoint.load_exported_ids(tmp_path, "chatgpt")
        assert ids == {"a", "b", "c", "d"}

    def test_ignores_other_platforms(self, tmp_path):
        self._write_export(tmp_path / "chatgpt_20240101.json", "chatgpt", ["a"])
        self._write_export(tmp_path / "grok_20240101.json", "grok", ["b"])
        ids = checkpoint.load_exported_ids(tmp_path, "chatgpt")
        assert ids == {"a"}
        assert "b" not in ids

    def test_empty_directory(self, tmp_path):
        ids = checkpoint.load_exported_ids(tmp_path, "chatgpt")
        assert ids == set()

    def test_skips_corrupted_files(self, tmp_path):
        (tmp_path / "chatgpt_bad.json").write_text("broken", encoding="utf-8")
        self._write_export(tmp_path / "chatgpt_ok.json", "chatgpt", ["good"])
        ids = checkpoint.load_exported_ids(tmp_path, "chatgpt")
        assert "good" in ids
