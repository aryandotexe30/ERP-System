from __future__ import annotations

import html
import io
import re
import zipfile

MAX_TEXT = 200_000
MAX_UNPACKED = 20 * 1024 * 1024
_PARTS = re.compile(r"^(word/(document|header\d*|footer\d*)|xl/sharedStrings|xl/worksheets/sheet\d+|ppt/slides/slide\d+)\.xml$")


def readable_text(data: bytes, filename: str, content_type: str) -> str:
    """Words inside a file, for search. Empty when the format can't be read, such as a scan."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    try:
        if ext in ("txt", "csv", "tsv", "md", "json", "xml", "log") or content_type.startswith("text/"):
            found = data.decode("utf-8", errors="replace")
        elif ext in ("docx", "xlsx", "pptx"):
            found = _office(data)
        elif ext == "pdf":
            found = _pdf(data)
        else:
            return ""
    except Exception:  # a damaged file is still worth keeping, only its words are lost
        return ""
    return re.sub(r"\s+", " ", found.replace("\x00", " ")).strip()[:MAX_TEXT]


def _office(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as pack:
        parts = [i for i in pack.infolist() if _PARTS.match(i.filename)]
        if sum(i.file_size for i in parts) > MAX_UNPACKED:
            return ""
        return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", pack.read(i).decode("utf-8", errors="replace"))) for i in parts)


def _pdf(data: bytes) -> str:
    """Needs the optional pypdf package. Without it a PDF is found by its title, tags and file name."""
    from pypdf import PdfReader  # type: ignore

    return " ".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages[:50])
