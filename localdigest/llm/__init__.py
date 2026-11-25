"""迭代 7 · LLM 管道：把 pending 消息喂给 LLM，识别「通知」→ 生成待办。

设计（与迭代 6 的同步扫描保持一致）：
- backends.py  —— 后端适配（Ollama / OpenAI 兼容 / Fake），同步 ``complete(prompt)``
- prompts.py   —— 通知识别 Prompt + 上下文组装
- pipeline.py  —— JSON 容错解析 + 单条分析 + 待办转换（幂等）+ run_pipeline 集成
"""

from localdigest.llm.backends import (FakeBackend, LLMBackend, OllamaBackend,
                                      OpenAICompatBackend)
from localdigest.llm.pipeline import (
    analyze_message,
    extract_json,
    notice_to_todo_op,
    run_pipeline,
    upsert_notice_todo,
)

__all__ = [
    "LLMBackend", "OllamaBackend", "OpenAICompatBackend", "FakeBackend",
    "extract_json", "analyze_message", "notice_to_todo_op",
    "upsert_notice_todo", "run_pipeline",
]