"""报名两阶段：识别报名类通知 + 计算「今天去报名」的 due_at。

设计（用户 2026-11-24 决策）：
  - 报名类消息（招募/报名/填写问卷等）的待办 due_at = 消息发布日，让它在
    「今日日程 / 到期提醒窗口」出现，提醒用户今天就去报名；
  - 活动真正举办日存到 event_day，等名单 OCR 命中我时，再派生一条
    due_at = event_day 的活动待办进审批；
  - 上述字段均不进入 request_hash / _sub_hash，不改变既有去重语义。

本模块是纯函数，无 IO、无数据库依赖，便于单测与在 pipeline 各层复用。
"""

from __future__ import annotations

import datetime
import hashlib
import re
from typing import Any

# 名单截图里常见「周六 / 周日 / 下周六」，按发布日所在周定位活动日。
_WEEKDAY_CN = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
_WEEKDAY_RE = re.compile(
    r"(本|这|下)?\s*(?:星期|周|礼拜)\s*([一二三四五六日天1-7])")


def _published_date(published: str | None) -> datetime.date | None:
    s = str(published or "").strip()[:10]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        try:
            return datetime.date.fromisoformat(s)
        except ValueError:
            return None
    return None


def guess_weekday_day(text: str, published: str | None = None) -> str:
    """从「周六 / 下周日 / 本周六」定位活动日 YYYY-MM-DD。

    口径（用户 2026-11-29 确认）：
    - 以消息发布日所在周为基准（周一为首），算出该周周几；
    - 算出的日期**早于发布日**（如周日发图写周六）→ 顺延到下一周；
    - 显式「下 X」固定顺延一周；结果标「需核对」由上层 note 承担。

    无匹配 / 发布日无效返回空串。绝对日期优先于周几（见 guess_event_day）。
    """
    m = _WEEKDAY_RE.search(text or "")
    pub = _published_date(published) or datetime.date.today()
    if not m:
        return ""
    raw = m.group(2)
    target = (_WEEKDAY_CN.get(raw) if not raw.isdigit()
              else (int(raw) - 1) % 7)
    if target is None:
        return ""
    monday = pub - datetime.timedelta(days=pub.weekday())
    cand = monday + datetime.timedelta(days=target)
    if m.group(1) == "下" or cand < pub:
        cand += datetime.timedelta(days=7)
    return cand.isoformat()


# 报名/招募语义关键词（命中任一即视为报名类）。刻意宽一些，宁可多提醒。
_SIGNUP_WORDS = (
    "报名", "招募", "招收", "招新", "招志愿者", "征集", "填写问卷", "问卷星",
    "扫码报名", "名额", "申请加入", "填报", "报名参加", "欲报从速", "招人",
)

# 活动举办日兜底正则：11月26日 / 11-26 / 11.26（当 LLM 没给 due_at 时用）
_DATE_PATTERNS = (
    re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日"),
    re.compile(r"(\d{1,2})[-./](\d{1,2})"),
)


def is_signup_notice(text: str, category: str = "") -> bool:
    """判断一条通知是否「报名/招募」类。"""
    blob = (text or "") + " " + (category or "")
    return any(w in blob for w in _SIGNUP_WORDS)


# 活动开始时刻：优先「开始/举行/召开」前最近的时刻，跳过「截止/截至」后的时刻。
_START_TOKEN = re.compile(
    r"(上午|下午|晚上|中午|早上|傍晚)?\s*"
    r"(\d{1,2})\s*[:：点时]\s*(\d{1,2})?\s*分?")
_START_KEYWORDS = ("开始", "举行", "召开", "开幕", "开场")


def _token_to_clock(m: re.Match) -> str:
    period, hh, mm = m.group(1) or "", int(m.group(2)), m.group(3)
    minute = int(mm) if mm else 0
    if period in ("下午", "晚上", "傍晚") and hh < 12:
        hh += 12
    if period == "中午" and hh < 11:
        hh += 12
    if period in ("上午", "早上") and hh == 12:
        hh = 0
    if 0 <= hh <= 23 and 0 <= minute <= 59:
        return f"{hh:02d}:{minute:02d}"
    return ""


