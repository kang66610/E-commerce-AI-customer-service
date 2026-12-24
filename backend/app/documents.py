"""Extract plain text from uploaded knowledge documents."""

from io import BytesIO
from pathlib import Path

MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
MAX_DOCUMENT_CHARS = 200_000
SUPPORTED_SUFFIXES = {".txt", ".md", ".pdf", ".docx"}


def _decode(data):
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("文本编码无法识别，请使用 UTF-8 或 GB18030。")


def extract_text(filename, data):
    suffix = Path(filename or "document.txt").suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ValueError("仅支持 TXT、Markdown、PDF、DOCX 文档。")
    if len(data) > MAX_DOCUMENT_BYTES:
        raise ValueError("单个文档不能超过 10 MB。")
    if suffix in {".txt", ".md"}:
        text = _decode(data)
    else:
        try:
            if suffix == ".pdf":
                from pypdf import PdfReader

                reader = PdfReader(BytesIO(data))
                text = "\n".join((page.extract_text() or "") for page in reader.pages)
            else:
                from docx import Document

                document = Document(BytesIO(data))
                text = "\n".join(paragraph.text for paragraph in document.paragraphs)
        except ValueError:
            raise
        except Exception as error:  # broken, truncated, encrypted or non-container files
            raise ValueError("文档无法解析，请确认文件完整、未损坏且未加密。") from error
    text = "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").split("\n")).strip()
    if len(text) < 10:
        raise ValueError("文档内容为空或无法提取文字。")
    return text[:MAX_DOCUMENT_CHARS]
