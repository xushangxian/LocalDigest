"""标题质量闸门：招募类标题必须保留活动主体，不能只写「报名：现招募」。"""
from __future__ import annotations

from localdigest.core.parsers.messages import Message
from localdigest.llm import pipeline, prompts
from localdigest.llm.fallback import extract_event_title

SAMPLE = """AI对于各位同学：
现招募12月6号浙江省高校校园足球联赛啦啦队志愿者，本次报名本科生和研究生采用pu口袋校园进行，时长认定是志愿服务时长，pu口袋只做报名管理，不记录pu。
1.工作地点:新城校区田径场
2.工作人数:啦啦队志愿者241人
3.工作时间:
12月6日（周日）13：30-16：30，比赛于14:00正式开始
4.报名截止12月4日下午13点
6.招募链接：https://h5.pocketuni.net/share/activityDetail?activityId=391769204916225"""


def _msg() -> Message:
    return Message(table="group", msg_id=99, time=1764900000, peer="g1",
                   sender_uid="u1", sender_nick="n1", elem_type=0,
                   text=SAMPLE, raw=b"")


def test_weak_title_detection():
    assert pipeline._is_weak_title("报名：现招募")
    assert pipeline._is_weak_title("招募")
    assert not pipeline._is_weak_title("提交实验报告")
    assert not pipeline._is_weak_title("参加：2025-2026学年学生表彰大会观众招募")


def test_deterministic_title_keeps_event_name():
    assert extract_event_title(SAMPLE) == "浙江省高校校园足球联赛啦啦队志愿者招募"


def test_repair_generic_title_uses_event_name():
    items = [{"title": "报名：现招募"}]
    out = pipeline._repair_generic_title(items, _msg())
    assert out[0]["title"] == "浙江省高校校园足球联赛啦啦队志愿者招募"


def test_history_title_wins_for_correction():
    items = [{"title": "报名：现招募"}]
    out = pipeline._repair_generic_title(
        items, _msg(), ["浙江省高校校园足球联赛啦啦队志愿者招募"])
    assert out[0]["title"] == "浙江省高校校园足球联赛啦啦队志愿者招募"


def test_analyze_message_repairs_model_title():
    class FakeBackend:
        def complete(self, prompt):
            return ('[{"is_notice":true,"category":"activity","importance":"mid",'
                    '"title":"报名：现招募","time_expr":"12月4日13点",'
                    '"due_at":"2026-12-04T13:00:00","is_correction":false,'
                    '"note":"报名链接 https://example.com/signup"}]')

    out = pipeline.analyze_message(FakeBackend(), _msg(), "志愿者群",
                                   prompt_tpl=prompts.NOTICE_PROMPT)
    assert out[0]["title"] == "浙江省高校校园足球联赛啦啦队志愿者招募"


def test_default_prompt_no_longer_calls_signup_exam():
    assert "只有「报名考试/资格审核」才归 exam" in prompts.NOTICE_PROMPT
    assert "<活动或项目名>招募" in prompts.NOTICE_PROMPT
    assert "不得只写「报名/招募/现招募/通知」" in prompts.RETRY_PROMPT
