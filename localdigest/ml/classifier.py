"""P4 通知分类器推理层：置信度三区分流 + 全量 LLM 逃生。

设计原则（与 模块化改造计划.md P4 对齐）：
- 只回答「这条窗口文本是不是通知」，输出 0..1 概率；不做标题/时间/分类抽取。
- ``drop_below`` 以下：高置信非通知 → 调用方可直接丢弃，不送 LLM（省 token 的主来源）。
- ``direct_above`` 以上：高置信通知，默认 **None（关闭直通）**。因为分类器给不了
  结构化字段，直通只能用规则兜底抽取（rule_based_notice），会拉低待办质量；
  只有用户在设置里显式打开并接受质量折损时才启用。
- 中间区：送 LLM 判定 + 抽取（保持现有链路与结构化质量）。

可用性铁律：sklearn 未装 / joblib 权重缺失 / 权重损坏 / 版本不匹配 / 任何异常，
``is_available()`` 返回 False、``classify_window()`` 返回 None，调用方据此回落
全量 LLM。绝不让分类器把主判定链弄崩。

权重与元信息放在 ``models/``：
- ``notice_classifier.joblib``：TfidfVectorizer + LogisticRegression 的 Pipeline
- ``notice_classifier.meta.json``：训练样本数/正样本召回/阈值校准/特征配置/日期
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# 权重目录优先级：显式环境变量 > 项目根 models/。打包后 spec 会把 models/ 嵌入到
# 应用目录，__file__ 的父链仍指向 _internal/localdigest/ml，故用 cwd 与 exe 目录兜底。
_MODEL_FILENAME = "notice_classifier.joblib"
# 轻量权重优先：纯标准库推理，不加载 sklearn/numpy/scipy，主进程常驻省约 130MB。
# 缺失/损坏时自动回退到上面的 joblib 原权重，行为保持兼容。
_PURE_FILENAME = "notice_classifier.pure.json"
_META_FILENAME = "notice_classifier.meta.json"

_lock = threading.RLock()
_model: Any = None
_meta: dict = {}
_load_attempted: bool = False
_load_error: str = ""
_model_source: str = ""   # "pure" / "sklearn" / ""


@dataclass
class ClassifierDecision:
    """一次分类结果。prob 为「是通知」的概率 [0,1]。"""

    prob: float
    action: str          # "drop" / "llm" / "direct"
    used_threshold: float


def model_dir() -> Path:
    override = os.environ.get("LOCALDIGEST_MODEL_DIR", "").strip()
    if override:
        return Path(override)
    # 源码运行：项目根 = localdigest/ml/../..
    root = Path(__file__).resolve().parents[2]
    return root / "models"


def _candidate_dirs() -> list[Path]:
    # 显式环境变量是权威路径：指定了就不再回退默认目录，避免「指向空目录却静默
    # 用回旧权重」这类难排查的行为（也让测试能可靠模拟权重缺失）。
    if os.environ.get("LOCALDIGEST_MODEL_DIR", "").strip():
        return [model_dir()]
    dirs = [model_dir()]
    # 打包后 cwd 可能是安装目录，追加兜底
    for base in (Path.cwd(), Path(os.environ.get("LOCALDIGEST_APP_DIR", "."))):
        cand = base / "models"
        if cand not in dirs:
            dirs.append(cand)
    return dirs


def _locate(filename: str) -> Path | None:
    for d in _candidate_dirs():
        p = d / filename
        if p.is_file():
            return p
    return None


def reset_for_test() -> None:
    """清空缓存（单测用：注入临时权重后重新加载）。"""
    global _model, _meta, _load_attempted, _load_error, _model_source
    with _lock:
        _model = None
        _meta = {}
        _load_attempted = False
        _load_error = ""
        _model_source = ""


def load_model(force: bool = False) -> Any:
    """懒加载权重，返回可 predict_proba 的对象或 None。

    优先走纯标准库轻量权重（不 import sklearn/numpy/scipy，省约 130MB 常驻）；
    缺失/损坏才回退 joblib 原权重。线程安全，失败只记录一次错误。
    """
    global _model, _meta, _load_attempted, _load_error, _model_source
    with _lock:
        if _load_attempted and not force:
            return _model
        _load_attempted = True
        _model = None
        _meta = {}
        _load_error = ""
        _model_source = ""

        pure_path = _locate(_PURE_FILENAME)
        if pure_path is not None:
            try:
                from localdigest.ml import pure_model
                obj = pure_model.load(pure_path)
                if hasattr(obj, "predict_proba"):
                    _model = obj
                    _model_source = "pure"
                    # 导出脚本把阈值/指标一起塞进 JSON；没有则回读独立 meta
                    embedded = getattr(pure_model, "_last_meta", None)
                    _meta = embedded or {}
            except Exception as e:  # noqa: BLE001 —— 轻量权重坏了就走原权重
                _load_error = f"轻量权重不可用：{type(e).__name__}: {e}"

        if _model is None:
            path = _locate(_MODEL_FILENAME)
            if path is None:
                _load_error = _load_error or "权重文件缺失"
                return None
            try:
                import joblib  # type: ignore[import-untyped]
                obj = joblib.load(path)
                # duck typing：必须是可 predict_proba 的 pipeline
                if not hasattr(obj, "predict_proba"):
                    raise TypeError("权重对象不支持 predict_proba")
                _model = obj
                _model_source = "sklearn"
            except Exception as e:  # noqa: BLE001 —— 任何异常都降级
                _model = None
                _meta = {}
                _model_source = ""
                _load_error = f"{type(e).__name__}: {e}"
                return None

        meta_path = _locate(_META_FILENAME)
        if meta_path is not None and not _meta:
            try:
                _meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                _meta = {}
        return _model


def model_source() -> str:
    """当前生效的权重来源："pure" / "sklearn" / ""（未加载）。"""
    load_model()
    return _model_source


def is_available() -> bool:
    return load_model() is not None


def model_meta() -> dict:
    load_model()
    return dict(_meta)


def last_error() -> str:
    return _load_error


def classify_window(window_text: str, *, drop_below: float | None = None,
                    direct_above: float | None = None) -> ClassifierDecision | None:
    """返回窗口文本的通知概率与分流动作；不可用/异常时返回 None（回落全量 LLM）。

    ``drop_below`` / ``direct_above`` 由调用方传入（来自 settings），None 时取
    权重 meta 里训练时校准的阈值，再退回保守默认（drop=0.35，direct=None）。
    """
    model = load_model()
    if model is None or not (window_text or "").strip():
        return None
    calib = _meta.get("thresholds") or {}
    low = drop_below if drop_below is not None else calib.get("drop_below", 0.35)
    high = direct_above if direct_above is not None else calib.get("direct_above")
    try:
        low = float(low)
        high = None if high is None else float(high)
    except (TypeError, ValueError):
        low, high = 0.35, None
    try:
        # Pipeline 含 vectorizer，直接吃原始文本
        prob = float(model.predict_proba([window_text])[0][1])
    except Exception:
        return None
    if not (0.0 <= prob <= 1.0):
        return None
    if prob < low:
        action, used = "drop", low
    elif high is not None and prob >= high:
        action, used = "direct", high
    else:
        action, used = "llm", low
    return ClassifierDecision(prob=prob, action=action, used_threshold=used)


def reload_model() -> Any:
    """强制重新加载（训练出新权重后调用，无需重启进程）。"""
    return load_model(force=True)
