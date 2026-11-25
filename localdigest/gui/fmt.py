"""GUI 通用格式化工具。"""

CATEGORY_NAMES = {"homework": "作业", "exam": "考试", "activity": "活动", "other": "其他"}
IMPORTANCE_NAMES = {"low": "低", "mid": "中", "high": "高"}


def fmt_due(due_at) -> str:
    if not due_at:
        return ""
    s = str(due_at)
    try:
        if len(s) == 10:  # 纯日期 YYYY-MM-DD
            return s
        return s.replace("T", " ")[:16]  # ISO 日期时间 → 精确到分
    except Exception:
        return s


def todo_meta(t: dict) -> str:
    parts: list[str] = []
    cat = t.get("category") or ""
    if CATEGORY_NAMES.get(cat):
        parts.append(CATEGORY_NAMES[cat])
    imp = t.get("importance") or ""
    if imp and imp != "mid":
        parts.append(IMPORTANCE_NAMES.get(imp, imp) + "优先级")
    if t.get("due_at"):
        parts.append(fmt_due(t["due_at"]))
    return " · ".join(parts)