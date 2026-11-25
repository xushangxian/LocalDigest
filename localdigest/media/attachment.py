"""附件解析 + 本地 LLM 摘要。

按扩展名用本地解析库抽取文本，再复用现有 LLM 后端做「通知要点」摘要，
把摘要文本塞进 msg.text 供下游判定。全部本地，原文不出本机。

- 解析库（pypdf/pdfplumber/python-docx/openpyxl）按需导入，缺哪个报哪个；
- 抽取文本截断到 MAX_CHARS，避免长文档把 LLM 撑爆；
- 摘要调用失败抛异常，由 enrich 统一降级。
"""
from __future__ import annotations

from pathlib import Path

MAX_CHARS = 6000

_SUMMARY_PROMPT = """下面是一个聊天附件里抽取的文本。请用中文提炼其中与「通知/待办」相关的要点，
重点保留：事项、时间、地点、参与对象、需要做什么。若没有明确通知内容，输出“无通知要点”。
只输出要点本身，不要解释。

----
{snippet}
----
要点："""


def extract_text(path: str | Path) -> str:
    """按扩展名抽取文件文本。失败/不支持抛异常。"""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    ext = path.suffix.lower()
    if ext == ".pdf":
        return _from_pdf(path)
    if ext in (".docx",):
        return _from_docx(path)
    if ext in (".xlsx", ".xlsm"):
        return _from_xlsx(path)
    if ext in (".txt", ".md", ".csv", ".log"):
        return path.read_text(encoding="utf-8", errors="replace")[:MAX_CHARS]
    raise ValueError(f"暂不支持的附件格式：{ext}")


def _from_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader  # noqa: PLC0415
    except ImportError:
        from PyPDF2 import PdfReader  # noqa: PLC0415
    reader = PdfReader(str(path))
    parts: list[str] = []
    for page in reader.pages:
        parts.append(page.extract_text() or "")
        if sum(len(p) for p in parts) >= MAX_CHARS:
            break
    return "\n".join(parts)[:MAX_CHARS]


def _from_docx(path: Path) -> str:
    from docx import Document  # noqa: PLC0415
    doc = Document(str(path))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    # 表格内容也抽出来（通知常在表格里）
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts)[:MAX_CHARS]


def _from_xlsx(path: Path) -> str:
    from openpyxl import load_workbook  # noqa: PLC0415
    wb = load_workbook(str(path), read_only=True, data_only=True)
    parts: list[str] = []
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            vals = [str(v) for v in row if v is not None]
            if vals:
                parts.append(" | ".join(vals))
            if sum(len(p) for p in parts) >= MAX_CHARS:
                break
        if sum(len(p) for p in parts) >= MAX_CHARS:
            break
    wb.close()
    return "\n".join(parts)[:MAX_CHARS]


def file_to_summary(path: str | Path, backend=None, llm_cfg: dict | None = None) -> str:
    """抽取 + LLM 摘要。backend/llm_cfg 便于测试注入 fake。"""
    text = extract_text(path)
    if not text.strip():
        raise ValueError("附件无可抽取文本")
    if backend is None:
        from localdigest.llm.backends import build_backend  # noqa: PLC0415
        cfg = llm_cfg or {}
        backend = build_backend(
            kind=cfg.get("backend", ""),
            ollama_endpoint=cfg.get("ollama_endpoint", ""),
            ollama_model=cfg.get("ollama_model", ""),
            openai_endpoint=cfg.get("openai_endpoint", ""),
            openai_model=cfg.get("openai_model", ""),
            openai_api_key=cfg.get("openai_api_key", ""),
        )
    prompt = _SUMMARY_PROMPT.format(snippet=text)
    summary = (backend.complete(prompt) or "").strip()
    if not summary or "无通知要点" in summary:
        raise ValueError("附件摘要无通知要点")
    return summary


def available_exts() -> set[str]:
    return {".pdf", ".docx", ".xlsx", ".xlsm", ".txt", ".md", ".csv", ".log"}
