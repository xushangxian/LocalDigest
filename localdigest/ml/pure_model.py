"""纯标准库实现的 TF-IDF + LogisticRegression 二分类推理。

用途：替代 sklearn 常驻。训练仍在 sklearn 侧完成，权重由
``tools/export_pure_classifier.py`` 导出到 ``models/notice_classifier.pure.json``；
运行时只读 JSON + ``math`` / ``unicodedata``，不 import numpy/scipy/sklearn/joblib，
主进程常驻内存因此不再多出约 130MB。

与 sklearn 对齐的关键点（导出时固定为同一组参数）：
- analyzer='char'，ngram_range=(1,3)，lowercase=True，strip_accents='unicode'
- sublinear_tf=True：tf = 1 + log(count)
- smooth_idf=True：idf 已在导出文件里算好（log((1+n)/(1+df)) + 1）
- 行向量 L2 归一化后做线性打分，sigmoid 给出正类概率

任何异常都由调用方 classifier.load_model() 捕获并回退到原 joblib 权重。
"""
from __future__ import annotations

import json
import math
import unicodedata
from pathlib import Path
from typing import Iterable

_FORMAT = "pure-tfidf-logistic-v1"

# load() 顺带把导出文件里嵌入的阈值/指标交给 classifier，避免两份 meta 漂移。
_last_meta: dict = {}


def _strip_accents(text: str) -> str:
    """等价于 sklearn 的 strip_accents='unicode'。"""
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text)
        if unicodedata.category(ch) != "Mn"
    )


class PureTfidfLogistic:
    """只依赖标准库的推理器；接口兼容 sklearn Pipeline 的 predict_proba。"""

    def __init__(self, vocabulary: dict[str, int], idf: list[float],
                 coef: list[float], intercept: float) -> None:
        self.vocabulary = vocabulary
        self.idf = idf
        self.coef = coef
        self.intercept = intercept

    def _preprocess(self, text: str) -> str:
        # sklearn 内部顺序：先 strip_accents，再 lowercase。
        return _strip_accents(str(text)).lower()

    def _char_ngrams(self, text: str) -> Iterable[str]:
        for n in (1, 2, 3):
            end = len(text) - n + 1
            for i in range(max(0, end)):
                yield text[i:i + n]

    def _vectorize(self, text: str) -> dict[int, float]:
        counts: dict[int, float] = {}
        for gram in self._char_ngrams(self._preprocess(text)):
            idx = self.vocabulary.get(gram)
            if idx is None:
                continue
            counts[idx] = counts.get(idx, 0.0) + 1.0
        if not counts:
            return {}
        # sublinear_tf + 已平滑的 idf
        values = {i: (1.0 + math.log(c)) * self.idf[i]
                  for i, c in counts.items()}
        norm = math.sqrt(sum(v * v for v in values.values()))
        if norm > 0:
            values = {i: v / norm for i, v in values.items()}
        return values

    def predict_proba(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for text in texts:
            vec = self._vectorize(text)
            score = self.intercept
            for idx, value in vec.items():
                score += self.coef[idx] * value
            # logliblinear 的二分类正类概率
            if score >= 0:
                z = math.exp(-score)
                prob = 1.0 / (1.0 + z)
            else:
                z = math.exp(score)
                prob = z / (1.0 + z)
            out.append([1.0 - prob, prob])
        return out


def load(path: str | Path) -> PureTfidfLogistic:
    """从导出 JSON 构造推理器。格式不符直接抛异常，由上层降级。"""
    global _last_meta
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    _last_meta = dict(payload.get("meta") or {})
    if payload.get("format") != _FORMAT:
        raise ValueError(f"不支持的轻量权重格式：{payload.get('format')!r}")
    cfg = payload.get("feature_config") or {}
    if cfg.get("analyzer") != "char" or cfg.get("ngram_range") != [1, 3]:
        raise ValueError("轻量权重的特征配置与当前推理器不匹配")
    model = PureTfidfLogistic(
        vocabulary=payload["vocabulary"],
        idf=[float(x) for x in payload["idf"]],
        coef=[float(x) for x in payload["coef"]],
        intercept=float(payload["intercept"]),
    )
    size = len(model.vocabulary)
    if not (len(model.idf) == size and len(model.coef) == size):
        raise ValueError("轻量权重维度不一致")
    return model
