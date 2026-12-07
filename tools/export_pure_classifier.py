"""把 sklearn 训练出的通知分类器导出为纯 Python 轻量权重。

动机：运行时加载 sklearn/numpy/scipy 会让主进程常驻多出约 130MB，
且这 130MB 在 Windows 上即使 del 模块 + gc 也不会归还给系统。
导出后 classifier.py 优先读 JSON 走纯标准库推理，只有轻量权重缺失时才
回退到原 joblib 路径。

用法（项目根目录）：
    .venv/Scripts/python.exe tools/export_pure_classifier.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import joblib  # noqa: E402
import sklearn  # noqa: E402


def main() -> None:
    src = ROOT / "models" / "notice_classifier.joblib"
    dst = ROOT / "models" / "notice_classifier.pure.json"
    meta_path = ROOT / "models" / "notice_classifier.meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}

    pipeline = joblib.load(src)
    steps = dict(getattr(pipeline, "steps", []))
    tfidf = steps.get("tfidf")
    clf = steps.get("clf")
    if tfidf is None or clf is None:
        raise SystemExit("权重不是预期的 TfidfVectorizer + LogisticRegression Pipeline")

    payload = {
        "format": "pure-tfidf-logistic-v1",
        "exported_from_sklearn": sklearn.__version__,
        "feature_config": {
            "analyzer": tfidf.analyzer,
            "ngram_range": list(tfidf.ngram_range),
            "lowercase": bool(tfidf.lowercase),
            "strip_accents": tfidf.strip_accents,
            "sublinear_tf": bool(tfidf.sublinear_tf),
            "smooth_idf": bool(tfidf.smooth_idf),
            "min_df": tfidf.min_df if isinstance(tfidf.min_df, int) else None,
            "max_features": tfidf.max_features,
        },
        "vocabulary": {str(k): int(v) for k, v in tfidf.vocabulary_.items()},
        "idf": [float(x) for x in tfidf.idf_],
        "coef": [float(x) for x in clf.coef_[0]],
        "intercept": float(clf.intercept_[0]),
        "classes": [int(x) for x in clf.classes_],
        "meta": meta,  # 阈值/指标随权重一起走，避免两份文件漂移
    }
    dst.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    print(f"导出完成：{dst}（{dst.stat().st_size / 1024:.1f} KB，{len(payload['vocabulary'])} 个特征）")


if __name__ == "__main__":
    main()
