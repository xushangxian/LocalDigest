# -*- coding: utf-8 -*-
"""LocalDigest 媒体能力模拟测试数据：生成 + 自检（一键可复跑）。

用法（项目根目录）：
    .venv/Scripts/python.exe 模拟测试数据/_生成与自检.py

生成内容：
    01_文本通知.txt / 02_语音稿.txt
    附件/*.docx|*.xlsx|*.pdf|*.txt|*.csv|*.md
    图片/*.png
    自检结果.txt

自检复用项目自身的解析/识别函数（attachment.extract_text / ocr.image_to_text /
llm.rules / media.name_list），不依赖 LLM 后端，保证「发出去之前数据就是好的」。
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJ = ROOT.parent
sys.path.insert(0, str(PROJ))

ATT = ROOT / "附件"
IMG = ROOT / "图片"
ATT.mkdir(exist_ok=True)
IMG.mkdir(exist_ok=True)

FONT_REG = "C:/Windows/Fonts/msyh.ttc"
FONT_BOLD = "C:/Windows/Fonts/msyhbd.ttc"

IDENTITY = {"display": "张大炜", "aliases": "张大伟,大炜"}


# ---------------------------------------------------------------- 1. 文本通知
TEXT_NOTICE = """LocalDigest 模拟数据 · 纯文本通知消息
=====================================================================
用法：把「---」之间的正文单独复制到 QQ / 微信 / 钉钉发送（编号行不要复制）。
日期按 2026 年 12 月设计（今天 12-06 周日）：12-09 周三、12-12 周六、
12-18 周五、12-20 周日。每条都含「事项词 + 明确时间」，能过规则层并被判为通知。

【A 组 · 基础通知（三个平台都发一遍，验证各平台文本采集链路）】

===== T1 会议 / 班会 =====
【会议通知】请 Z25 计算机 2 班全体同学于 12 月 9 日（周三）下午 14:30 在信息工程学院 A305 参加期末考核动员班会，务必准时到场，请相互转告。
---------------------------------------------------------------------
===== T2 作业 / 提交截止 =====
通知：大数据课程期末考核作业（日志统计分析与可视化报告及脚本）请于 12 月 20 日 23:59 前提交至学习通，逾期不再接收，请大家尽早完成。
---------------------------------------------------------------------
===== T3 考试安排 =====
考试安排：《数据挖掘》期末考试定于 12 月 18 日（周五）上午 9:00 在教三 201 举行，请携带学生证和黑色签字笔，提前 15 分钟到场。
---------------------------------------------------------------------
===== T4 缴费 / 领取 =====
通知：教材费补缴截止时间为 12 月 15 日 17:00，请各位同学登录财务系统完成缴费，逾期将影响下学期教材领取。
---------------------------------------------------------------------
===== T5 改期 / 地点变更 =====
通知：原定 12 月 8 日的《人工智能前沿》讲座调整为 12 月 10 日晚上 19:00 举行，地点改为图书馆一楼报告厅，请相互转告。
---------------------------------------------------------------------
===== T6 短通知（边界：验证 should_drop_short_result 不误杀） =====
周六开会
---------------------------------------------------------------------

【B 组 · 报名 → 名单配套（钉钉优先，验证报名两阶段 + 名单入选派生）】
!! 顺序很重要：先发 B1 报名通知，等它被判定后，再发「图片/志愿者入选名单_含张大炜.png」。
!! 名单 OCR 命中「张大炜」后，才会派生「参加：」活动日待办。

===== B1 志愿者招募（报名类，due_at = 发布日） =====
【志愿者招募】校园迎新志愿服务定于 12 月 12 日（周六）上午 8:30 在图书馆南门集合，现招募 30 名志愿者，名额有限，请有意向的同学于 12 月 10 日前填写问卷报名，欲报从速。
---------------------------------------------------------------------
===== B2 材料提交（与附件测试混用时的对照） =====
通知：请各班学习委员于 12 月 16 日 18:00 前将本班期末考核材料汇总表提交至学院邮箱，文件命名格式为「班级+负责人」。
---------------------------------------------------------------------

【C 组 · 对照组（应当被规则层丢弃，用来验证过滤没被改坏）】

