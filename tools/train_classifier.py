"""P4 通知分类器训练脚本（sklearn：字符 ngram TF-IDF + 逻辑回归）。

用法（项目根目录执行）：
    .venv/Scripts/python.exe tools/train_classifier.py
    .venv/Scripts/python.exe tools/train_classifier.py --target 100 --min-positive 20  # 小批验证
    .venv/Scripts/python.exe tools/train_classifier.py --out models/notice_classifier.joblib

数据源：ml_training_data 里的**真实判定样本**（source ∈ llm/backfill/feedback）。
规则廉价负例（rule，刷屏闲聊）与合成样本（synthetic）都不参与训练——前者会把模型
带偏成「什么都判负」，后者只用于验证管线、冒充不得上线。

上线门禁：先跑 check_gate；未通过直接拒绝（除非 --skip-gate，仅供调试）。
三段切分：训练 / 校准 / 独立验证（≈50/25/25）。阈值只在校准集上选，绝不
          接触验证集，避免「既选阈值又当验证」的乐观偏差。
阈值校准：在校准集上找满足「正样本召回 ≥ target_recall」的最高 drop_below，
          宁可少丢（保守），绝不为了省 token 牺牲召回；再在独立验证集上核实
          丢弃区召回（送 LLM 的正样本占比）与负样本丢弃率，结果写入 meta。
产物：models/notice_classifier.joblib（Pipeline）+ notice_classifier.meta.json。

依赖：scikit-learn、joblib（未安装会给出明确提示，不静默失败）。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from localdigest import training_data  # noqa: E402


REAL_SOURCES = ("llm", "backfill", "feedback")


def load_samples(conn: sqlite3.Connection) -> tuple[list[str], list[int]]:
    """读取真实判定样本的窗口文本与标签，按 sample_key 去重（保留最新）。"""
    placeholders = ",".join("?" for _ in REAL_SOURCES)
    rows = conn.execute(
        f"SELECT sample_key, window_text, is_notice, created_at "
        f"FROM ml_training_data WHERE source IN ({placeholders}) "
        f"ORDER BY created_at DESC", REAL_SOURCES).fetchall()
    seen: set[str] = set()
    texts: list[str] = []
    labels: list[int] = []
    for r in rows:
        key = r["sample_key"] if hasattr(r, "keys") else r[0]
        text = r["window_text"] if hasattr(r, "keys") else r[1]
        label = r["is_notice"] if hasattr(r, "keys") else r[2]
        if key in seen or not (text or "").strip():
            continue
        seen.add(key)
        texts.append(str(text))
        labels.append(int(label) or 0)
    return texts, labels


def build_pipeline():
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    # 网格搜索结论（528 条样本）：char 1-3 + C8 + balanced 在召回上最优
    # （正类 R≈92% / P≈90%，drop_below≈0.16 时丢弃约 77% 负样本仍保召回≥95%）。
    # word 分词在该小样本上明显更差（R≈81%），故用字符 ngram 免分词且更稳。
    return Pipeline([
        ("tfidf", TfidfVectorizer(
            analyzer="char", ngram_range=(1, 3), min_df=2,
            max_features=60000, sublinear_tf=True, strip_accents="unicode")),
        ("clf", LogisticRegression(
            C=8.0, class_weight="balanced", max_iter=2000,
            solver="liblinear", random_state=42)),
    ])


def calibrate_drop_below(y_true, probs, target_recall: float) -> float:
    """找满足正样本召回 ≥ target_recall 的最高丢弃阈值（保守、宁可少丢）。

    在全 [0,1] 范围细粒度扫描，取「召回仍达标」的最大阈值。低于该阈值的消息
    才可丢弃，从而在保住召回的前提下最大化省 token。注意：这里用测试集校准，
    对阈值选择有轻微乐观偏差，正式上线建议再用独立验证集复核（毕设可讨论点）。
    """
    import numpy as np
    y = np.asarray(y_true)
    scores = np.asarray(probs)
    pos = y == 1
    if not pos.any():
        return 0.0
    best = 0.0
    for t in np.linspace(0.0, 1.0, 201):
        kept_pos = scores[pos] >= t
        recall = float(kept_pos.sum() / pos.sum())
        if recall >= target_recall:
            best = float(t)
    return round(best, 3)


def verify_drop_zone(y_true, probs, threshold) -> dict:
    """在**未参与阈值选择**的独立验证集上核实丢弃区效果。

    「丢弃区召回」= 送 LLM 的正样本 / 全部正样本，即没有被分类器误丢的
    通知比例——这是 P4 上线安全的核心指标（丢弃区绝不误丢通知）。
    「负样本丢弃率」= 被丢弃的负样本 / 全部负样本，衡量省 token 的效果。
    """
    import numpy as np
    y = np.asarray(y_true)
    scores = np.asarray(probs)
    pos, neg = y == 1, y == 0
    dropped = scores < threshold
    n_pos, n_neg = int(pos.sum()), int(neg.sum())
    dropped_pos = int((dropped & pos).sum())
    dropped_neg = int((dropped & neg).sum())
    kept_pos = n_pos - dropped_pos
    return {
        "threshold": round(float(threshold), 3),
        "n_pos": n_pos,
        "n_neg": n_neg,
        "kept_pos": kept_pos,
        "dropped_pos": dropped_pos,
        "dropped_neg": dropped_neg,
        "drop_zone_recall": round(kept_pos / n_pos, 4) if n_pos else 1.0,
        "neg_drop_rate": round(dropped_neg / n_neg, 4) if n_neg else 0.0,
    }


def evaluate_and_report(model, texts_test, y_test) -> dict:
    from sklearn.metrics import (accuracy_score, classification_report,
                                 confusion_matrix, precision_recall_fscore_support)
    probs = model.predict_proba(texts_test)[:, 1]
    preds = (probs >= 0.5).astype(int)
    cm = confusion_matrix(y_test, preds, labels=[0, 1])
    precision, recall, f1, _ = precision_recall_fscore_support(
        y_test, preds, labels=[0, 1], zero_division=0)
    report = {
        "n_test": len(y_test),
        "accuracy": round(float(accuracy_score(y_test, preds)), 4),
        "negative": {"precision": round(float(precision[0]), 4),
                     "recall": round(float(recall[0]), 4),
                     "f1": round(float(f1[0]), 4)},
        "positive": {"precision": round(float(precision[1]), 4),
                     "recall": round(float(recall[1]), 4),
                     "f1": round(float(f1[1]), 4)},
        "confusion_matrix": {"tn": int(cm[0][0]), "fp": int(cm[0][1]),
                             "fn": int(cm[1][0]), "tp": int(cm[1][1])},
    }
    print("测试集评估：")
    print(f"  样本 {report['n_test']}  accuracy {report['accuracy']:.1%}")
    print(f"  正类  P={report['positive']['precision']:.1%} "
          f"R={report['positive']['recall']:.1%} F1={report['positive']['f1']:.1%}")
    print(f"  负类  P={report['negative']['precision']:.1%} "
          f"R={report['negative']['recall']:.1%} F1={report['negative']['f1']:.1%}")
    print(f"  混淆矩阵 TN/FP/FN/TP = "
          f"{cm[0][0]}/{cm[0][1]}/{cm[1][0]}/{cm[1][1]}")
    return report, probs


def main() -> int:
    ap = argparse.ArgumentParser(description="LocalDigest P4 分类器训练")
    ap.add_argument("--db", default=str(ROOT / "data" / "digest.sqlite3"),
                    help="SQLite 库路径")
    ap.add_argument("--out", default="", help="权重输出路径（默认 models/）")
    ap.add_argument("--target", type=int, default=500, help="门禁样本门槛（默认 500）")
    ap.add_argument("--min-positive", type=int, default=50, help="门禁正样本门槛（默认 50）")
    ap.add_argument("--skip-gate", action="store_true", help="跳过门禁（仅调试）")
    ap.add_argument("--test-ratio", type=float, default=0.25, help="测试集比例")
    ap.add_argument("--target-recall", type=float, default=0.95,
                    help="丢弃阈值校准的目标正样本召回（默认 0.95）")
    args = ap.parse_args()

    try:
        import joblib  # noqa: F401
        import sklearn  # noqa: F401
    except ImportError as e:
        print(f"[错误] 缺少依赖：{e}。请先 pip install scikit-learn joblib", file=sys.stderr)
        return 2

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    try:
        texts, labels = load_samples(conn)
        gate = training_data.check_gate(conn, target=args.target,
                                        min_positive=args.min_positive)
        print(f"真实判定样本：{len(texts)}（正 {sum(labels)} / 负 {len(labels)-sum(labels)}）")
        print(f"上线门禁：{gate['judged']}/{gate['target']} 判定样本，"
              f"正 {gate['judged_positive']}/{gate['min_positive']} → "
              f"{'通过' if gate['passed'] else '未通过'}")
        if not gate["passed"] and not args.skip_gate:
            for reason in gate["reasons"]:
                print(f"  - {reason}", file=sys.stderr)
            print("门禁未通过，拒绝训练。真实样本达标后再跑（或用 --skip-gate 仅调试）。",
                  file=sys.stderr)
            return 3
        if len(set(labels)) < 2:
            print("[错误] 只有单一类别，无法训练", file=sys.stderr)
            return 4
    finally:
        conn.close()

    from sklearn.model_selection import train_test_split
    # 三段切分：训练 / 校准(选阈值) / 独立验证(只核实，不参与任何选择)。
    # 若在同一批数据上既选阈值又当验证，会有乐观偏差；这里刻意隔离校准与验证集。
    texts_trcal, texts_te, y_trcal, y_te = train_test_split(
        texts, labels, test_size=args.test_ratio, random_state=42,
        stratify=labels)
    cal_fraction = 0.5  # 剩余部分的一半作校准 → train/cal/test ≈ 50/25/25
    texts_tr, texts_cal, y_tr, y_cal = train_test_split(
        texts_trcal, y_trcal, test_size=cal_fraction, random_state=42,
        stratify=y_trcal)
    print(f"切分：训练 {len(y_tr)} / 校准 {len(y_cal)} / 独立验证 {len(y_te)}"
          "（阈值只用校准集选，验证集不参与）")

    model = build_pipeline()
    model.fit(texts_tr, y_tr)
    report, probs_test = evaluate_and_report(model, texts_te, y_te)

    probs_cal = model.predict_proba(texts_cal)[:, 1]
    drop_below = calibrate_drop_below(y_cal, probs_cal, args.target_recall)
    print(f"阈值校准（校准集，目标召回 ≥{args.target_recall:.0%}）："
          f"drop_below={drop_below}（低于此值直接丢弃，不送 LLM）")

    # 独立验证集上核实丢弃区真实效果——这是 P4 上线安全的硬指标。
    drop_verify = verify_drop_zone(y_te, probs_test, drop_below)
    zone_ok = drop_verify["drop_zone_recall"] >= args.target_recall
    print(f"丢弃区独立验证（验证集 {len(y_te)} 条，阈值未参与此集选择）：")
    print(f"  丢弃区召回    {drop_verify['drop_zone_recall']:.1%}  "
          f"（送 LLM 正样本 {drop_verify['kept_pos']}/{drop_verify['n_pos']}，"
          f"误丢 {drop_verify['dropped_pos']}）"
          f"  {'✅ 达标' if zone_ok else '❌ 未达标'}")
    print(f"  负样本丢弃率  {drop_verify['neg_drop_rate']:.1%}  "
          f"（{drop_verify['dropped_neg']}/{drop_verify['n_neg']} 条闲聊不送 LLM）")
    if not zone_ok:
        print(f"[警告] 独立验证集丢弃区召回 {drop_verify['drop_zone_recall']:.1%} "
              f"< 目标 {args.target_recall:.0%}——上线前必须解决：可调低目标召回、"
              f"补正样本后重训，或临时设 force_all_llm=true 逃生。", file=sys.stderr)
    if report["positive"]["recall"] < args.target_recall:
        # 上线安全看的是「丢弃区不误丢通知」，不是「全局 0.5 阈值召回」。
        # 全局召回低只说明直接二分类不够好，但本方案从不用 0.5 直接定生死，
        # 中间区一律送 LLM 兜底，故不影响安全；此处如实提示，供毕设讨论数据质量。
        print(f"[说明] 全局 0.5 阈值正样本召回 {report['positive']['recall']:.1%} "
              f"< {args.target_recall:.0%}（短通知/标注不一致所致）；"
              f"丢弃区已按上表独立验证，中间区仍送 LLM。", file=sys.stderr)

    out_path = Path(args.out) if args.out else (ROOT / "models" / "notice_classifier.joblib")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    import joblib
    joblib.dump(model, out_path)
    meta = {
        "trained_at": datetime.now().isoformat(timespec="seconds"),
        "sklearn_version": __import__("sklearn").__version__,
        "n_samples": len(texts),
        "n_positive": sum(labels),
        "n_negative": len(labels) - sum(labels),
        "n_train": len(y_tr),
        "n_calibration": len(y_cal),
        "n_test": len(y_te),
        "sources": list(REAL_SOURCES),
        "features": {"analyzer": "char", "ngram_range": [1, 3],
                     "min_df": 2, "max_features": 60000},
        "c": 8.0, "class_weight": "balanced",
        "metrics": report,
        "thresholds": {"drop_below": drop_below, "direct_above": None},
        "drop_zone_verification": {
            **drop_verify,
            "target_recall": args.target_recall,
            "passed": bool(zone_ok),
            "split": "阈值由校准集选定，在独立验证集上核实（两集不重叠）",
        },
        "note": "direct_above 默认关闭；直通只能用规则兜底抽取，会牺牲结构化质量",
    }
    meta_path = out_path.with_name("notice_classifier.meta.json")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"权重已保存：{out_path}")
    print(f"元信息已保存：{meta_path}")
    print("提示：分类器默认随权重自动启用；设置 ml.classifier.enabled=false 可强制全量 LLM。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