def extract_start_clock(text: str) -> str:
    """从通知原文/note 中提取活动**开始时刻** HH:MM（24 小时制），取不到返回空串。

    - 优先取「开始/举行/召开/开幕」等词前面最近的时刻（如「15:30开始」）；
    - 没有这些词时取第一个明确时刻，但跳过紧跟「截止/截至」的报名截止时间；
    - 处理上午/下午/晚上换算与「X点半」写法。
    """
    s = str(text or "")
    if not s:
        return ""
    for kw in _START_KEYWORDS:
        kp = s.find(kw)
        if kp < 0:
            continue
        matches = list(_START_TOKEN.finditer(s[:kp]))
        if matches:
            clock = _token_to_clock(matches[-1])
            if clock:
                return clock
    # 没有任何「开始」语义词时：只在文本整体不含截止语义的情况下兜底取第一个时刻，
    # 避免把「报名截止 9:30」「提交截止 17:00」误当成活动开始时刻。
    if any(w in s for w in ("截止", "截至", "报名结束", "前三")):
        return ""
    for m in _START_TOKEN.finditer(s):
        clock = _token_to_clock(m)
        if clock:
            return clock
    return ""


def publish_day(msg_time: int | float | None) -> str:
    """消息发布日 YYYY-MM-DD（本地时区），作为报名待办的 due_at。"""
    try:
        if msg_time:
            return datetime.datetime.fromtimestamp(float(msg_time)).strftime("%Y-%m-%d")
    except (ValueError, TypeError, OSError):
        pass
    return datetime.datetime.now().strftime("%Y-%m-%d")


def guess_event_day(text: str, published: str | None = None,
                    llm_due_at: str | None = None) -> str:
    """推断活动举办日 YYYY-MM-DD。

    优先级：LLM 给的 due_at > 正文日期（取 >= 发布日的最近一个）> 空。
    报名消息里 LLM 通常已把「活动时间」抽成 due_at，这里直接复用。
    """
    if llm_due_at:
        s = str(llm_due_at)[:10]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            return s
    pub = published or ""
    best: str | None = None
    for pat in _DATE_PATTERNS:
        for m in pat.finditer(text or ""):
            try:
                month, day = int(m.group(1)), int(m.group(2))
            except (ValueError, TypeError):
                continue
            if not (1 <= month <= 12 and 1 <= day <= 31):
                continue
            year = datetime.datetime.now().year
            if pub:
                try:
                    py, pm, pd = (int(x) for x in pub.split("-"))
                    # 活动月小于发布月视为跨年（如 12 月发 1 月活动）
                    if month < pm:
                        year = py + 1
                    else:
                        year = py
                except (ValueError, TypeError):
                    pass
            try:
                iso = datetime.date(year, month, day).isoformat()
            except ValueError:
                continue
            if pub and iso < pub:
                continue
            if best is None or iso < best:
                best = iso
    if best:
        return best
    # 没有绝对日期时，用「周六 / 周日」按发布当周定位（名单图常见）。
    return guess_weekday_day(text, pub)


def apply_signup_timing(msg: Any, analysis: dict) -> dict:
    """给单条判定结果附加报名两阶段字段，返回新 dict（不改入参）。

    报名类：due_at 改为发布日（今天去报名），event_day 记活动举办日，
    is_signup=1；非报名类保持原 due_at，is_signup=0，event_day 留空。
    """
    out = dict(analysis)
    text = getattr(msg, "text", "") or ""
    category = str(analysis.get("category") or "")
    msg_time = getattr(msg, "time", None)
    if not is_signup_notice(text, category):
        out["is_signup"] = 0
        out.setdefault("event_day", "")
        return out

    pub = publish_day(msg_time)
    llm_due = out.get("due_at")
    event_day = guess_event_day(text, published=pub, llm_due_at=llm_due)
    out["is_signup"] = 1
    out["event_day"] = event_day
    # 报名待办「今天到期」：用当天 23:59:59，落在到期提醒窗口内又不突兀。
    out["due_at"] = pub + "T23:59:59"
    # 标题统一标注「报名：」，让审批/待办页一眼区分「报名阶段」与
    # 名单命中后派生的「参加：」活动待办。幂等：模型/原标题已带前缀则不重复。
    title = str(out.get("title") or "").strip()
    if title and not re.match(r"^报名\s*[:：]", title):
        out["title"] = f"报名：{title}"[:40]
    return out


def _event_approval_key(base_key: str) -> str:
    """名单命中派生的活动待办审批 key（与名单图本身 ignored key 区分）。"""
    return "evt:" + hashlib.sha256(("event|" + base_key).encode("utf-8")).hexdigest()


def has_selected_event(conn, peer: str) -> bool:
    """同会话是否已有「名单命中派生的活动待办」（审批中或已批准）。

    用于在报名提醒待办写库时判断：名单已命中 → 报名阶段结束，
    不该再留一条「今天去报名」提醒，避免与「参加：活动」重复。
    """
    try:
        return bool(conn.execute(
            "SELECT 1 FROM analysis_log WHERE peer=? "
            "AND name_list_result='selected' AND message_key LIKE 'evt:%' "
            "AND result IN ('pending_approval','approved') LIMIT 1", (peer,)).fetchone())
    except Exception:  # noqa: BLE001 —— 旁路诊断，绝不阻断主链
        return False


