"""extract_json_array 容错解析 + P0-5 花括号 prompt 渲染回归。"""
from localdigest.llm.pipeline import extract_json_array
from localdigest.llm import prompts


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
