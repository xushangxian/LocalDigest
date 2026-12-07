"""LLM Prompt 模板与上下文组装。

模型输出统一为 **JSON 数组**：一条消息可能包含多个独立通知（多场次、前置动作、
事后交付、占位项），由模型拆分后逐条输出；无通知时输出 ``[]``。
"""

NOTICE_PROMPT = """你是通知识别助手。判断消息是否为「通知」——有时效、需本人关注或行动的内容（作业、考试、活动、缴费、截止时间等）。

群名/会话：{group_name}
消息（方括号「YYYY-MM-DD HH:MM 周X」为发送时间）：
{context}

【判定标准】
是通知：包含具体事项（会议/课程/讲座/培训/考试/作业/缴费/活动/填报等）且有明确时间或明确行动要求。
不是通知：纯闲聊、表情、接龙「收到/1」、无时效的群公告、选题清单、写作建议、UI 修改意见等。

【category 只能取以下英文值之一，不要输出中文】
homework：作业、报告、材料、论文提交
exam：考试、测验、资格审查（只有「报名考试/资格审核」才归 exam）
activity：讲座、培训、宣讲、班会、比赛、志愿、志愿者招募、活动报名、团建、招聘会
other：会议、缴费、停水停电、防诈骗提醒、调课、其他事务

【importance】
high：有明确截止且距发送时间 24 小时内，或考试/缴费/评优前置等不可错过事项
mid：有明确截止但较远，或需提前准备
low：仅告知性、无需行动

【时间字段怎么填（重要）】
- time_expr：把原文里表示时间的那一段**原样摘录**，不要改写、不要自己推算。
  例：「下周一节课前」「4月30日下午15:30」「本周五」「月底前」「明天下午三点」。
  消息里没有时间就填 null。程序会用这个原文串精确计算日期，比你直接算更可靠。
- due_at：你按理解给出一个 ISO 日期（YYYY-MM-DDTHH:MM:SS）即可，仅作参考校验；
  算不准没关系，留 null 也行。程序会以 time_expr 的精确解析结果为准。
  只给日期无时刻时：截止类填 T23:59:59，开始类填 T00:00:00。
- is_correction：这条消息是否在**修改/更正之前的一条通知**（出现「改为/调整到/延期到/
  更正/原定X现Y」等）。是则 true，否则 false。

【输出要求】
- 输出 **JSON 数组**（即使只有一条也要用数组包起来），不要 markdown，不要解释。
- 一条消息里若有多个独立事项、各有自己的截止时间，必须**拆成多个数组元素**，
  每个元素带自己的 time_expr 和 due_at；绝不能把它们压成一条、只留一个日期。
- 是通知的元素：{{"is_notice": true, "category": "activity", "importance": "mid", "title": "简短中文标题", "time_expr": "6月5日9:00", "due_at": "2026-06-05T09:00:00", "is_correction": false, "note": "时间；地点；要求"}}
- 不是通知：输出 []。
- title 不超过 20 字，必须是原文里的**具体活动/事项名称**；禁止只写「报名」「招募」「现招募」「通知」或「报名：现招募」这类泛化短语。招募/活动报名类写成「<活动或项目名>招募」，不要丢掉活动主体。
- note 用「；」分隔要点，无细节填 ""。
- 原文里若有报名/详情链接（http:// 或 https:// 开头），必须**原样完整摘录**到 note 里（保留 # 等符号），不要省略或改写成「见链接」。
- due_at 无时间信息填 null，格式必须是 YYYY-MM-DDTHH:MM:SS。

【示例1】
消息：[2026-06-04 20:00 周三] 【通知】时间：6月5日 9:00-11:00｜地点：图书馆报告厅｜内容：就业指导讲座｜主讲：李老师｜要求：大三全体参加
→ [{{"is_notice": true, "category": "activity", "importance": "mid", "title": "就业指导讲座", "time_expr": "6月5日9:00", "due_at": "2026-06-05T09:00:00", "is_correction": false, "note": "6月5日9:00-11:00；图书馆报告厅；主讲李老师；大三全体参加"}}]

【示例2】
消息：[2026-11-05 21:00 周四] 哈哈哈好的
→ []

【示例3】
消息：[2026-11-03 09:00 周一] 本周五前交实验报告，纸质版交到 A301
→ [{{"is_notice": true, "category": "homework", "importance": "mid", "title": "提交实验报告", "time_expr": "本周五", "due_at": "2026-11-06T23:59:59", "is_correction": false, "note": "本周五前提交；纸质版交 A301"}}]

【示例4】
消息：[2026-11-05 21:15 周四] 学院定于4月30日下午15:30在报告厅召开全院教职工大会，请全体教师准时参加
→ [{{"is_notice": true, "category": "other", "importance": "high", "title": "全院教职工大会", "time_expr": "4月30日下午15:30", "due_at": "2026-04-30T15:30:00", "is_correction": false, "note": "4月30日15:30；报告厅；全体教师参加"}}]

【示例5·改期】
消息：[2026-11-05 21:20 周四] 更正通知：毕业论文答辩时间由原定6月5日改为6月8日，地点不变
→ [{{"is_notice": true, "category": "homework", "importance": "high", "title": "毕业论文答辩", "time_expr": "6月8日", "due_at": "2026-06-08T00:00:00", "is_correction": true, "note": "原定6月5日，改至6月8日；地点不变"}}]

【示例6·一条消息多个事项各自截止——必须拆成多条】
消息：[2026-11-20 12:00 周四] 事项一：提交实习报告，截止11月23日
事项二：完成网上评教，截止11月27日
事项三：核对档案，截止12月2日
→ [{{"is_notice": true, "category": "homework", "importance": "mid", "title": "提交实习报告", "time_expr": "11月23日", "due_at": "2026-11-23T23:59:59", "is_correction": false, "note": "截止11月23日"}}, {{"is_notice": true, "category": "other", "importance": "mid", "title": "完成网上评教", "time_expr": "11月27日", "due_at": "2026-11-27T23:59:59", "is_correction": false, "note": "截止11月27日"}}, {{"is_notice": true, "category": "other", "importance": "mid", "title": "核对档案", "time_expr": "12月2日", "due_at": "2026-12-02T23:59:59", "is_correction": false, "note": "截止12月2日"}}]

【示例7·志愿者招募——标题必须带活动主体】
消息：[2026-12-04 10:00 周五] 各位同学：现招募12月6号浙江省高校校园足球联赛啦啦队志愿者，报名截止12月4日13点，链接 https://example.com/signup
→ [{{"is_notice": true, "category": "activity", "importance": "mid", "title": "浙江省高校校园足球联赛啦啦队志愿者招募", "time_expr": "12月4日13点", "due_at": "2026-12-04T13:00:00", "is_correction": false, "note": "12月6日13:30-16:30；新城校区田径场；报名截止12月4日13点；https://example.com/signup"}}]"""


