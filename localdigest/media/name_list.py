"""名单匹配（程序化姓名比对，不依赖 LLM）。

名单类消息（OCR 出的"姓名+班级"清单）进入待办时，用当前会话配置的
「我的身份」(display / aliases) 与 OCR 文本比对，判断我是否出现在名单里：
- ``selected``  命中我的名字 → 已选中；
- ``not_found`` OCR 文本像名单但没找到我 → 未选中；
- ``unavailable`` 没有 OCR 文本 / 没配身份 → 无法判断。

结果写进 analysis_log 的 name_list_* 列（不进 request_hash / 去重键），
供审批详情与待办备注展示。纯函数，无 IO。
"""
from __future__ import annotations

import json
import re
from pathlib import Path


def _names(identity: dict | None) -> list[str]:
    """从身份配置取所有可用于比对的称呼（display + aliases，2 字以上）。"""
    if not isinstance(identity, dict):
        return []
    out: list[str] = []
    display = str(identity.get("display") or "").strip()
    if len(display) >= 2:
        out.append(display)
    aliases = str(identity.get("aliases") or "").replace("，", ",").split(",")
    for a in aliases:
        a = a.strip()
        if len(a) >= 2 and a not in out:
            out.append(a)
    return out


def _ocr_text(msg_text: str, snapshot_path: str = "") -> str:
    """优先从 snap 快照文件读 OCR 全文，其次从富化后的 msg.text 里取名单段。"""
    if snapshot_path:
        try:
            p = Path(snapshot_path)
            if p.is_file():
                # 快照表已有识别文本；这里只兜底，避免重复 OCR。
                import sqlite3
                from localdigest.config import config
                conn = sqlite3.connect(Path(config.data_dir) / "digest.sqlite3")
                try:
                    row = conn.execute(
                        "SELECT ocr_text FROM dt_media_ocr WHERE snapshot_path=?",
                        (snapshot_path,)).fetchone()
                    if row and row[0]:
                        return str(row[0])
                finally:
                    conn.close()
        except Exception:  # noqa: BLE001
            pass
    text = str(msg_text or "")
    marker = "[名单/图片文字识别]"
    if marker in text:
        return text.split(marker, 1)[1].strip()
    return ""


def looks_like_name_list(text: str) -> bool:
    """判断一段 OCR 文本是否像名单（有表头 + 若干姓名/班级条目）。"""
    if not text:
        return False
    # OCR 常把表头「姓名」拆成「1、姓\n2、班级」，故班级表头也算信号
    head = ("姓名" in text or "名字" in text or "名单" in text
            or "班级" in text or "姓\n" in text)
    multi_line = text.count("\n") >= 5
    class_hint = bool(re.search(r"[A-Za-z]?\d{2,3}[计算机数电数学物理信工电信]|班", text))
    return bool(head) and (multi_line or class_hint)


def match_name_list(msg_text: str, identity: dict | None, *,
                    snapshot_path: str = "", ocr_text: str = "") -> dict:
    """比对名单与我的身份，返回可入库的 name_list_* 结果 dict。

    返回字段：
    - name_list_result: selected / not_found / unavailable
    - name_list_matches: JSON 数组，命中的原文行（证据）
    - name_list_summary: 一句话结论（供 UI / 备注）
    """
    names = _names(identity)
    text = (ocr_text or "").strip() or _ocr_text(msg_text, snapshot_path)
    base = {"name_list_result": "", "name_list_matches": "[]",
            "name_list_summary": ""}

    if not text or not looks_like_name_list(text):
        base["name_list_result"] = "unavailable"
        base["name_list_summary"] = "名单图未能识别出文字，无法判断"
        return base
    if not names:
        base["name_list_result"] = "unavailable"
        base["name_list_summary"] = "未设置本群身份，无法判断是否在名单中"
        return base

    # 按行扫，命中任一称呼就记为证据（保留整行原文）
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    matched: list[str] = []
    for ln in lines:
        if any(nm in ln for nm in names):
            if ln not in matched:
                matched.append(ln)
    if matched:
        base["name_list_result"] = "selected"
        base["name_list_matches"] = json.dumps(matched[:8], ensure_ascii=False)
        base["name_list_summary"] = (
            f"名单中出现了你的名字（{'、'.join(names[:2])}）："
            + "；".join(matched[:3]))
    else:
        base["name_list_result"] = "not_found"
        base["name_list_matches"] = json.dumps(
            [ln for ln in lines[:5] if re.search(r"[\u4e00-\u9fff]{2,4}", ln)][:5],
            ensure_ascii=False)
        base["name_list_summary"] = (
            f"名单共 {len(lines)} 行文字，未找到你的名字（{'、'.join(names[:2])}）")
    return base


def append_to_note(note: str, name_list: dict) -> str:
    """把名单结论追加到待办备注（批准时调用，UI 卡片直接可见）。"""
    summary = str((name_list or {}).get("name_list_summary") or "").strip()
    if not summary:
        return note or ""
    line = f"[名单核对] {summary}"
    base = (note or "").strip()
    if line in base:
        return base
    return f"{base}；{line}" if base else line


__all__ = ["match_name_list", "append_to_note", "looks_like_name_list"]