def archive_superseded_signup(conn, *, peer: str, group_name: str,
                              account: str, event_day: str,
                              source_title: str) -> int:
    """名单命中后，归档同活动的「报名提醒」待办/审批，避免两条重复。

    名单已命中说明报名阶段结束，报名提醒（due=发布日 23:59:59、event_day=活动日）
    已完成使命。只归档 **同会话 + 同活动日 + 标题互相包含** 的记录，
    绝不误伤同群其他活动的待办，也不碰「参加：」派生记录本身。

    幂等：重复调用只会更新一次（removed/done 已置位则跳过）。返回本次归档条数。
    """
    if not event_day:
        return 0
    n = 0
    try:
        def _same_activity(title: str) -> bool:
            t = (title or "").strip()
            s = (source_title or "").strip()
            return bool(t and s and not t.startswith("参加：") and (t in s or s in t))

        # 正式待办：隐藏（removed），UI 列表不再显示
        rows = conn.execute(
            "SELECT id, title FROM todos WHERE removed=0 AND event_day=?",
            (event_day,)).fetchall()
        for r in rows:
            if not _same_activity(r["title"]):
                continue
            # 必须同会话（群名）才动手，避免跨群误伤——同账号下多个群
            # 常有同名活动，仅靠 account 匹配会误删别的群的真实待办。
            extra = conn.execute(
                "SELECT 1 FROM todos WHERE id=? AND source_group=?",
                (r["id"], group_name or "\0")).fetchone()
            if not extra:
                continue
            conn.execute(
                "UPDATE todos SET removed=1, removed_at=datetime('now') WHERE id=?",
                (r["id"],))
            n += 1
        # 审批队列：同活动报名项标记 rejected（派生项 evt: 保留）
        pend = conn.execute(
            "SELECT message_key, title FROM analysis_log "
            "WHERE result='pending_approval' AND event_day=? "
            "AND message_key NOT LIKE 'evt:%'", (event_day,)).fetchall()
        for r in pend:
            if not _same_activity(r["title"]):
                continue
            match = conn.execute(
                "SELECT 1 FROM analysis_log WHERE message_key=? AND group_name=?",
                (r["message_key"], group_name or "\0")).fetchone()
            if not match:
                continue
            conn.execute(
                "UPDATE analysis_log SET result='rejected' WHERE message_key=?",
                (r["message_key"],))
            n += 1
        if n:
            conn.commit()
    except Exception:  # noqa: BLE001 —— 旁路归档失败不影响主判定
        pass
    return n