def _row(m: dict) -> str:
    sender = m.get("sender_name") or m.get("sender_uid") or "?"
    content = m.get("content") or "[非文本]"
    t = m.get("time") or ""
    return f"[{t}][{sender}] {content}" if t else f"[{sender}] {content}"


def build_context(messages: list[dict], limit: int = 8) -> str:
    """把消息列表拼成 prompt 上下文（按时间**正序**，最近的在后，最多 limit 条）。"""
    selected = messages[-limit:] if limit and len(messages) > limit else messages
    return "\n".join(_row(m) for m in selected)


RETRY_PROMPT = """只输出一个 JSON 对象，不要数组、不要解释、不要 markdown。判断下面这条消息是否属于通知；不是通知时 is_notice=false。

群名/会话：{group_name}
发送时间：{time}
消息内容：{content}

对象字段：is_notice（true/false）、category（homework/exam/activity/other）、importance（low/mid/high）、title（不超过20字，必须是具体活动/事项名称，不得只写「报名/招募/现招募/通知」）、time_expr（原文时间串，原样摘录，无则 null）、due_at（YYYY-MM-DDTHH:MM:SS 或 null，仅参考）、is_correction（是否改期 true/false）、note（要点，可空字符串）。
含具体事项（会议/课程/活动/作业/缴费等）及时间/地点/对象之一就要输出 is_notice=true。time_expr 务必原样摘录原文时间；due_at 可留 null。出现「改为/延期/更正/原定X现Y」时 is_correction=true。原文的 http/https 链接必须原样完整放进 note（含 # 等符号），不要省略。"""