===== C1 纯应答 =====
收到
---------------------------------------------------------------------
===== C2 纯链接 =====
https://example.com/notice/2026
---------------------------------------------------------------------
===== C3 模糊讨论（无时间、无强事项词） =====
要么再开一节课，要么就看看学院怎么安排吧
---------------------------------------------------------------------

【D 组 · 长通知（验证微信 zstd 压缩长文本 + P0-15 关键句截取）】

===== D1 长篇答辩安排 =====
关于 2026 届毕业设计开题答辩安排的通知：请全体同学注意，开题答辩定于 12 月 24 日（周四）下午 14:00 在信息工程学院 A305、A306 两个教室同时举行，请各位同学于 12 月 22 日 18:00 前将开题报告纸质版一式三份交至各班学习委员处，并由学习委员统一报送学院教务办公室；答辩当天请提前 20 分钟到场签到，按学号顺序进行陈述，每人陈述不超过 8 分钟；因故不能按时参加的同学须在 12 月 23 日前向辅导员提交书面申请，未经批准不得缺席。另附评审分组表及答辩评分表，请相互转告，务必按时提交材料。
---------------------------------------------------------------------
"""


# ---------------------------------------------------------------- 2. 语音稿
VOICE_SCRIPT = """LocalDigest 模拟数据 · ASR 语音稿
=====================================================================
用法：在 QQ / 微信里按住说话，照着念下面的稿子（不要用文字消息发）。
念清楚、语速正常、每条 5~12 秒，环境尽量安静。

【平台前提，非常关键】
- QQ 语音：发完即可，音频缓存在 nt_qq/nt_data/Ptt/<年月>/Ori/<md5>.amr
  （扩展名是 amr，实际是 SILK_V3），需 media.asr_enabled = true。
- 微信语音：发完必须【在本机点开播放一次】再重新解密快照！
  音频本体在 media_N.plain 的 VoiceInfo BLOB，没播放过就没有该记录，
  富化会报 wechat_audio_cache_miss。需 media.asr_enabled = true。
- 钉钉语音（contentType=1400 音频）走 QQ 的 Ptt 定位逻辑，缓存路径不一致，
  ASR 大概率 miss，本次不推荐用它测 ASR，只作观察项。

===== V1 会议通知（对应探针报告里验证过的「明天下午四点开会」同类） =====
通知，明天下午四点在信息工程学院 A 三零五开班会，请全体同学准时参加，务必到场。
---------------------------------------------------------------------
===== V2 提交截止 =====
请各位同学注意，大数据期末作业十二月二十号晚上十一点五十九分截止提交，逾期不收，请抓紧时间。
---------------------------------------------------------------------
===== V3 报名提醒（可与 B1 报名通知对照） =====
志愿者招募，本周六上午八点半在图书馆南门集合，名额三十人，想参加的同学周五前填问卷报名。
---------------------------------------------------------------------

