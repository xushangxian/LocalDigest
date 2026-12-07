"""P3 历史消息样本回填：读本地明文库 → 规则/LLM 判定 → 只落脱敏样本。

与线上采集链**共用同一套**数据源、规则层、判定后端与脱敏落库函数，保证样本
标签与线上判定一致；但只写 ``ml_training_data``，不建待办、不推送、不进审批、
不动台账（processed_messages）——只是"旁听"历史消息来攒训练数据。

口径：
- 规则层命中（收到/URL/表情/过短...）→ 确定负样本，source=rule，零 LLM 成本。
- 其余 → 走 LLM 判定，正样本/负样本按判定结果，source=llm。
- 已落过样本的消息（按 message_key）跳过，可重复运行不叠加。
- synthetic 不参与；这些都是真实聊天记录判定，计入 P3 门禁。

用法（项目根目录执行）：
    # 先 dry-run 估算能攒多少，不落库、不调 LLM
    .venv/Scripts/python.exe tools/backfill_samples.py --days 30 --dry-run

    # 小批实跑：最多判定 100 条（其中最多 60 条走 LLM）
    .venv/Scripts/python.exe tools/backfill_samples.py --days 30 --limit 100 --max-llm 60

    # 全量近 30 天
    .venv/Scripts/python.exe tools/backfill_samples.py --days 30

    # 只看某几个会话（peer key，含 wx:/dt: 前缀）
    .venv/Scripts/python.exe tools/backfill_samples.py --days 30 --peers 707330728 wx:xxx@chatroom

    # 找通知多的会话：按通知候选密度排行，定向攒正样本用
    .venv/Scripts/python.exe tools/backfill_samples.py --days 30 --list-peers --top 30

口径修正：规则层批量负例（_rule_）与合成样本都不计入分类器上线门禁；
门禁只认真实判定样本（llm/backfill/feedback）≥500 且正样本≥50，见 tools/training_data.py gate。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

from localdigest import account_context, shadow, settings  # noqa: E402
from localdigest.config import config  # noqa: E402
from localdigest.core.parsers.messages import Message  # noqa: E402
from localdigest.llm import rules as _rules  # noqa: E402
from localdigest.llm.rules import evaluate as rule_evaluate  # noqa: E402
from localdigest.llm import prompts  # noqa: E402
from localdigest.llm.pipeline import analyze_message  # noqa: E402
from localdigest.processing.store import message_key  # noqa: E402
from localdigest.runtime.collector_loop import (  # noqa: E402
    build_pipeline_ports, make_backend,
)


def _group_name(msg: Message, names: dict) -> str:
    """按 peer 前缀取会话名，取不到退回 peer（与线上 NamesAdapter 一致）。"""
    return str(names.get(msg.peer) or msg.peer)


def _names_for(names_adapter, msg: Message) -> dict:
    peer = str(msg.peer or "")
    if peer.startswith("wx:"):
        return names_adapter.wechat_names()
    if peer.startswith("dt:"):
        return names_adapter.dingtalk_names()
    return names_adapter.qq_names()


def _iter_all_messages(source, min_time: int):
    """跨平台迭代消息（时间段下推到仓储层）；单平台失败不影响其它平台。"""
    for label, gen in (
        ("qq", lambda: source.peers(min_time=min_time)),
        ("wechat", lambda: source.wechat_messages(min_time=min_time)),
        ("dingtalk", lambda: source.dingtalk_messages()),
    ):
        try:
            items = gen()
        except Exception:  # noqa: BLE001
            items = None
        if not items:
            continue
        try:
            for msg in items:
                yield label, msg
        except Exception as e:  # noqa: BLE001 —— 迭代中途失败只告警
            print(f"[warn] {label} 消息迭代中断：{type(e).__name__}: {e}", file=sys.stderr)


def run(*, days: int, limit: int, max_llm: int, dry_run: bool,
        peers: set[str] | None, db_path: str, rule_only: bool = False,
        retries: int = 2) -> dict:
    conn = _connect(db_path)
    shadow.ensure_schema(conn)
    ports = build_pipeline_ports()  # 数据源/名称/账号/身份；不取 todo_repo
    source = ports["source"]
    names_adapter = ports["group_names"]
    identities = ports.get("identities") or {}
    rules_cfg = settings.get_rules_config()

    backend = None
    prompt_tpl = None
    if not dry_run and not rule_only:
        backend = make_backend()
        prompt_tpl = prompts.effective_prompt()

    min_time = int(time.time()) - max(0, int(days)) * 86400
    already = {r[0] for r in conn.execute(
        "SELECT DISTINCT message_key FROM ml_training_data")}

    stats = {
        "scanned": 0, "in_range": 0, "rule_negative": 0,
        "llm_calls": 0, "llm_positive": 0, "llm_negative": 0,
        "skipped_duplicate": 0, "skipped_out_of_range": 0,
        "skipped_over_limit": 0, "errors": 0,
    }
    rule_target = 500  # 仅用于显示；实际落库量取决于历史消息内容

    for platform, msg in _iter_all_messages(source, min_time):
        stats["scanned"] += 1
        ts = int(getattr(msg, "time", 0) or 0)
        if ts < min_time:
            stats["skipped_out_of_range"] += 1
            continue
        peer = str(getattr(msg, "peer", "") or "")
        if peers is not None and peer not in peers:
            continue
        stats["in_range"] += 1

        account = {"qq": ports.get("qq_account", ""),
                   "wechat": ports.get("wechat_account", ""),
                   "dingtalk": ports.get("dingtalk_account", "")}.get(platform, "")
        account_context.set_account(account)
        key = message_key(msg)
        if key in already:
            stats["skipped_duplicate"] += 1
            continue

        if limit and (stats["rule_negative"] + stats["llm_calls"]) >= limit:
            stats["skipped_over_limit"] += 1
            continue

        text = str(getattr(msg, "text", "") or "")
        gname = _group_name(msg, _names_for(names_adapter, msg))
        ident = identities.get(peer)

        decision = rule_evaluate(text, rules_cfg)
        if decision.drop:
            if not dry_run:
                shadow.record_training(conn, key, msg, gname, [], None, ident,
                                       source="rule")
                already.add(key)
            stats["rule_negative"] += 1
            continue

        if rule_only:
            stats["skipped_over_limit"] += 1  # 非规则命中的消息本轮不处理
            continue
        if max_llm and stats["llm_calls"] >= max_llm:
            stats["skipped_over_limit"] += 1
            continue
        if dry_run:
            stats["llm_calls"] += 1
            continue

        notices = None
        last_err: Exception | None = None
        for attempt in range(retries + 1):
            try:
                notices = analyze_message(backend, msg, gname, prompt_tpl,
                                          my_identity=ident)
                break
            except Exception as e:  # noqa: BLE001 —— 超时/限流重试，其它也重试
                last_err = e
                if attempt < retries:
                    time.sleep(1 + attempt)  # 1s/2s 退避，避免打爆 API
        if notices is None:
            stats["errors"] += 1
            print(f"[warn] 判定失败（重试 {retries} 次）msg#{getattr(msg, 'msg_id', '?')}："
                  f"{type(last_err).__name__}: {last_err}", file=sys.stderr)
            continue
        stats["llm_calls"] += 1
        shadow.record_training(conn, key, msg, gname, notices, None, ident,
                               source="llm")
        already.add(key)
        if any(isinstance(n, dict) and n.get("is_notice") for n in notices):
            stats["llm_positive"] += 1
        else:
            stats["llm_negative"] += 1

    # 不显式 close：脚本进程结束自动释放；测试注入的连接也需保持可用。
    return stats


def _connect(path: str):
    import sqlite3
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def list_peers(*, days: int, db_path: str, top: int = 30) -> dict:
    """按会话统计近 N 天消息，找通知候选密度高的会话（用于定向攒正样本）。"""
    ports = build_pipeline_ports()
    source = ports["source"]
    names_adapter = ports["group_names"]
    rules_cfg = settings.get_rules_config()
    min_time = int(time.time()) - max(0, int(days)) * 86400

    # peer → {label,name,total,rule_drop,candidate}
    agg: dict[str, dict] = {}
    for platform, msg in _iter_all_messages(source, min_time):
        ts = int(getattr(msg, "time", 0) or 0)
        if ts < min_time:
            continue
        peer = str(getattr(msg, "peer", "") or "")
        rec = agg.setdefault(peer, {
            "label": platform,
            "name": _group_name(msg, _names_for(names_adapter, msg)),
            "total": 0, "rule_drop": 0, "candidate": 0,
        })
        rec["total"] += 1
        text = str(getattr(msg, "text", "") or "")
        if rule_evaluate(text, rules_cfg).drop:
            rec["rule_drop"] += 1
            continue
        has_event = any(w in text for w in _rules.EVENT_WORDS)
        has_announce = any(w in text for w in _rules.ANNOUNCE_WORDS)
        has_time = bool(_rules.DATE_RE.search(text) or _rules.REL_RE.search(text)
                        or _rules.TIME_RE.search(text))
        # 通知候选：有事项词 + (通知词或时间词)，且未被规则丢弃
        if has_event and (has_announce or has_time):
            rec["candidate"] += 1

    ranked = sorted(agg.values(), key=lambda r: (-r["candidate"], -r["total"]))
    shown = ranked[:top]
    print(f"近 {days} 天会话通知候选排行（共 {len(agg)} 个会话）")
    print(f"{'候选':>5} {'规则丢':>7} {'总数':>7}  会话名 / peer")
    for r in shown:
        name = r["name"] if r["name"] != r.get("peer", "") else ""
        print(f"{r['candidate']:>5} {r['rule_drop']:>7} {r['total']:>7}  "
              f"{r['name']}  [{r['label']}]")
    return {"total_peers": len(agg), "ranked": ranked}


def main() -> int:
    ap = argparse.ArgumentParser(description="本地聊天记录 → 脱敏训练样本回填")
    ap.add_argument("--days", type=int, default=30, help="回填最近 N 天（默认 30）")
    ap.add_argument("--limit", type=int, default=0, help="最多处理消息数（0=不限）")
    ap.add_argument("--max-llm", type=int, default=0, help="最多 LLM 判定条数（0=不限）")
    ap.add_argument("--dry-run", action="store_true", help="只估算，不落库不调 LLM")
    ap.add_argument("--rule-only", action="store_true",
                    help="只落规则负样本（零 LLM 成本），跳过所有需判定的消息")
    ap.add_argument("--list-peers", action="store_true",
                    help="只按会话统计通知候选密度，不落库不调 LLM")
    ap.add_argument("--top", type=int, default=30, help="--list-peers 显示前 N 个会话")
    ap.add_argument("--retries", type=int, default=2, help="单条判定失败重试次数（默认 2）")
    ap.add_argument("--peers", nargs="*", help="只处理这些会话（peer key）")
    ap.add_argument("--db", default=str(Path(config.data_dir) / "digest.sqlite3"),
                    help="SQLite 库路径")
    args = ap.parse_args()

    if args.list_peers:
        list_peers(days=args.days, db_path=args.db, top=args.top)
        return 0

    stats = run(days=args.days, limit=args.limit, max_llm=args.max_llm,
                dry_run=args.dry_run, rule_only=args.rule_only,
                retries=args.retries,
                peers=set(args.peers) if args.peers else None,
                db_path=args.db)

    verb = "预估" if args.dry_run else "完成"
    print(f"回填{verb}（近 {args.days} 天）")
    print(f"  扫描消息        {stats['scanned']}")
    print(f"  时间范围内      {stats['in_range']}"
          f"（范围外跳过 {stats['skipped_out_of_range']}）")
    print(f"  规则负样本      {stats['rule_negative']}")
    print(f"  LLM 判定        {stats['llm_calls']}"
          f"（正 {stats['llm_positive']} / 负 {stats['llm_negative']}）")
    print(f"  重复跳过        {stats['skipped_duplicate']}")
    print(f"  超限额跳过      {stats['skipped_over_limit']}")
    print(f"  判定失败        {stats['errors']}")
    if args.dry_run:
        print("  （dry-run：未落库、未调用 LLM）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
