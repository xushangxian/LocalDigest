"""LLM 后端适配（同步）：Ollama / OpenAI 兼容 / Fake（测试用）。"""

from __future__ import annotations

import threading
from typing import Protocol
from urllib.parse import urlsplit

import httpx




def normalize_endpoint(endpoint: str) -> str:
    """补齐 endpoint 缺失的协议头，并去掉尾部斜杠。

    设置页允许只填 ``api.siliconflow.cn/v1`` 或 ``localhost:11434``；
    httpx 对无 scheme 的 URL 会直接抛 ``UnsupportedProtocol``，使每轮判定
    全部失败、消息只能走规则兜底（表现为审批里出现「截止时间27日」这类
    断章取义的标题）。这里在**后端构造时**统一补全，覆盖扫描、测试连接、
    附件摘要、旧 GUI 四条调用路径，而不需要用户重新填写设置。

    - ``localhost`` / ``127.0.0.1`` / ``0.0.0.0`` / ``[::1]`` → ``http://``
    - 其它域名/IP → ``https://``（主流 OpenAI 兼容服务均为 HTTPS）
    - 已带 ``http://`` / ``https://`` 的原样保留（仅去尾部 ``/``）
    """
    e = (endpoint or "").strip().rstrip("/")
    if not e:
        return ""
    if e.startswith(("http://", "https://")):
        return e
    host = urlsplit("//" + e).hostname or ""
    if host.lower() in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
        return "http://" + e
    return "https://" + e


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


# ---------------------------------------------------------------- token 台账
# 进程级累计，按「本地 Ollama / 网络 API」分开记。后端实例每轮扫描都新建，
# 实例里的 usage 只反映单次调用；台账把跨轮/跨页面的消耗累计起来，供界面显示
# 「网络 API 一共烧了多少 token」。api_key 绝不进日志。
_LEDGER_LOCK = threading.Lock()
_LEDGER: dict[str, dict] = {"local": empty_usage(), "api": empty_usage()}


def usage_ledger() -> dict:
    """按层返回进程级累计用量快照（深拷贝，调用方改动不影响台账）。

    返回 ``{"local": {...}, "api": {...}}``，每层结构与 :func:`empty_usage` 相同。
    """
    with _LEDGER_LOCK:
        return {k: dict(v) for k, v in _LEDGER.items()}


def reset_usage_ledger() -> None:
    """清空进程累计（测试 / 用户手动清零用）。"""
    with _LEDGER_LOCK:
        for k in _LEDGER:
            _LEDGER[k] = empty_usage()


def _add_to_ledger(layer: str, p: int, c: int) -> None:
    with _LEDGER_LOCK:
        u = _LEDGER.setdefault(layer, empty_usage())
        u["calls"] += 1
        u["prompt_tokens"] += p
        u["completion_tokens"] += c
        u["total_tokens"] += p + c
        if p or c:
            u["reported"] = True


class _UsageRecorder:
    """给后端记录 token 用量。``complete`` 里每调一次模型累加一次。

    子类用 ``layer`` / ``layer_label`` 标明「本地模型 / 网络 API」，
    每次调用写一条结构化日志（analysis.log）并累加到进程台账。
    """

    layer = "local"          # local / api / fake
    layer_label = "本地模型"  # 日志与界面展示用
    kind = "unknown"

    def __init__(self) -> None:
        self.usage = empty_usage()

    def reset_usage(self) -> None:
        self.usage = empty_usage()

    def record_rule_drop(self) -> None:
        """规则前置拦截一条（未调模型）。供 pipeline_metrics 统计规则省下的调用。"""
        self.usage["rule_drops"] = int(self.usage.get("rule_drops", 0)) + 1

    def _record_usage(self, prompt_tokens=None, completion_tokens=None,
                      *, model: str = "") -> None:
        u = self.usage
        u["calls"] += 1
        p = int(prompt_tokens or 0)
        c = int(completion_tokens or 0)
        if prompt_tokens is None and completion_tokens is None:
            _add_to_ledger(self.layer, 0, 0)
            self._log_call(model, 0, 0, reported=False)
            return
        u["prompt_tokens"] += p
        u["completion_tokens"] += c
        u["total_tokens"] += p + c
        u["reported"] = True
        _add_to_ledger(self.layer, p, c)
        self._log_call(model, p, c, reported=bool(p or c))

    def _log_call(self, model: str, p: int, c: int, *, reported: bool) -> None:
        """每次模型调用写一行结构化日志到 analysis.log（不刷 GUI 主日志）。

        格式：``[LLM-CALL layer=<层> kind=<类型> model=<模型> prompt=<N>
        completion=<M> total=<K>]``。跨机排障可 ``grep 'LLM-CALL'`` 看每次
        调用送哪一层、花多少 token；FakeBackend 不发真实请求，不记台账噪声。
        """
        if self.layer == "fake":
            return
        try:
            from localdigest import runlog
            total = p + c
            usage_txt = (f"prompt={p} completion={c} total={total}"
                         if reported else "未返回用量")
            runlog.detail(
                f"[LLM-CALL layer={self.layer_label} kind={self.kind} "
                f"model={model or getattr(self, 'model', '') or '-'} "
                f"endpoint={self.endpoint or '-'} {usage_txt}]",
                topic="analysis")
        except Exception:  # noqa: BLE001 —— 日志绝不阻断判定
            pass


class OllamaBackend(_UsageRecorder):
    layer = "local"
    layer_label = "本地Ollama"
    kind = "ollama"

    def __init__(self, endpoint: str = "http://127.0.0.1:11434", model: str = "qwen3.6:35b"):
        super().__init__()
        self.endpoint = normalize_endpoint(endpoint)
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
            self._record_usage(data.get("prompt_eval_count"), data.get("eval_count"),
                               model=m)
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
        self._record_usage(data.get("prompt_eval_count"), data.get("eval_count"),
                           model=model)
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
    e = normalize_endpoint(endpoint)
    if e.endswith("/chat/completions"):
        return e
    return e + "/chat/completions"


class OpenAICompatBackend(_UsageRecorder):
    layer = "api"
    layer_label = "网络API"
    kind = "openai_compat"

    def __init__(self, endpoint: str, model: str, api_key: str = "", timeout: float = 180.0):
        super().__init__()
        self.endpoint = normalize_endpoint(endpoint)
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
        self._record_usage(usage.get("prompt_tokens"), usage.get("completion_tokens"),
                           model=model or self.model)
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"API 返回空 choices：{data}")
        msg = choices[0].get("message") or {}
        # 推理模型（如 DeepSeek-R1 类）有时 content 为空，正文在 reasoning_content
        content = msg.get("content") or msg.get("reasoning_content") or ""
        return content


class FakeBackend(_UsageRecorder):
    """测试用：固定返回一段文本，不发网络请求（因此也没有 token 用量）。"""

    layer = "fake"
    layer_label = "测试"
    kind = "fake"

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