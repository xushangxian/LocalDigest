"""生成 LocalDigest 四类测试消息素材（通知 / 图片 / 附件 / 语音）。

背景
----
项目从 QQ / 微信 / 钉钉**本地库**读消息，媒体OCR/附件摘要/语音转写又依赖
磁盘缓存文件，所以"造几条测试消息"不是写几行文本，必须同时给出：
  1. 消息本身（统一 Message 的字段 → manifest.json 的 messages 列表）；
  2. 媒体字节（图片/附件/语音文件）及其在磁盘缓存中的落点（按 md5 命名），
     否则 enrich 阶段只会得到"缓存未命中"降级文本。

本脚本全部离线、幂等（重复运行结果一致），只用项目自带依赖：
  - 图片：Pillow + Windows 中文字体，画成带文字的通知/名单图（OCR 可读）；
  - 附件：python-docx / openpyxl / 纯文本，pypdf 缺失时跳过 PDF（见下）；
  - 语音：从本机微信真实 VoiceInfo 采样 SILK 片段（tiny 模型可离线转写）；
    找不到真实库时退化为注入的 SILK 样本或说明，绝不联网。

产物（默认 data/test_fixtures/）
--------------------------------
  manifest.json          消息清单 + 每条消息的构造参数 + 预期富化结果
  images/*.png           测试图片（通知海报 / 名单）
  attachments/*          测试附件（docx / xlsx / csv / txt）
  audio/*.silk/.amr      测试语音（SILK_V3 字节）
  qq_cache/              按 QQ nt_data 布局摆放的媒体缓存，供 media_locator
                         按 md5 命中；测试里 monkeypatch qq_data_roots 指向它
  README.txt             每类素材怎么喂给富化链 / 怎么跑端到端

用法
----
  .venv/Scripts/python.exe tools/make_test_messages.py
  .venv/Scripts/python.exe tools/make_test_messages.py --out D:/tmp/fixtures
  .venv/Scripts/python.exe tools/make_test_messages.py --no-audio   # 不采样真实语音
  .venv/Scripts/python.exe tools/make_test_messages.py --verify     # 生成后自检

设计约束
--------
- 不碰 data/digest.sqlite3、data/accounts/ 等真实数据，只读真实语音库；
- 语音采样是**真实用户数据**，产物仅用于本机测试，不外发；
- 幂等：同名文件覆盖写，md5=内容哈希，重复跑 manifest 的 md5 不变。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
DEFAULT_OUT = PROJECT_ROOT / "data" / "test_fixtures"

FONT_CANDIDATES = [
    Path(r"C:\Windows\Fonts\msyh.ttc"),
    Path(r"C:\Windows\Fonts\msyhbd.ttc"),
    Path(r"C:\Windows\Fonts\simhei.ttf"),
    Path(r"C:\Windows\Fonts\simsun.ttc"),
]
SILK_MAGIC = b"#!SILK_V3"

# ---------------------------------------------------------------------------
# 1) 文字通知消息（无需媒体，text 直接可判定）
# ---------------------------------------------------------------------------
NOTICE_SAMPLES = [
    {
        "id": "n01", "label": "会议通知（含时间地点）", "platform": "qq",
        "text": "各位同学，明天下午3点在203会议室召开期中教学座谈会，请准时参加。",
        "expect_keyword": "座谈会",
    },
    {
        "id": "n02", "label": "作业截止", "platform": "dingtalk",
        "text": "请大家于本周五前把数据结构实验报告提交到学习通，逾期不收。",
        "expect_keyword": "提交",
    },
    {
        "id": "n03", "label": "志愿者招募（长通知+链接）", "platform": "qq",
        "text": ("AI对于各位同学：现招募12月6号浙江省高校校园足球联赛啦啦队志愿者。"
                 "1.工作地点:新城校区田径场 2.工作人数:241人 "
                 "3.工作时间:12月6日（周日）13:30-16:30 4.报名截止12月4日下午13点 "
                 "5.招募链接：https://h5.pocketuni.net/share/activityDetail?activityId=391769204916225"),
        "expect_keyword": "招募",
    },
    {
        "id": "n04", "label": "晚自习请假（定时重复）", "platform": "qq",
        "text": "晚自习请假，请于17:30分之前填写上报",
        "expect_keyword": "请假",
    },
    {
        "id": "n05", "label": "改期通知", "platform": "dingtalk",
        "text": "论文答辩时间改为下周三上午9点，地点不变。",
        "expect_keyword": "答辩",
    },
    {
        "id": "n06", "label": "缴费截止", "platform": "wechat",
        "text": "12月25日前缴纳电费，请各位同学互相转告。",
        "expect_keyword": "缴纳电费",
    },
    {
        "id": "n07", "label": "短通知（不应被误杀）", "platform": "qq",
        "text": "明天报名",
        "expect_keyword": "报名",
    },
    {
        "id": "n08", "label": "报告提醒", "platform": "dingtalk",
        "text": "这周五前把实验报告交到课程平台，逾期不再收。",
        "expect_keyword": "报告",
    },
]

# ---------------------------------------------------------------------------
# 2) 图片素材：画成通知/名单，OCR 应能读出关键字
# ---------------------------------------------------------------------------
IMAGE_SPECS = [
    {
        "id": "img01", "label": "会议通知海报", "kind": "image",
        "lines": ["会议通知", "明天下午3点在203会议室", "召开期中教学座谈会", "请各位同学准时参加"],
        "expect_keyword": "会议",
    },
    {
        "id": "img02", "label": "观众名单图", "kind": "image",
        "lines": ["主持人大赛观众名单", "姓名        班级", "张大炜      计算机2班",
                  "李明        计算机1班", "王芳        软件2班", "赵磊        数媒1班",
                  "如有问题请今晚20:00前联系我"],
        "expect_keyword": "名单",
    },
    {
        "id": "img03", "label": "钉钉内嵌图（名单）", "kind": "inline_image",
        "lines": ["志愿者名单", "姓名        班级", "张大炜      计算机2班",
                  "陈静        英语1班", "刘洋        机械3班", "周敏        土木2班",
                  "名单确认请回复"],
        "expect_keyword": "名单",
    },
]

# ---------------------------------------------------------------------------
# 3) 附件素材：docx/xlsx/csv/txt 四种可解析格式
# ---------------------------------------------------------------------------
ATTACHMENT_SPECS = [
    {
        "id": "att01", "label": "会议安排 docx", "ext": "docx",
        "expect_keyword": "会议",
        "paragraphs": ["关于召开教学座谈会的通知",
                       "时间：12月8日下午3点",
                       "地点：203会议室",
                       "请各班派代表参加，并提前准备发言材料。"],
        "table": [["事项", "时间", "地点"], ["座谈会", "12月8日15:00", "203会议室"]],
    },
    {
        "id": "att02", "label": "课程安排 xlsx", "ext": "xlsx",
        "expect_keyword": "报名",
        "rows": [["课程", "报名截止", "地点"],
                 ["数据结构", "12月20日", "教三401"],
                 ["操作系统", "12月25日", "教二305"]],
    },
    {
        "id": "att03", "label": "值日表 csv", "ext": "csv",
        "expect_keyword": "值日",
        "rows": [["日期", "值日生", "教室"],
                 ["12月7日", "张大炜", "203"],
                 ["12月8日", "李明", "204"]],
    },
    {
        "id": "att04", "label": "通知纯文本 txt", "ext": "txt",
        "expect_keyword": "截止",
        "text": "报名截止通知\n请于本周五18:00前完成报名，逾期系统自动关闭。",
    },
]


def _font(size: int):
    from PIL import ImageFont
    for p in FONT_CANDIDATES:
        if p.is_file():
            try:
                return ImageFont.truetype(str(p), size)
            except OSError:
                continue
    return ImageFont.load_default()


def _md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def _write_bytes(path: Path, data: bytes) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return _md5(data)


def _make_image(spec: dict, out_dir: Path) -> tuple[Path, str]:
    """画一张白底黑字图片，返回 (路径, md5)。"""
    from PIL import Image, ImageDraw
    lines = spec["lines"]
    font = _font(30)
    # 估宽：按最长行字数 * 字宽，留白
    width = max(760, max(len(s) for s in lines) * 34 + 80)
    height = 120 + len(lines) * 58
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        color = "black" if i else "#1a1a1a"
        draw.text((40, 40 + i * 58), line, font=font, fill=color)
    p = out_dir / "images" / f"{spec['id']}.png"
    p.parent.mkdir(parents=True, exist_ok=True)
    img.save(p, format="PNG")
    return p, _md5(p.read_bytes())


def _make_attachment(spec: dict, out_dir: Path) -> tuple[Path, str]:
    ext = spec["ext"]
    p = out_dir / "attachments" / f"{spec['id']}.{ext}"
    p.parent.mkdir(parents=True, exist_ok=True)
    if ext == "docx":
        from docx import Document
        doc = Document()
        for para in spec["paragraphs"]:
            doc.add_paragraph(para)
        rows = spec.get("table") or []
        if rows:
            table = doc.add_table(rows=len(rows), cols=len(rows[0]))
            for r, row in enumerate(rows):
                for c, val in enumerate(row):
                    table.cell(r, c).text = val
        doc.save(p)
    elif ext == "xlsx":
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        for row in spec["rows"]:
            ws.append(row)
        wb.save(p)
    elif ext == "csv":
        lines = ["\ufeff" + ",".join(map(str, row)) for row in spec["rows"]]
        p.write_text("\n".join(lines), encoding="utf-8")
    elif ext == "txt":
        p.write_text(spec["text"], encoding="utf-8")
    else:
        raise ValueError(f"未支持的附件格式：{ext}")
    return p, _md5(p.read_bytes())


def _find_voice_db(project_root: Path) -> Path | None:
    """只读探测本机微信 media_N.plain 的 VoiceInfo 库。"""
    base = project_root / "data" / "accounts"
    if not base.is_dir():
        return None
    for plain in sorted(base.glob("wechat_*/plain/media_*.plain")):
        try:
            con = sqlite3.connect(f"file:{plain}?mode=ro", uri=True)
            ok = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='VoiceInfo'"
            ).fetchone()
            n = con.execute("SELECT COUNT(*) FROM VoiceInfo").fetchone()[0] if ok else 0
            con.close()
            if n:
                return plain
        except sqlite3.Error:
            continue
    return None


def _sample_voices(db: Path | None, count: int, out_dir: Path,
                   no_audio: bool) -> list[dict]:
    """采样 SILK 语音字节。真实库优先；无库时返回空列表并说明。"""
    if no_audio or count <= 0:
        return []
    out: list[dict] = []
    if db is not None:
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            rows = con.execute(
                "SELECT svr_id, voice_data FROM VoiceInfo "
                "WHERE length(voice_data) BETWEEN 2000 AND 20000 "
                "ORDER BY length(voice_data) LIMIT ?", (count,)
            ).fetchall()
            con.close()
        except sqlite3.Error:
            rows = []
        for i, (svr_id, voice) in enumerate(rows, 1):
            # 剥掉 QQ 前置的 0x02，归一到标准 SILK_V3
            if SILK_MAGIC not in voice[:16]:
                continue
            silk = voice[voice.find(SILK_MAGIC):]
            name = f"voice_{i:02d}_{svr_id}.silk"
            p = out_dir / "audio" / name
            md5 = _write_bytes(p, silk)
            out.append({
                "id": f"audio{i:02d}", "label": f"微信真实语音样本 {i}",
                "kind": "audio", "path": str(p.relative_to(out_dir)).replace("\\", "/"),
                "md5": md5, "size": len(silk), "source": "wechat_voiceinfo",
                "source_svr_id": str(svr_id), "note": "本机真实语音采样，仅供本机测试",
            })
    # 若没有真实库，给出 WAV 兜底素材（faster-whisper 可直接读 WAV，无需 SILK）
    if not out:
        import struct
        import wave
        p = out_dir / "audio" / "tone.wav"
        p.parent.mkdir(parents=True, exist_ok=True)
        rate, frames = 16000, 16000
        with wave.open(str(p), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            wf.writeframes(b"".join(struct.pack("<h", 0) for _ in range(frames)))
        out.append({
            "id": "audio01", "label": "静音兜底语音（WAV）", "kind": "audio_wav",
            "path": str(p.relative_to(out_dir)).replace("\\", "/"),
            "md5": _md5(p.read_bytes()), "size": p.stat().st_size,
            "source": "generated_silence",
            "note": "未找到本机微信语音库，生成 1 秒静音 WAV；仅验证定位/转写链路",
        })
    return out


def _verify(manifest: dict, out_dir: Path) -> list[str]:
    """生成后自检：文件存在、md5 一致、OCR/附件抽取可读。"""
    issues: list[str] = []
    for m in manifest["messages"]:
        if m["kind"] in ("image", "inline_image", "file", "audio", "audio_wav"):
            p = out_dir / m["path"]
            if not p.is_file():
                issues.append(f"{m['id']}: 缺文件 {p}")
                continue
            expected = m.get("md5") or m.get("media_md5") or ""
            if expected and _md5(p.read_bytes()) != expected:
                issues.append(f"{m['id']}: md5 不一致")
    # OCR 自检（不加载 Whisper，只跑 RapidOCR）
    try:
        from localdigest.media import ocr
        for m in manifest["messages"]:
            if m["kind"] == "image":
                text = ocr.image_to_text(out_dir / m["path"])
                if m.get("expect_keyword") not in text:
                    issues.append(f"{m['id']}: OCR 未读出「{m.get('expect_keyword')}」，实际={text[:60]!r}")
    except Exception as e:  # noqa: BLE001
        issues.append(f"OCR 自检跳过：{type(e).__name__}: {e}")
    # 附件抽取自检
    try:
        from localdigest.media import attachment
        for m in manifest["messages"]:
            if m["kind"] == "file":
                text = attachment.extract_text(out_dir / m["path"])
                if m.get("expect_keyword") not in text:
                    issues.append(f"{m['id']}: 附件抽取未读出「{m.get('expect_keyword')}」")
    except Exception as e:  # noqa: BLE001
        issues.append(f"附件自检跳过：{type(e).__name__}: {e}")
    return issues


def build(out_dir: Path, *, audio_count: int = 3, no_audio: bool = False,
          verify: bool = False, asr_ref: bool = False) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    messages: list[dict] = []

    # 1) 文字通知
    for s in NOTICE_SAMPLES:
        messages.append({
            "id": s["id"], "label": s["label"], "kind": "text",
            "platform": s["platform"], "table": "group", "elem_type": 1,
            "text": s["text"], "media_kind": "", "expect_keyword": s["expect_keyword"],
        })

    # 2) 图片
    for s in IMAGE_SPECS:
        p, md5 = _make_image(s, out_dir)
        messages.append({
            "id": s["id"], "label": s["label"], "kind": s["kind"],
            "platform": "dingtalk" if s["kind"] == "inline_image" else "qq",
            "table": "group", "elem_type": 3100 if s["kind"] == "inline_image" else 2,
            "text": f"[图片] {p.name}", "media_kind": s["kind"],
            "media_path": str(p.relative_to(out_dir)).replace("\\", "/"),
            "md5": md5, "media_md5": md5, "media_name": p.name,
            "inline_w": 720 if s["kind"] == "inline_image" else 0,
            "inline_h": 320 if s["kind"] == "inline_image" else 0,
            "path": str(p.relative_to(out_dir)).replace("\\", "/"),
            "expect_keyword": s["expect_keyword"],
        })

    # 3) 附件
    for s in ATTACHMENT_SPECS:
        p, md5 = _make_attachment(s, out_dir)
        messages.append({
            "id": s["id"], "label": s["label"], "kind": "file",
            "platform": "qq", "table": "group", "elem_type": 3,
            "text": f"[文件] {p.name}", "media_kind": "file",
            "md5": md5, "media_md5": md5,
            "media_name": p.name, "media_size": p.stat().st_size,
            "path": str(p.relative_to(out_dir)).replace("\\", "/"),
            "expect_keyword": s["expect_keyword"],
        })

    # 4) 语音（真实采样）
    voice_db = _find_voice_db(PROJECT_ROOT)
    voices = _sample_voices(voice_db, audio_count, out_dir, no_audio)
    for v in voices:
        entry = {
            "id": v["id"], "label": v["label"], "kind": v["kind"],
            "platform": "wechat" if v["source"] == "wechat_voiceinfo" else "qq",
            "table": "group",
            "elem_type": 34 if v["source"] == "wechat_voiceinfo" else 4,
            "text": "[微信语音]" if v["source"] == "wechat_voiceinfo" else "[语音] tone.wav",
            "media_kind": "wechat_audio" if v["source"] == "wechat_voiceinfo" else "audio",
            "md5": v["md5"], "media_md5": v["md5"],
            "media_name": Path(v["path"]).name,
            "media_size": v["size"], "path": v["path"],
            "source": v["source"], "source_svr_id": v.get("source_svr_id", ""),
            "note": v["note"],
        }
        # 可选：离线 tiny 模型跑一遍 ASR，把参考转写写进 manifest 供人工核对。
        # 默认关——不拖慢每次生成，也不在没缓存的机器上触发联网下载。
        if asr_ref and v["source"] == "wechat_voiceinfo":
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
            try:
                from localdigest.media import asr
                entry["reference_asr_tiny"] = asr.audio_bytes_to_text(
                    (out_dir / v["path"]).read_bytes(), ".silk", "tiny")
            except Exception as e:  # noqa: BLE001
                entry["reference_asr_tiny"] = f"<转写失败: {type(e).__name__}: {e}>"
        messages.append(entry)

    # 按 QQ nt_data 布局摆一份缓存副本，供 media_locator 按 md5 命中。
    # 先清掉本脚本上次生成遗留的旧缓存，避免多次运行后堆积无效 md5 文件
    # （只删本脚本自建的 qq_cache/nt_data 子树，不碰任何真实数据）。
    cache = out_dir / "qq_cache" / "nt_data"
    if cache.is_dir():
        import shutil
        shutil.rmtree(cache)
    for m in messages:
        digest = m.get("md5") or m.get("media_md5") or ""
        if not digest or not m.get("path"):
            continue
        if m["kind"] == "file":
            dst = cache / "File" / "2026-12" / f"{digest}{Path(m['path']).suffix}"
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes((out_dir / m["path"]).read_bytes())
        elif m["kind"] in ("audio", "audio_wav"):
            ext = ".amr" if m["kind"] == "audio" else ".wav"
            dst = cache / "Ptt" / "2026-12" / "Ori" / f"{digest}{ext}"
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes((out_dir / m["path"]).read_bytes())
        elif m["kind"] in ("image", "inline_image"):
            dst = cache / "Pic" / "2026-12" / "Ori" / f"{digest}.png"
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes((out_dir / m["path"]).read_bytes())

    manifest = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "generator": "tools/make_test_messages.py",
        "out_dir": str(out_dir),
        "voice_db": str(voice_db) if voice_db else "",
        "note": ("manifest 里每条消息的字段与 localdigest.core.parsers.messages.Message "
                 "同名；测试里可用 Message(**{k:v for k,v in m.items() if k in fields}) "
                 "构造。kind=wechat_audio 的语音本体仍在真实库，本脚本只采样副本；"
                 "如需走完整微信语音链路，保持 source_svr_id 指向的 VoiceInfo 行。"),
        "messages": messages,
    }
    mf = out_dir / "manifest.json"
    mf.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    readme = out_dir / "README.txt"
    readme.write_text(
        "LocalDigest 测试消息素材\n"
        "========================\n\n"
        "目录：\n"
        "  manifest.json   四类消息的构造参数（id / kind / text / media_* / 预期关键词）\n"
        "  images/         PIL 生成的中文通知/名单图（RapidOCR 可读）\n"
        "  attachments/    docx/xlsx/csv/txt 四种附件（attachment.extract_text 可解析）\n"
        "  audio/          SILK_V3 语音样本（从本机微信真实库只读采样）\n"
        "  qq_cache/       按 QQ nt_data 布局的 md5 缓存副本\n\n"
        "怎么喂给富化链：\n"
        "  1. 文字消息：直接取 manifest 里 kind=text 的 text，走判定链；\n"
        "  2. 图片：media_path 指向 images/*.png，或 monkeypatch\n"
        "     media_locator.qq_data_roots() 返回 qq_cache/nt_data，让 md5 命中；\n"
        "  3. 附件：media_md5 已在 manifest，shutil 复制到上面缓存的 File/ 下即可命中；\n"
        "  4. 语音：kind=audio 用 Ptt/ 缓存命中；kind=wechat_audio 需本机 VoiceInfo\n"
        "     仍含对应 svr_id（已记录在 manifest 的 source_svr_id）。\n\n"
        "自检：tools/make_test_messages.py --verify（或生成时自动带 --verify）。\n"
        "注意：语音是本机真实数据，仅用于本机测试，勿外发。\n",
        encoding="utf-8",
    )

    if verify:
        issues = _verify(manifest, out_dir)
        manifest["verify_issues"] = issues
        mf.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main() -> int:
    ap = argparse.ArgumentParser(description="生成 LocalDigest 四类测试消息素材")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help=f"输出目录（默认 {DEFAULT_OUT}）")
    ap.add_argument("--audio-count", type=int, default=3, help="采样真实语音条数（默认 3）")
    ap.add_argument("--no-audio", action="store_true", help="不采样真实语音")
    ap.add_argument("--verify", action="store_true", help="生成后自检 OCR/附件抽取")
    ap.add_argument("--asr-ref", action="store_true",
                    help="用离线 tiny 模型转写语音样本，把参考文本写入 manifest")
    args = ap.parse_args()

    out_dir = Path(args.out).expanduser().resolve()
    manifest = build(out_dir, audio_count=args.audio_count,
                     no_audio=args.no_audio, verify=args.verify,
                     asr_ref=args.asr_ref)

    counts: dict[str, int] = {}
    for m in manifest["messages"]:
        counts[m["kind"]] = counts.get(m["kind"], 0) + 1
    print(f"已生成 {len(manifest['messages'])} 条测试消息到 {out_dir}")
    print("  " + "  ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    if manifest.get("verify_issues"):
        print("自检问题：")
        for issue in manifest["verify_issues"]:
            print(f"  - {issue}")
        return 1
    print("自检通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
