"""本地分类器子包（P4）。

只做「是否通知」二分类与置信度分流；结构化抽取仍由 LLM 负责。
任何依赖缺失/权重损坏都降级为全量 LLM，绝不让判定链启动失败。
"""

from .classifier import (  # noqa: F401
    ClassifierDecision,
    classify_window,
    is_available,
    load_model,
    model_meta,
    model_source,
    reload_model,
    reset_for_test,
)