def render_prompt(template: str, **values) -> str:
    """安全渲染提示词：只替换指定的占位符，**不解析 JSON 花括号**。

    用户在设置页保存的提示词里经常直接写 {"is_notice": ...}。用 str.format()
    会把这些花括号当成字段而抛 KeyError。这里做纯字符串替换，并把内置模板里
    为 format 准备的 {{ }} 还原成单个花括号，两种写法都能用。
    """
    text = template
    for key, value in values.items():
        text = text.replace("{" + key + "}", str(value))
    return text.replace("{{", "{").replace("}}", "}")


def build_retry_prompt(content: str, group_name: str = "", time: str = "") -> str:
    return render_prompt(RETRY_PROMPT, group_name=group_name or "未知会话",
                         time=time or "未知", content=content)


# ---------------------------------------------------------------- 身份关联标注
# 格式 A（紧凑自然句）：在渲染后的 prompt 末尾追加，绝不改动用户自定义模板。
# 用 replace 而非 format，输出示例里的 JSON 花括号无需转义。

IDENTITY_BLOCK = """
【我的身份（仅本群）】
{my_identity}

【身份关联判断规则】
对上面每条通知判断与我本人是否相关：
- related：明确点名我/我的别名、要求我职责范围内的事，或对象是「全体/所有同学」等包含我的群体。
- unrelated：明确指定其他角色或人群，且不含任何包含我的表述。
- uncertain：对象不明，或同时出现包含我和不包含我的对象。
证据 related_points / unrelated_points 必须逐字摘自原文，不得改写或编造；每侧最多 3 条、每条不超过 60 字。
relevance_reason 用一句话说明依据。suggest_action 只是建议（keep/review/ignore），不得改变 is_notice 字段。

【每个数组元素新增字段】
"identity_relevance": "related" | "unrelated" | "uncertain",
"related_points": ["原文片段", ...],
"unrelated_points": ["原文片段", ...],
"relevance_reason": "一句话理由",
"suggest_action": "keep" | "review" | "ignore"
"""


def identity_summary(cfg: dict | None) -> str:
    """把每群身份配置拼成一句自然摘要（格式 A）。未配置返回空串。"""
    if not isinstance(cfg, dict):
        return ""
    display = str(cfg.get("display") or "").strip()
    aliases = [a.strip() for a in
               str(cfg.get("aliases") or "").replace("，", ",").split(",")
               if a.strip()]
    role = str(cfg.get("role") or "").strip()
    note = str(cfg.get("note") or "").strip()
    if not display and aliases:
        display = aliases.pop(0)
    parts: list[str] = []
    if display:
        parts.append(f"我是「{display}」")
    if aliases:
        parts.append("群里也叫" + "".join(f"「{a}」" for a in aliases))
    line = "，".join(parts)
    if role:
        line += f"，身份/职责：{role}"
    if note:
        line += f"。补充：{note}"
    return (line + "。") if line else ""


def append_identity_block(prompt: str, summary: str) -> str:
    """只在配置了身份时追加身份块；用户自定义 prompt 原样保留。"""
    if not summary:
        return prompt
    return prompt + "\n" + IDENTITY_BLOCK.replace("{my_identity}", summary)


def effective_prompt() -> str:
    """当前生效的判定提示词：优先用户在设置/AI 页保存的，否则内置 v2。"""
    try:
        from localdigest import settings
        return settings.get_ai_debug_prompt()
    except Exception:  # noqa: BLE001
        return NOTICE_PROMPT
