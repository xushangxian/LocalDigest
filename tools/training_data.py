"""P3 训练样本命令行工具。

用法（项目根目录执行）：
    .venv/Scripts/python.exe tools/training_data.py stats
    .venv/Scripts/python.exe tools/training_data.py gate [--target 500]
    .venv/Scripts/python.exe tools/training_data.py backfill
    .venv/Scripts/python.exe tools/training_data.py synthetic --count 500
    .venv/Scripts/python.exe tools/training_data.py clear-synthetic

口径：synthetic 只用于跑通训练管线，不计入 P3 上线门禁；门禁只算真实样本。
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from localdigest import shadow, training_data  # noqa: E402


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def main() -> int:
    parser = argparse.ArgumentParser(description="LocalDigest P3 训练样本管理")
    parser.add_argument("--db", default=str(ROOT / "data" / "digest.sqlite3"),
                        help="SQLite 库路径（默认 data/digest.sqlite3）")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("stats", help="查看样本数量与 P3 门禁进度")
    gate = sub.add_parser("gate", help="检查分类器上线门禁是否通过")
    gate.add_argument("--target", type=int, default=500, help="真实样本门槛（默认 500）")
    gate.add_argument("--min-class-ratio", type=float, default=0.10,
                      help="少数类占比下限（默认 0.10）")
    sub.add_parser("backfill", help="从 analysis_log 历史判定脱敏回填")
    gen = sub.add_parser("synthetic", help="生成合成样本（仅验证管线，不计门禁）")
    gen.add_argument("--count", type=int, default=500, help="生成条数（默认 500）")
    gen.add_argument("--seed", type=int, default=42, help="随机种子（默认 42）")
    sub.add_parser("clear-synthetic", help="删除全部合成样本")

    args = parser.parse_args()
    conn = _connect(args.db)
    try:
        if args.command == "stats":
            s = shadow.training_stats(conn)
            print("训练样本统计")
            print(f"  总计     {s['total']}")
            print(f"  真实     {s['real']}（其中正样本 {s['real_positive']}）")
            print(f"  合成     {s['synthetic']}（不计入门禁）")
            print(f"  正/负    {s['positive']} / {s['negative']}")
            print(f"  来源分布 {s['by_source']}")
            print(f"  P3 门禁  {s['gate_count']} / {s['gate_target']}，"
                  f"还差 {s['remaining']} 条真实样本")
        elif args.command == "gate":
            g = training_data.check_gate(
                conn, target=args.target, min_class_ratio=args.min_class_ratio)
            print("分类器上线门禁")
            print(f"  真实样本    {g['stats']['real']} / {g['target']}"
                  f"（合成 {g['stats']['synthetic']} 条不计入）")
            print(f"  正 / 负     {g['real_positive']} / {g['real_negative']}，"
                  f"少数类占比 {g['class_ratio']:.1%}")
            verdict = "通过" if g["passed"] else "未通过"
            print(f"  判定        {verdict}")
            for reason in g["reasons"]:
                print(f"    - {reason}")
        elif args.command == "backfill":
            n = training_data.backfill_from_analysis_log(conn)
            s = shadow.training_stats(conn)
            print(f"历史回填完成：处理 {n} 条判定记录；真实样本现有 {s['real']} 条")
        elif args.command == "synthetic":
            n = training_data.generate_synthetic(conn, args.count, seed=args.seed)
            s = shadow.training_stats(conn)
            print(f"合成样本生成：{n} 条（source=synthetic，可一键清除）")
            print(f"  总计 {s['total']}，真实 {s['real']}，合成 {s['synthetic']}")
            print("  注意：合成样本仅用于验证训练管线，不计入 P3 上线门禁")
        elif args.command == "clear-synthetic":
            n = training_data.clear_synthetic(conn)
            print(f"已清除合成样本 {n} 条")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
