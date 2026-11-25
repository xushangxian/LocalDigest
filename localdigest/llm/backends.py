"""LLM 后端适配（同步）：Ollama / OpenAI 兼容 / Fake（测试用）。"""

from __future__ import annotations

from typing import Protocol

import httpx


class LLMBackend(Protocol):
    def complete(self, prompt: str, model: str = "") -> str:
        """返回模型原始文本输出。"""
        ...


def empty_usage() -> dict:
    """一次（或多次）调用的 token 用量累加器。

    ``reported`` = 后端是否真的回了用量：Ollama 回 ``prompt_eval_count`` /
    ``eval_count``，OpenAI 兼容接口回 ``usage``；Fake / 部分兼容服务没有，
    此时保持 False，界面显示「该后端未返回用量」而不是假的 0。
    """
    return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
            "calls": 0, "reported": False, "rule_drops": 0}


class _UsageRecorder:
    """给后端记录 token 用量。``complete`` 里每调一次模型累加一次。"""

    def __init__(self) -> None:
        self.usage = empty_usage()

    def reset_usage(self) -> None:
        self.usage = empty_usage()

    def record_rule_drop(self) -> None:
        """规则前置拦截一条（未调模型）。供 pipeline_metrics 统计规则省下的调用。"""
        self.usage["rule_drops"] = int(self.usage.get("rule_drops", 0)) + 1

    def _record_usage(self, prompt_tokens=None, completion_tokens=None) -> None:
        u = self.usage
        u["calls"] += 1
        if prompt_tokens is None and completion_tokens is None:
            return
        p = int(prompt_tokens or 0)
        c = int(completion_tokens or 0)
        u["prompt_tokens"] += p
        u["completion_tokens"] += c
        u["total_tokens"] += p + c
        u["reported"] = True


class OllamaBackend(_UsageRecorder):
    def __init__(self, endpoint: str = "http://127.0.0.1:11434", model: str = "qwen3.6:35b"):
        super().__init__()
        self.endpoint = endpoint.rstrip("/")
        self.model = model

    def complete(self, prompt: str, model: str = "") -> str:
        m = model or self.model
        r = httpx.post(
            f"{self.endpoint}/api/chat",
            json={"model": m,
                  "messages": [{"role": "user", "content": str(prompt)}],
                  "stream": False},
            timeout=120.0,
        )
        if r.status_code < 400:
            data = r.json()
            self._record_usage(data.get("prompt_eval_count"), data.get("eval_count"))
            return data["message"]["content"]

        detail = _error_detail(r)
        # 旧版/部分 Ollama 的 /api/chat 会把 messages.content（其实是字符串）
        # 在服务端误解析成数组而报错；退回单段 /api/generate，它只收一个字符串
        # prompt、没有 messages 结构，绕开该 schema bug。
        if "content" in detail and ("cannot unmarshal" in detail or "array" in detail):
            return self._generate(prompt, m)
        raise RuntimeError(f"Ollama {r.status_code}: {detail}")

    def _generate(self, prompt: str, model: str) -> str:
        r = httpx.post(
            f"{self.endpoint}/api/generate",
            json={"model": model, "prompt": str(prompt), "stream": False},
            timeout=120.0,
        )
        if r.status_code >= 400:
            raise RuntimeError(f"Ollama {r.status_code}: {_error_detail(r)}")
        data = r.json()
        self._record_usage(data.get("prompt_eval_count"), data.get("eval_count"))
        return data["response"]


def _error_detail(r: httpx.Response) -> str:
    """从 Ollama / OpenAI 兼容的错误响应里抠出可读的错误文本。"""
    try:
        err = r.json().get("error")
        if isinstance(err, dict):
            return err.get("message") or str(err)
        return err or r.text
    except Exception:  # noqa: BLE001
        return r.text


def openai_chat_url(endpoint: str) -> str:
    """把用户填的 base_url 规范化成 chat/completions 地址。

    设置页让用户填 https://api.siliconflow.cn/v1 这类 base_url；
    如果已经填了完整路径就原样使用，避免拼出 /v1/chat/completions/chat/completions。
    """
    e = (endpoint or "").strip().rstrip("/")
    if e.endswith("/chat/completions"):
        return e
    return e + "/chat/completions"


class OpenAICompatBackend(_UsageRecorder):
    def __init__(self, endpoint: str, model: str, api_key: str = "", timeout: float = 180.0):
        super().__init__()
        self.endpoint = endpoint.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout

    def complete(self, prompt: str, model: str = "") -> str:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        r = httpx.post(
            openai_chat_url(self.endpoint),
            headers=headers,
            json={"model": model or self.model,
                  "messages": [{"role": "user", "content": str(prompt)}],
                  "stream": False},
            timeout=self.timeout,
        )
        if r.status_code >= 400:
            raise RuntimeError(f"API {r.status_code}: {_error_detail(r)}")
        data = r.json()
        usage = data.get("usage") or {}
        self._record_usage(usage.get("prompt_tokens"), usage.get("completion_tokens"))
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"API 返回空 choices：{data}")
        msg = choices[0].get("message") or {}
        # 推理模型（如 DeepSeek-R1 类）有时 content 为空，正文在 reasoning_content
        content = msg.get("content") or msg.get("reasoning_content") or ""
        return content


class FakeBackend(_UsageRecorder):
    """测试用：固定返回一段文本，不发网络请求（因此也没有 token 用量）。"""

    def __init__(self, response: str = "{}"):
        super().__init__()
        self.response = response
        self.calls: list[str] = []

    def complete(self, prompt: str, model: str = "") -> str:
        self.calls.append(prompt)
        self._record_usage()
        return self.response


def test_backend(backend: LLMBackend) -> tuple[bool, str]:
    """发一条极短消息验证连通性，返回 (是否成功, 说明)。会发真实网络请求。"""
    try:
        out = backend.complete('只回复两个字：正常')
        text = (out or "").strip().replace("\n", " ")
        return True, text[:80] or "（返回为空）"
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"


def build_backend(kind: str = "", ollama_endpoint: str = "", ollama_model: str = "",
                  openai_endpoint: str = "", openai_model: str = "",
                  openai_api_key: str = "") -> LLMBackend:
    """按配置造一个后端实例。``kind``：ollama / openai / fake。"""
    if kind == "openai":
        return OpenAICompatBackend(openai_endpoint, openai_model, openai_api_key)
    if kind == "fake":
        return FakeBackend()
    return OllamaBackend(ollama_endpoint, ollama_model)