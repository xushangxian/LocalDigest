"""去重 / 需重分析判定（薄封装，核心逻辑在 store.record 的 UPSERT）。"""


def need_analysis(new_ch: str | None, old_ch: str | None, state: str) -> bool:
    """旧值不存在 / 内容变了 / 之前是 pending → 需要（重新）分析。"""
    return old_ch is None or (new_ch != old_ch) or state == "pending"