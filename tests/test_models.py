"""Testes dos modelos de dados e ExportConfig."""

from ai_chat_exporter.models import Conversation, ExportConfig, ThreadMeta


class TestExportConfig:
    def test_defaults(self):
        cfg = ExportConfig()
        assert cfg.output_dir == "export"
        assert cfg.login_timeout_sec == 180
        assert cfg.page_delay_ms == 1200
        assert cfg.max_retries == 3
        assert cfg.api_limit == 50
        assert cfg.use_checkpoint is True
        assert cfg.headless is False
        assert cfg.profile_dir is None
        assert cfg.cdp_url is None
        assert cfg.incremental is True

    def test_custom_values(self):
        cfg = ExportConfig(
            output_dir="out",
            login_timeout_sec=60,
            headless=True,
            incremental=False,
            cdp_url="http://localhost:9222",
        )
        assert cfg.output_dir == "out"
        assert cfg.login_timeout_sec == 60
        assert cfg.headless is True
        assert cfg.incremental is False
        assert cfg.cdp_url == "http://localhost:9222"


class TestThreadMeta:
    def test_construction(self):
        t = ThreadMeta(id="x1", title="Hello", created_at="2024-01-01T00:00:00Z",
                       space_id=None, space_name=None)
        assert t["id"] == "x1"
        assert t["title"] == "Hello"
        assert t["space_id"] is None

    def test_with_space(self):
        t = ThreadMeta(id="x2", title="Work thread", created_at="",
                       space_id="sp1", space_name="Trabalho")
        assert t["space_id"] == "sp1"
        assert t["space_name"] == "Trabalho"


class TestConversation:
    def test_construction(self):
        conv = Conversation(
            id="abc",
            title="Test",
            url="https://example.com/c/abc",
            created_at="2024-01-01T00:00:00Z",
            exported_at="2024-06-01T00:00:00Z",
            space_id=None,
            space_name=None,
            turns=[{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello"}],
            sources=[{"url": "https://example.com", "title": "Example"}],
        )
        assert conv["id"] == "abc"
        assert len(conv["turns"]) == 2
        assert conv["turns"][0]["role"] == "user"
        assert len(conv["sources"]) == 1