def derive_event_todo(conn, msg, name_result: dict, account: str = "") -> str:
    """名单命中我（selected）时，派生一条「活动日待办」审批记录。

    数据源：同群最近一条报名类判定（is_signup=1 且 event_day 非空）的
    event_day 与标题。派生记录的 due_at=活动举办日，result=pending_approval，
    用户批准后才建成正式待办。名单未命中 / 找不到报名活动日时返回空串。

    幂等：派生 key 由消息身份确定，重复调用不会重复生成；若名单结果变化
    （如未命中），不会删除已派生的审批项——避免反复横跳。
    """
    if (name_result or {}).get("name_list_result") != "selected":
        return ""
    peer = getattr(msg, "peer", "") or ""
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(analysis_log)")}
    except Exception:  # noqa: BLE001
        cols = set()
    if "event_day" not in cols or "is_signup" not in cols:
        return ""
    # 时间来源优先级：同群最近一条报名通知的 event_day（有引用）
    #   > 名单图自身 OCR 里的「周六/周日」按发布当周定位（无引用）。
    # 两条路径都要求 name_list_result=selected，名单没命中绝不派生活动待办。
    row = conn.execute(
        "SELECT message_key, event_day, title, group_name, account, note, content FROM analysis_log "
        "WHERE peer=? AND is_signup=1 AND event_day!='' "
        "ORDER BY analyzed_at DESC LIMIT 1", (peer,)).fetchone()
    src_key = ""
    weekday_fallback = False
    if row and row[1]:
        src_key = str(row[0] or "")
        event_day = str(row[1])[:10]
        src_title = (row[2] or "报名活动").strip()
        group_name = row[3] or (getattr(msg, "peer", "") or "")
        acct = account or (row[4] or "")
        src_note = row[5] or ""
        content_text = row[6] or ""
    else:
        # 名单图没有引用之前的通知：用图里的周几 + 发送当周算活动日。
        pub = publish_day(getattr(msg, "time", None))
        event_day = guess_weekday_day(getattr(msg, "text", "") or "", pub)
        if not event_day:
            return ""  # 既无关联活动日、图里也无周几 → 不猜日期
        weekday_fallback = True
        src_title = ""
        group_name = getattr(msg, "peer", "") or ""
        acct = account
        src_note = ""
        content_text = getattr(msg, "text", "") or ""
    # 真实开始时刻：优先 note（LLM 已抽成「15:30开始」），再退原文 content。
    clock = extract_start_clock(src_note) or extract_start_clock(content_text)

    base = getattr(msg, "msg_id", "")
    from localdigest.processing.store import message_key
    try:
        bkey = message_key(msg)
    except Exception:  # noqa: BLE001
        bkey = f"dt:{peer}:{base}"
    key = _event_approval_key(bkey)

    if conn.execute(
            "SELECT 1 FROM analysis_log WHERE message_key=?", (key,)).fetchone():
        return ""  # 已派生过

    if src_title:
        # 报名通知标题已统一带「报名：」前缀，派生「参加：」活动待办时去掉，
        # 避免出现「参加：报名：活动名」双层前缀。
        clean_title = re.sub(r"^报名\s*[:：]", "", str(src_title).strip())
        title = f"参加：{clean_title or src_title}"[:40]
    else:
        # 无引用：从名单 OCR 首行取事项名，取不到就用群名，绝不空标题。
        ocr = str(getattr(msg, "text", "") or "")
        if "[名单/图片文字识别]" in ocr:
            ocr = ocr.split("[名单/图片文字识别]", 1)[1]
        lines = [ln.strip() for ln in ocr.split("\n") if ln.strip()]
        head = next((ln for ln in lines
                     if 2 <= len(ln) <= 20 and not re.fullmatch(r"[\d\s、.：:]+", ln)), "")
        title = (f"名单入选：{head}" if head else f"名单入选：{group_name}")[:40]
    note = (name_result.get("name_list_summary") or "名单 OCR 命中，已入选")
    if weekday_fallback:
        note += "；时间据名单图周几推定，需核对"
    summary = name_result.get("name_list_summary") or ""
    matches = name_result.get("name_list_matches") or []
    import json
    matches_json = json.dumps(matches, ensure_ascii=False) if isinstance(matches, list) else "[]"
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    # 有明确开始时刻用真实时刻（15:30），否则退到日终；便于日历按 24h 排序+时间分割线。
    due_at = event_day + ("T" + clock + ":00" if clock else "T23:59:59")
    # P0-19：派生审批的 request_hash 改用与主链同一生成函数（_sub_hash），
    # 否则用户批准→删除派生待办时 blocked_hashes 记的是 evt|bkey 哈希，
    # 而主链重新判定同一活动算出的是 _sub_hash 值，两者对不上 → 待办重生。
    # 函数内 import 规避 pipeline → signup → pipeline 的循环依赖。
    try:
        from localdigest.llm.pipeline import _sub_hash
        rh = _sub_hash(title, due_at, note, "activity", "mid")
    except Exception:  # noqa: BLE001 —— 极端情况退回旧算法，不影响派生落库
        rh = hashlib.sha256(("evt|" + bkey).encode("utf-8")).hexdigest()

    try:
        conn.execute(
            "INSERT INTO analysis_log"
            "(message_key, account, table_name, peer, group_name, sender, content, "
            "request_hash, is_notice, title, note, category, importance, due_at, "
            "result, todo_id, analyzed_at, name_list_result, name_list_matches, "
            "name_list_summary, is_signup, event_day) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (key, acct, "dingtalk", peer, group_name, getattr(msg, "sender_nick", "") or "",
             getattr(msg, "text", "") or "", rh, 1, title, note, "activity", "mid", due_at,
             "pending_approval", None, now, "selected", matches_json, summary, 0, event_day))
        conn.commit()
        if src_title:
            # 名单命中=报名阶段结束：归档同活动的报名提醒，避免「招募」与
            # 「参加：招募」两条重复待办并存（派生已幂等，归档同样幂等）。
            archive_superseded_signup(
                conn, peer=peer, group_name=group_name, account=acct,
                event_day=event_day, source_title=src_title)
        # 有引用时留关联证据：先挂在审批 key 上，批准时由 approval 统一
        # 迁到真实 todo_id。无引用名单图没有原通知，自然不写证据。
        if src_key:
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO todo_message_links"
                    "(todo_id, message_key, account, role) VALUES (?,?,?,?)",
                    (key, src_key, acct, "evidence"))
                conn.commit()
            except Exception:  # noqa: BLE001 —— 老库无表时跳过，不影响主链
                pass
        return key
    except Exception:  # noqa: BLE001 —— 派生失败不影响主判定
        return ""
