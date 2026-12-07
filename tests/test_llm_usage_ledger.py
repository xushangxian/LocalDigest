"""运行日志区分送哪一层 + 网络 API token 用量台账。"""
import json

from localdigest.llm import backends as be


class _Resp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        self.text = json.dumps(payload, ensure_ascii=False)

    def json(self):
        return self._payload


def test_layer_labels():
    """每个后端标明自己属于哪一层，日志据此区分。"""
    assert be.OllamaBackend().layer == "local"
    assert be.OllamaBackend().layer_label == "本地Ollama"
    assert be.OpenAICompatBackend("api.x.com/v1", "m").layer == "api"
    assert be.OpenAICompatBackend("api.x.com/v1", "m").layer_label == "网络API"
    assert be.FakeBackend().layer == "fake"


def test_openai_api_token_accumulates_per_call(monkeypatch):
    """模拟网络 API 返回 usage：每次调用都累加到 api 台账，本地台账不动。"""
    be.reset_usage_ledger()
    calls = []

    def fake_post(url, **kw):
        calls.append(url)
        return _Resp({"choices": [{"message": {"content": "[]"}}],
                      "usage": {"prompt_tokens": 100, "completion_tokens": 20,
                                "total_tokens": 120}})

    monkeypatch.setattr(be.httpx, "post", fake_post)
    b = be.OpenAICompatBackend("api.siliconflow.cn/v1", "qwen", "sk-test")
    b.complete("prompt1")
    b.complete("prompt2")

    assert len(calls) == 2
    led = be.usage_ledger()
    assert led["api"]["calls"] == 2
    assert led["api"]["prompt_tokens"] == 200
    assert led["api"]["completion_tokens"] == 40
    assert led["api"]["total_tokens"] == 240
    assert led["api"]["reported"] is True
    # 本地层不受影响
    assert led["local"]["calls"] == 0
    # 实例自身也正确累计
    assert b.usage["total_tokens"] == 240
    assert b.usage["reported"] is True


def test_ollama_token_accumulates_to_local(monkeypatch):
    """Ollama 用 prompt_eval_count/eval_count，累加到 local 台账。"""
    be.reset_usage_ledger()

    def fake_post(url, **kw):
        return _Resp({"message": {"content": "[]"},
                      "prompt_eval_count": 50, "eval_count": 10})

    monkeypatch.setattr(be.httpx, "post", fake_post)
    b = be.OllamaBackend("localhost:11434", "qwen3.6:35b")
    b.complete("prompt")
    led = be.usage_ledger()
    assert led["local"]["calls"] == 1
    assert led["local"]["total_tokens"] == 60
    assert led["api"]["calls"] == 0


def test_no_usage_marks_unreported(monkeypatch):
    """后端没回用量时 reported=False，界面显示「未返回用量」而不是假 0。"""
    be.reset_usage_ledger()

    def fake_post(url, **kw):
        return _Resp({"choices": [{"message": {"content": "[]"}}]})

    monkeypatch.setattr(be.httpx, "post", fake_post)
    b = be.OpenAICompatBackend("api.x.com/v1", "m")
    b.complete("prompt")
    led = be.usage_ledger()
    assert led["api"]["calls"] == 1
    assert led["api"]["reported"] is False
    assert led["api"]["total_tokens"] == 0


def test_llm_call_log_has_layer(monkeypatch, tmp_path):
    """每次调用在 analysis.log 写 [LLM-CALL layer=网络API ...]，可 grep 分层。"""
    be.reset_usage_ledger()
    from localdigest import config as cfg
    monkeypatch.setattr(cfg.config, "log_dir", str(tmp_path))

    def fake_post(url, **kw):
        return _Resp({"choices": [{"message": {"content": "[]"}}],
                      "usage": {"prompt_tokens": 7, "completion_tokens": 3}})

    monkeypatch.setattr(be.httpx, "post", fake_post)
    b = be.OpenAICompatBackend("api.siliconflow.cn/v1", "qwen")
    b.complete("prompt")
    log_file = tmp_path / "analysis.log"
    content = log_file.read_text(encoding="utf-8") if log_file.exists() else ""
    assert "[LLM-CALL" in content
    assert "layer=网络API" in content
    assert "kind=openai_compat" in content
    assert "prompt=7" in content and "completion=3" in content
    # api_key 绝不进日志
    assert "sk-" not in content


def test_reset_ledger():
    be.reset_usage_ledger()
    led = be.usage_ledger()
    assert led["api"]["calls"] == 0
    assert led["local"]["calls"] == 0
