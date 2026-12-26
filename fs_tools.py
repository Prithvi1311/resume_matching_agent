"""fs_tools.py - file system tools (Milestone 1).

read_file, list_files, write_file and search_in_file keep the signatures from Milestone 1.
Errors come back as {"success": False, "error": "..."} instead of raising.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

SUPPORTED = {".pdf", ".docx", ".txt", ".md"}


def _extract_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader
        return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)
    if ext == ".docx":
        from docx import Document
        doc = Document(str(path))
        parts = [("- " if p.style is not None and "List" in p.style.name else "") + p.text for p in doc.paragraphs]
        parts += [" | ".join(c.text.strip() for c in row.cells) for t in doc.tables for row in t.rows]
        return "\n".join(parts)
    return path.read_text(encoding="utf-8", errors="replace")


def read_file(filepath: str) -> dict:
    """Read a PDF, DOCX, TXT or MD file and return its text and metadata."""
    path = Path(filepath)
    if not path.is_file():
        return {"success": False, "error": f"File not found: {filepath}"}
    if path.suffix.lower() not in SUPPORTED:
        return {"success": False, "error": f"Unsupported file type: {path.suffix}"}
    try:
        text = _extract_text(path).strip()
    except Exception as e:  # a corrupt file must not stop the whole run
        return {"success": False, "error": f"Could not read {path.name}: {e}"}
    if not text:
        return {"success": False, "error": f"No text found in {path.name} (is it a scanned image?)"}
    return {"success": True, "content": text,
            "metadata": {"name": path.name, "path": str(path), "size_bytes": path.stat().st_size, "words": len(text.split())}}


def list_files(directory: str, extension: str | None = None) -> list:
    """List files in a directory, optionally filtered by extension such as '.pdf'."""
    folder = Path(directory)
    if not folder.is_dir():
        return [{"success": False, "error": f"Directory not found: {directory}"}]
    ext = f".{extension.lower().lstrip('.')}" if extension else None
    return [{"name": p.name, "path": str(p), "size_bytes": p.stat().st_size,
             "modified": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")}
            for p in sorted(folder.iterdir()) if p.is_file() and (ext is None or p.suffix.lower() == ext)]


def write_file(filepath: str, content: str) -> dict:
    """Write text to a file, creating folders when needed."""
    try:
        path = Path(filepath)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return {"success": True, "path": str(path), "size_bytes": path.stat().st_size}
    except OSError as e:
        return {"success": False, "error": str(e)}


def search_in_file(filepath: str, keyword: str, context: int = 60) -> dict:
    """Case-insensitive whole-word search. Returns each match with the text around it."""
    if not keyword.strip():
        return {"success": False, "error": "The keyword is empty"}
    doc = read_file(filepath)
    if not doc["success"]:
        return doc
    text = re.sub(r"\s+", " ", doc["content"])
    rx = re.compile(r"(?<!\w)" + re.escape(keyword.strip()) + r"(?!\w)", re.I)
    matches = []
    for m in rx.finditer(text):
        a, b = max(0, m.start() - context), min(len(text), m.end() + context)
        before, after = text[a:m.start()], text[m.end():b]            # drop half words at both ends
        before = before.split(" ", 1)[-1] if a and " " in before else before
        after = after.rsplit(" ", 1)[0] if b < len(text) and " " in after else after
        matches.append((before + m.group() + after).strip())
    return {"success": True, "file": Path(filepath).name, "keyword": keyword, "count": len(matches), "matches": matches[:5]}
