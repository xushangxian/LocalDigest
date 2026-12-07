"""审批页规则丢弃审计视图：互斥切换 + status 映射（只读，不可审批）。"""
from localdigest.gui.qml_bridge import Backend


class _FakeFacade:
    def appearance(self) -> dict:
        return {}

    def pending_approvals(self, limit=200, include_low_relevance=False):
        return [{"message_key": "pending:1", "result": "pending_approval",
                 "content": "明天开会", "title": "开会"}]

    def needs_review_queue(self, limit=200):
        return []

    def filtered_records(self, limit=200):
        return [{"message_key": "dropped:1", "result": "rule_dropped",
                 "content": "收到", "note": "rule=ack; reason=纯应答"}]

    def pending_count(self):
        return 1

    def update_settings(self, patch) -> None:
        pass


def _bridge():
    b = Backend(_FakeFacade())  # type: ignore[arg-type]
    b.refreshApprovals()
    return b


def test_default_shows_pending_only():
    b = _bridge()
    assert b.showFiltered is False
    assert b.approvalRecord(0)["status"] == "pending_approval"


def test_show_filtered_switches_data_source():
    b = _bridge()
    b.setShowFiltered(True)
    assert b.showFiltered is True
    rec = b.approvalRecord(0)
    assert rec["status"] == "rule_dropped"
    assert "rule=ack" in rec["note"]


def test_low_relevance_and_filtered_are_mutually_exclusive():
    b = _bridge()
    b.setShowFiltered(True)
    b.setShowLowRelevance(True)
    assert b._show_filtered is False
    assert b.showLowRelevance is True
    b.setShowFiltered(True)
    assert b.showLowRelevance is False
