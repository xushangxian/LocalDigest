"""原文链接保留：送审分析/扫描判定不能把报名链接当噪音删掉。"""
from __future__ import annotations

from localdigest.llm.pipeline import (
    _extract_urls,
    restore_links_from_source,
)

MSG = """各位同学们:
现招募50名同学作为"同心话团结"微宣讲比赛观众，该活动设有pu。
时间: 12月2日（周三）晚18:00开始
地址:新城校区地点待定
报名链接https://v.wjx.cn/vm/O1E4IDA.aspx#
请考虑清楚后再报名，活动报名成功后，非特殊原因不可中途退出。"""


def test_extract_url_keeps_fragment_hash():
    urls = _extract_urls(MSG)
    assert urls == ["https://v.wjx.cn/vm/O1E4IDA.aspx#"]


def test_extract_url_stops_at_chinese_punctuation():
    text = "报名 https://a.cn/x?b=1，截止12月2日 另见 http://b.org/p#top。"
    assert _extract_urls(text) == [
        "https://a.cn/x?b=1",
        "http://b.org/p#top",
    ]


def test_restore_adds_missing_link_to_note():
    items = [{"title": "微宣讲比赛观众招募", "note": "12月2日18:00；新城校区"}]
    out = restore_links_from_source(items, MSG)
    assert "报名/详情链接：https://v.wjx.cn/vm/O1E4IDA.aspx#" in out[0]["note"]
    assert out[0]["title"] == "微宣讲比赛观众招募"  # 其它字段不动


def test_restore_is_idempotent():
    items = [{"title": "招募", "note": "时间；地点"}]
    once = restore_links_from_source([dict(i) for i in items], MSG)
    twice = restore_links_from_source([dict(i) for i in once], MSG)
    assert once[0]["note"] == twice[0]["note"]


def test_restore_keeps_existing_link_without_duplicate():
    url = "https://v.wjx.cn/vm/O1E4IDA.aspx#"
    items = [{"title": "招募", "note": f"报名链接：{url}"}]
    out = restore_links_from_source(items, MSG)
    assert out[0]["note"].count(url) == 1


def test_restore_noop_without_urls():
    items = [{"title": "开会", "note": "明天9点"}]
    assert restore_links_from_source(items, "明天9点在A301开会") == items
