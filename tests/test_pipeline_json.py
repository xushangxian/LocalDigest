"""extract_json_array 容错解析 + P0-5 花括号 prompt 渲染回归。"""
from localdigest.llm.pipeline import extract_json_array
from localdigest.llm import prompts
from localdigest.llm.backends import (
    OllamaBackend, OpenAICompatBackend, normalize_endpoint, openai_chat_url,
)


def test_endpoint_normalization():
    """跨机日志：endpoint 只填域名 → httpx UnsupportedProtocol，判定全失败。"""
    assert normalize_endpoint("api.siliconflow.cn/v1") == "https://api.siliconflow.cn/v1"
    assert normalize_endpoint("localhost:11434") == "http://localhost:11434"
    assert normalize_endpoint("127.0.0.1:11434/") == "http://127.0.0.1:11434"
    assert normalize_endpoint("http://127.0.0.1:11434/") == "http://127.0.0.1:11434"
    assert normalize_endpoint("https://api.openai.com/v1/") == "https://api.openai.com/v1"
    assert openai_chat_url("api.example.com/v1") == "https://api.example.com/v1/chat/completions"


def test_backends_normalize_on_construction():
    assert OllamaBackend("localhost:11434").endpoint == "http://localhost:11434"
    assert OpenAICompatBackend("api.siliconflow.cn/v1", "m").endpoint == "https://api.siliconflow.cn/v1"


def test_parse_array_object_and_fences():
    assert extract_json_array('[{"title":"开会","time_expr":"周五"}]')[0]["title"] == "开会"
    assert extract_json_array('```json\n[{"title":"报名"}]\n```')[0]["title"] == "报名"
    assert extract_json_array('{"is_notice":true,"title":"缴费"}')[0]["title"] == "缴费"


def test_is_notice_false_and_noise():
    assert extract_json_array('{"is_notice":false}') == []
    assert extract_json_array("模型胡言乱语") == []
    assert extract_json_array("") == []


def test_items_limit_is_12():
    items = [{"title": f"事项{i}"} for i in range(20)]
    import json
    assert len(extract_json_array(json.dumps(items, ensure_ascii=False))) == 12


def test_render_prompt_with_json_braces():
    # P0-5：自定义 prompt 含 JSON 花括号，旧 str.format 会 KeyError
    text = prompts.render_prompt(
        '群名 {group_name} 输出 {"is_notice": true, "title": "x"} {"weird"}',
        group_name="测试群",
    )
    assert "测试群" in text
    # JSON 花括号必须原样保留，不能被当成 format 字段
    assert '{"is_notice": true, "title": "x"}' in text


def test_analyze_batch_uses_effective_prompt(monkeypatch):
    # 自定义 prompt 保存后，批量判定路径也要生效（此前硬编码 NOTICE_PROMPT）
    from localdigest.core.parsers.messages import Message
    from localdigest.llm import pipeline

    marker = "【自定义批量提示词-CUSTOM-MARKER】{group_name} {context}"
    monkeypatch.setattr(prompts, "effective_prompt", lambda: marker)

    seen = {}

    class FakeBackend:
        def complete(self, prompt):
            seen["prompt"] = prompt
            return '[{"title":"批量通知"}]'

    msg = Message(table="group", msg_id=1, time=1000, peer="g1",
                  sender_uid="u1", sender_nick="n1", elem_type=0,
                  text="明天开会", raw=b"")
    result = pipeline.analyze_batch(FakeBackend(), [msg], "测试群")
    assert result[0]["title"] == "批量通知"
    assert "【自定义批量提示词-CUSTOM-MARKER】" in seen["prompt"]
    assert "测试群" in seen["prompt"]


def test_context_messages_are_read_only_context():
    """跨机日志：「截止时间27日」必须和上一条通知同屏，但不能被当成待判定对象。"""
    from localdigest.core.parsers.messages import Message
    from localdigest.llm import pipeline

    seen = {}

    class FakeBackend:
        def complete(self, prompt):
            seen["prompt"] = prompt
            return '[{"title":"钉钉报名"}]'

    def m(msg_id, text):
        return Message(table="group", msg_id=msg_id, time=1000 + msg_id,
                       peer="g1", sender_uid="u1", sender_nick="n1",
                       elem_type=0, text=text, raw=b"")

    prev = m(1, "途径：钉钉")
    target = m(2, "截止时间27日")
    result = pipeline.analyze_message(FakeBackend(), target, "班级群",
                                      context_messages=[prev])
    assert result[0]["title"] == "钉钉报名"
    assert "【同会话上文（仅供理解语境，不要当作本条通知）】" in seen["prompt"]
    assert "途径：钉钉" in seen["prompt"]
    assert "【本条待判定消息】" in seen["prompt"]
    # 上文消息不能混进判定对象段落
    assert seen["prompt"].split("【本条待判定消息】")[-1].count("截止时间27日") == 1
    assert "途径：钉钉" not in seen["prompt"].split("【本条待判定消息】")[-1]


def test_analyze_batch_accepts_explicit_prompt():
    # 显式传入 prompt_tpl 时优先用它（与 analyze_message 一致）
    from localdigest.core.parsers.messages import Message
    from localdigest.llm import pipeline

    seen = {}

    class FakeBackend:
        def complete(self, prompt):
            seen["prompt"] = prompt
            return "[]"

    msg = Message(table="group", msg_id=2, time=1000, peer="g1",
                  sender_uid="u1", sender_nick="n1", elem_type=0,
                  text="明天开会", raw=b"")
    pipeline.analyze_batch(FakeBackend(), [msg], "群", prompt_tpl="显式模板 {context}")
    assert "显式模板" in seen["prompt"]