【预期】运行日志出现「语音转写完成」，msg.text 被替换为转写文本，
转写文本含时间 + 事项词 → 进入通知判定 → 审批页出现待办。
"""


# ---------------------------------------------------------------- 3. 附件
def make_docx(path: Path):
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.add_heading("关于大数据课程期末考核安排的通知", level=1)
    for p in [
        "信息工程学院 Z25 计算机 2 班全体同学：",
        "现将 2026-2027 学年第一学期《大数据技术与应用》期末考核安排通知如下，请各位同学务必按时完成。",
        "一、考核内容：基于 MapReduce / Spark 的日志数据统计分析与可视化，需提交分析报告、可运行脚本及结果图表。",
        "二、提交截止：12 月 20 日 23:59 前上传至学习通，逾期不再接收。",
        "三、答辩安排：12 月 24 日下午 14:00 在信息工程学院 A305 教室分组进行，每人陈述 8 分钟。",
        "四、地点与材料：纸质报告一式两份于 12 月 22 日 18:00 前交至学习委员处。",
        "请相互转告，务必按时提交材料。",
    ]:
        doc.add_paragraph(p)
    t = doc.add_table(rows=1, cols=4)
    hdr = t.rows[0].cells
    for c, v in zip(hdr, ["事项", "截止时间", "提交方式", "地点"]):
        c.text = v
    for row in [
        ("分析报告与脚本", "12月20日 23:59", "学习通在线提交", "线上"),
        ("纸质报告", "12月22日 18:00", "交学习委员", "学院教务办"),
        ("分组答辩", "12月24日 14:00", "现场陈述", "A305 教室"),
    ]:
        cells = t.add_row().cells
        for c, v in zip(cells, row):
            c.text = v
    doc.save(str(path))


def make_xlsx(path: Path):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "志愿者排班"
    ws.append(["校园迎新志愿服务 · 志愿者排班表（12月12日 周六）"])
    ws.append(["姓名", "班级", "岗位", "服务日期", "开始时间", "集合地点"])
    rows = [
        ("张大炜", "Z25计算机2班", "签到引导", "12月12日", "8:30", "图书馆南门"),
        ("李思远", "Z25计算机1班", "物资分发", "12月12日", "8:30", "图书馆南门"),
        ("王雨桐", "Z25软件1班", "路线指引", "12月12日", "9:00", "图书馆东侧"),
        ("陈嘉宁", "Z25计算机2班", "签到引导", "12月12日", "8:30", "图书馆南门"),
        ("赵一鸣", "Z25信工3班", "秩序维护", "12月12日", "9:00", "图书馆正门"),
        ("孙晓彤", "Z25数电1班", "摄影记录", "12月12日", "9:00", "图书馆正门"),
    ]
    for r in rows:
        ws.append(list(r))
    ws.append([])
    ws.append(["请以上同学 12月12日 上午 8:20 在图书馆南门集合签到，务必准时。"])
    ws2 = wb.create_sheet("注意事项")
    ws2.append(["事项", "时间", "说明"])
    ws2.append(["岗前培训", "12月11日 19:00", "线上腾讯会议，务必参加"])
    ws2.append(["服务集合", "12月12日 8:20", "图书馆南门，迟到请联系负责人"])
    wb.save(str(path))


def make_pdf(path: Path, lines: list[str]):
    """手写一份 Type0/Identity-H + ToUnicode 的文本型 PDF（不依赖 reportlab）。

    pypdf 走 ToUnicode CMap 抽取中文，正好对应 attachment._from_pdf 的行为。
    """
    content = ["BT", "/F1 14 Tf", "18 TL", "1 0 0 1 56 780 Tm"]
    codes: set[int] = set()
    for ln in lines:
        b = ln.encode("utf-16-be")
        for i in range(0, len(b), 2):
            codes.add((b[i] << 8) | b[i + 1])
        content.append(f"<{b.hex().upper()}> Tj")
        content.append("T*")
    content.append("ET")
    stream = "\n".join(content).encode("latin-1")

    cmap = [
        "/CIDInit /ProcSet findresource begin",
        "12 dict begin",
        "begincmap",
        "/CMapName /Adobe-Identity-UCS def",
        "/CMapType 2 def",
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
        "1 begincodespacerange",
        "<0000> <FFFF>",
        "endcodespacerange",
    ]
    codes_sorted = sorted(codes)
    for i in range(0, len(codes_sorted), 100):
        chunk = codes_sorted[i:i + 100]
        cmap.append(f"{len(chunk)} beginbfchar")
        cmap.extend(f"<{c:04X}> <{c:04X}>" for c in chunk)
        cmap.append("endbfchar")
    cmap += [
        "endcmap",
        "CMapName currentdict /CMap defineresource pop",
        "end",
        "end",
    ]
    cmap_stream = "\n".join(cmap).encode("latin-1")

    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type0 /BaseFont /Identity-H /Encoding /Identity-H "
        b"/DescendantFonts [6 0 R] /ToUnicode 7 0 R >>",
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /MSYH "
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
        b"/DW 1000 /CIDToGIDMap /Identity >>",
        b"<< /Length " + str(len(cmap_stream)).encode() + b" >>\nstream\n" + cmap_stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for idx, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{idx} 0 obj\n".encode()
        out += body + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n").encode()
    path.write_bytes(bytes(out))


def make_attachments():
    make_docx(ATT / "期末考核安排通知.docx")
    make_xlsx(ATT / "志愿者排班表.xlsx")
    make_pdf(ATT / "补考安排通知.pdf", [
        "关于《数据结构》补考安排的通知",
        "信息工程学院 Z25 计算机 2 班：",
        "补考定于 12 月 17 日（周四）下午 15:00 在教三 402 举行。",
        "请相关同学于 12 月 15 日 18:00 前到教务办公室领取补考准考证，",
        "考试当天携带学生证与准考证，提前 15 分钟到场。",
        "逾期未领取准考证者视为放弃补考资格，请相互转告，务必按时参加。",
    ])
    (ATT / "讲座改期通知.txt").write_text(
        "【讲座改期通知】\n"
        "原定 12 月 8 日 19:00 的《人工智能前沿》讲座调整为 12 月 10 日晚上 19:00 举行，"
        "地点改为图书馆一楼报告厅。\n"
        "请已报名的同学于 12 月 10 日 18:45 前到场签到，请相互转告，务必准时。\n",
        encoding="utf-8")
    with (ATT / "值班安排.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["姓名", "班级", "值班日期", "开始时间", "结束时间", "地点"])
        for row in [
            ("刘泽宇", "Z25计算机1班", "12月14日", "14:00", "17:00", "机房A301"),
            ("何欣怡", "Z25计算机2班", "12月15日", "14:00", "17:00", "机房A301"),
            ("吴俊杰", "Z25软件1班", "12月16日", "9:00", "12:00", "机房A302"),
        ]:
            w.writerow(row)
        w.writerow(["请以上同学按值班时间到机房签到，务必准时，不得无故缺席。"])
    # 边界用例：无通知要点 → file_to_summary 应抛「附件摘要无通知要点」
    (ATT / "课程复习要点.md").write_text(
        "# 《数据挖掘》复习要点\n\n"
        "1. 分类与聚类的区别：分类有监督，聚类无监督。\n"
        "2. 决策树的信息增益与基尼系数计算方式。\n"
        "3. K-Means 的初始中心选择对收敛结果的影响。\n"
        "4. 关联规则中支持度、置信度、提升度的定义。\n",
        encoding="utf-8")


# ---------------------------------------------------------------- 4. 图片
def _font(path, size):
    from PIL import ImageFont
    return ImageFont.truetype(path, size)


def draw_table_png(path: Path, title: str, subtitle: str,
                   headers: list[str], rows: list[list[str]], note: str = ""):
    from PIL import Image, ImageDraw

    W, pad = 1080, 44
    title_h, sub_h, head_h, row_h, note_h = 96, 56, 62, 62, 110
    H = title_h + sub_h + head_h + row_h * len(rows) + note_h + 30
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    f_title = _font(FONT_BOLD, 42)
    f_sub = _font(FONT_REG, 27)
    f_head = _font(FONT_BOLD, 30)
    f_cell = _font(FONT_REG, 28)
    f_note = _font(FONT_REG, 27)

    d.rectangle([0, 0, W, title_h], fill=(31, 61, 110))
    d.text((W / 2, title_h / 2), title, font=f_title, fill="white", anchor="mm")
    d.text((pad, title_h + 10), subtitle, font=f_sub, fill=(60, 70, 90))

    x0, y0 = pad, title_h + sub_h
    cw = (W - 2 * pad) / len(headers)
    d.rectangle([x0, y0, W - pad, y0 + head_h], fill=(224, 234, 250))
    for i, h in enumerate(headers):
        d.text((x0 + cw * i + 12, y0 + head_h / 2), h,
               font=f_head, fill=(20, 40, 80), anchor="lm")
    for r, row in enumerate(rows):
        y = y0 + head_h + r * row_h
        if r % 2 == 1:
            d.rectangle([x0, y, W - pad, y + row_h], fill=(248, 250, 253))
        for i, v in enumerate(row):
            d.text((x0 + cw * i + 12, y + row_h / 2), v,
                   font=f_cell, fill=(25, 30, 40), anchor="lm")
    bottom = y0 + head_h + row_h * len(rows)
    for i in range(len(headers) + 1):
        x = x0 + cw * i
        d.line([(x, y0), (x, bottom)], fill=(170, 182, 204), width=2)
    for k in range(len(rows) + 2):
        y = y0 + head_h * min(k, 1) + (row_h * max(0, k - 1) if k > 0 else 0)
        if k == 0:
            y = y0
        elif k == 1:
            y = y0 + head_h
        else:
            y = y0 + head_h + (k - 1) * row_h
        d.line([(x0, y), (W - pad, y)], fill=(170, 182, 204), width=2)
    if note:
        d.text((pad, bottom + 34), note, font=f_note, fill=(150, 40, 40))
    img.save(str(path), "PNG", dpi=(150, 150))


def draw_poster_png(path: Path, band: str, lines: list[str], footnote: str = ""):
    from PIL import Image, ImageDraw

    W, band_h, line_h = 1000, 110, 92
    H = band_h + line_h * len(lines) + 120
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, band_h], fill=(176, 36, 42))
    d.text((W / 2, band_h / 2), band, font=_font(FONT_BOLD, 50),
           fill="white", anchor="mm")
    for i, ln in enumerate(lines):
        size = 42 if len(ln) <= 18 else 36
        d.text((W / 2, band_h + 30 + i * line_h), ln,
               font=_font(FONT_REG, size), fill=(25, 28, 35), anchor="ma")
    if footnote:
        d.text((W / 2, H - 55), footnote, font=_font(FONT_REG, 26),
               fill=(120, 40, 40), anchor="mm")
    img.save(str(path), "PNG", dpi=(150, 150))


def make_images():
    draw_table_png(
        IMG / "志愿者入选名单_含张大炜.png",
        "校园迎新志愿服务入选名单",
        "【2027届】信息青年志愿者群 · 12月12日（周六）活动",
        ["姓名", "班级", "岗位", "集合时间"],
        [
            ["张大炜", "Z25计算机2班", "签到引导", "8:20"],
            ["李思远", "Z25计算机1班", "物资分发", "8:20"],
            ["王雨桐", "Z25软件1班", "路线指引", "8:50"],
            ["陈嘉宁", "Z25计算机2班", "签到引导", "8:20"],
            ["赵一鸣", "Z25信工3班", "秩序维护", "8:50"],
            ["孙晓彤", "Z25数电1班", "摄影记录", "8:50"],
            ["周浩然", "Z25计算机1班", "物资分发", "8:20"],
        ],
        "请以上同学 12月12日 上午8:20 在图书馆南门集合，务必准时到场。")

    draw_table_png(
        IMG / "期末机房值日表_不含本人.png",
        "期末机房值日安排表",
        "信息工程学院 · 2026年12月",
        ["姓名", "班级", "日期", "时段"],
        [
            ["刘泽宇", "Z25计算机1班", "12月14日", "14:00-17:00"],
            ["何欣怡", "Z25计算机3班", "12月15日", "14:00-17:00"],
            ["吴俊杰", "Z25软件1班", "12月16日", "9:00-12:00"],
            ["郑文博", "Z25信工2班", "12月17日", "14:00-17:00"],
            ["黄子涵", "Z25数电2班", "12月18日", "9:00-12:00"],
        ],
        "请值日同学按时到机房A301签到，不得无故缺席。")

    draw_poster_png(
        IMG / "班会通知海报.png",
        "班会通知",
        [
            "Z25计算机2班 全体同学：",
            "请于12月9日（周三）下午14:30",
            "到信息工程学院 A305 教室",
            "参加期末考核动员班会",
            "地点：A305  务必准时到场",
            "请相互转告，不得缺席",
        ],
        "信息工程学院 · 12月6日发布")

    draw_table_png(
        IMG / "期末考试安排表.png",
        "期末考试安排表",
        "信息工程学院 · 2026-2027 学年第一学期",
        ["课程", "日期", "时间", "地点"],
        [
            ["数据挖掘", "12月18日", "上午9:00", "教三201"],
            ["大数据技术", "12月20日", "下午14:30", "教三305"],
            ["计算机网络", "12月23日", "上午9:00", "教三201"],
            ["数据库原理", "12月25日", "下午14:30", "教三402"],
        ],
        "请携带学生证提前15分钟到场，务必按时参加考试。")


# ---------------------------------------------------------------- 5. 自检
def self_check() -> list[str]:
    out: list[str] = []
    out.append("LocalDigest 模拟数据 · 发出前自检结果")
    out.append("=" * 68)
    out.append("复用项目自身函数：attachment.extract_text / ocr.image_to_text /")
    out.append("llm.rules.looks_notifiable / media.name_list.*（不依赖 LLM 后端）")
    out.append("")

    from localdigest.media.attachment import extract_text

    out.append("【附件抽取】")
    for p in sorted(ATT.iterdir()):
        try:
            t = extract_text(p)
            ok = bool(t.strip())
            out.append(f"  {'OK  ' if ok else 'FAIL'} {p.name:28s} 抽取 {len(t):4d} 字 | {t[:70].replace(chr(10), ' / ')}")
        except Exception as e:
            out.append(f"  ERR  {p.name:28s} {type(e).__name__}: {e}")
    out.append("")

    from localdigest.llm.rules import evaluate, looks_notifiable
    from localdigest.media.name_list import looks_like_name_list, match_name_list

    out.append("【图片 OCR（项目自带 RapidOCR）】")
    try:
        from localdigest.media.ocr import image_to_text
        for p in sorted(IMG.glob("*.png")):
            try:
                t = image_to_text(p)
            except Exception as e:
                out.append(f"  ERR  {p.name}: {type(e).__name__}: {e}")
                continue
            out.append(f"  --- {p.name} 识别 {len(t)} 字 ---")
            out.append("      " + t[:180].replace("\n", " / "))
            out.append(f"      名单? {looks_like_name_list(t)} | 可判为通知? {looks_notifiable(t)}")
            if looks_like_name_list(t):
                # 真实链路里 enrich 会把 OCR 文本放在 "[名单/图片文字识别]" 标记后；
                # 这里显式传 ocr_text，等价于富化后的 msg.text 走 _ocr_text 的结果。
                r = match_name_list("[名单/图片文字识别]\n" + t, IDENTITY)
                out.append(f"      名单比对: {r['name_list_result']} | {r['name_list_summary']}")
                out.append(f"      命中证据: {r['name_list_matches']}")
    except Exception as e:
        out.append(f"  OCR 依赖不可用：{type(e).__name__}: {e}")
    out.append("")

    out.append("【文本通知规则层】")
    for name, s, note in [
        ("T1 班会", "【会议通知】请 Z25 计算机 2 班全体同学于 12 月 9 日（周三）下午 14:30 在信息工程学院 A305 参加期末考核动员班会，务必准时到场，请相互转告。", "应进 LLM 判定 → 待办"),
        ("T6 短通知", "周六开会", "仅验证规则层不误杀(drop=False)；无绝对日期，兜底/LLM 可能不产待办"),
        ("C1 纯应答", "收到", "应被 drop"),
        ("C2 纯链接", "https://example.com/notice/2026", "应被 drop"),
        ("C3 模糊讨论", "要么再开一节课，要么就看看学院怎么安排吧", "looks_notifiable 会 True，但规则层前置 drop=True（不送 LLM）"),
    ]:
        out.append(f"  {name:12s} looks_notifiable={str(looks_notifiable(s)):5s}  "
                   f"evaluate.drop={str(evaluate(s).drop):5s}  # {note}")
    out.append("")
    out.append("【语音稿】不自检（音频由 QQ/微信客户端录制，见 02_语音稿.txt 的平台前提）")
    return out


def main():
    (ROOT / "01_文本通知.txt").write_text(TEXT_NOTICE, encoding="utf-8")
    (ROOT / "02_语音稿.txt").write_text(VOICE_SCRIPT, encoding="utf-8")
    make_attachments()
    make_images()
    print("生成完成：")
    for p in sorted(ROOT.rglob("*")):
        if p.is_file() and p.name != Path(__file__).name:
            print("  ", p.relative_to(ROOT), p.stat().st_size, "bytes")
    print("\n开始自检（OCR 首次加载模型可能需要十几秒）...\n")
    lines = self_check()
    (ROOT / "自检结果.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
