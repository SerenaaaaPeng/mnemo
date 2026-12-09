"""文档解析：PDF / TXT / Markdown 转纯文本。"""

from io import BytesIO

SUPPORTED = {".pdf", ".txt", ".md", ".markdown"}


def _suffix(filename: str) -> str:
    name = filename.lower()
    for ext in SUPPORTED:
        if name.endswith(ext):
            return ext
    return ""


def _load_pdf(data: bytes) -> str:
    """PyMuPDF 优先（快、容错好），失败再退回 pypdf。"""
    problems: list[str] = []

    try:
        import pymupdf

        doc = pymupdf.open(stream=data, filetype="pdf")
        text = "\n".join(page.get_text() for page in doc)
        if text.strip():
            return text
        problems.append("PyMuPDF 未提取到文字")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"PyMuPDF: {type(exc).__name__}")

    try:
        from pypdf import PdfReader

        reader = PdfReader(BytesIO(data))
        pages = []
        for page in reader.pages:
            try:
                pages.append(page.extract_text() or "")
            except Exception:  # noqa: BLE001 - 单页解析失败不该拖垮整篇
                pages.append("")
        text = "\n".join(pages)
        if text.strip():
            return text
        problems.append("pypdf 未提取到文字")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"pypdf: {type(exc).__name__}")

    raise ValueError(
        "PDF 解析失败或没有可提取的文字（可能是扫描版，需要 OCR）：" + "；".join(problems)
    )


def load_document(filename: str, data: bytes) -> str:
    suffix = _suffix(filename)
    if not suffix:
        raise ValueError(f"不支持的文件类型：{filename}（支持 PDF / TXT / Markdown）")

    if suffix == ".pdf":
        text = _load_pdf(data)
    else:
        text = data.decode("utf-8", errors="replace")

    text = text.strip()
    if not text:
        raise ValueError("文档没有可提取的文字（可能是扫描版 PDF）")
    return text
