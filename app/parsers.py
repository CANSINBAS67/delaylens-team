"""Text extraction from project documentation (PDF, DOCX, XLSX, EML, MSG, TXT, CSV)."""
import os
import re

SUPPORTED_EXT = {".pdf", ".docx", ".xlsx", ".xlsm", ".eml", ".msg", ".txt", ".csv", ".md"}


def detect_type(filename: str) -> str:
    return os.path.splitext(filename)[1].lower()


def parse_file(path: str, filename: str):
    """Returns dict: text, pages, warning."""
    ext = detect_type(filename)
    if ext == ".pdf":
        return _parse_pdf(path)
    if ext == ".docx":
        return _parse_docx(path)
    if ext in (".xlsx", ".xlsm"):
        return _parse_xlsx(path)
    if ext == ".eml":
        return _parse_eml(path)
    if ext == ".msg":
        return _parse_msg(path)
    if ext in (".txt", ".csv", ".md"):
        return _parse_text(path)
    raise ValueError(f"Unsupported file type: {ext}")


def _clean(text: str) -> str:
    text = re.sub(r"[ \t]+", " ", text or "")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _parse_pdf(path):
    from pypdf import PdfReader
    reader = PdfReader(path)
    parts, empty_pages = [], 0
    for i, page in enumerate(reader.pages):
        try:
            t = page.extract_text() or ""
        except Exception:
            t = ""
        if not t.strip():
            empty_pages += 1
        parts.append(f"[Page {i + 1}]\n{t}")
    text = _clean("\n\n".join(parts))
    warning = ""
    n = len(reader.pages)
    if n and empty_pages / n > 0.6:
        warning = ("Little or no extractable text — document appears to be a scanned image. "
                   "Run OCR (e.g. Adobe Acrobat / ocrmypdf) and re-upload for best results.")
    return {"text": text, "pages": n, "warning": warning}


def _parse_docx(path):
    import docx
    d = docx.Document(path)
    parts = [p.text for p in d.paragraphs if p.text.strip()]
    for table in d.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return {"text": _clean("\n".join(parts)), "pages": 0, "warning": ""}


def _parse_xlsx(path):
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    parts = []
    for ws in wb.worksheets:
        parts.append(f"[Sheet: {ws.title}]")
        for row in ws.iter_rows(values_only=True):
            cells = ["" if v is None else str(v) for v in row]
            if any(c.strip() for c in cells):
                parts.append(" | ".join(cells).rstrip(" |"))
    wb.close()
    return {"text": _clean("\n".join(parts)), "pages": 0, "warning": ""}


def _parse_eml(path):
    import email
    from email import policy
    with open(path, "rb") as f:
        msg = email.message_from_binary_file(f, policy=policy.default)
    header = "\n".join(
        f"{k}: {msg.get(k, '')}" for k in ("From", "To", "Cc", "Date", "Subject") if msg.get(k))
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                try:
                    body += part.get_content()
                except Exception:
                    pass
        if not body.strip():
            for part in msg.walk():
                if part.get_content_type() == "text/html":
                    try:
                        body += _strip_html(part.get_content())
                    except Exception:
                        pass
    else:
        try:
            body = msg.get_content()
            if msg.get_content_type() == "text/html":
                body = _strip_html(body)
        except Exception:
            body = ""
    atts = [p.get_filename() for p in msg.walk() if p.get_filename()]
    if atts:
        body += "\n\n[Attachments: " + ", ".join(atts) + "]"
    return {"text": _clean(header + "\n\n" + body), "pages": 0, "warning": ""}


def _parse_msg(path):
    import extract_msg
    m = extract_msg.Message(path)
    header = "\n".join(filter(None, [
        f"From: {m.sender}" if m.sender else "",
        f"To: {m.to}" if m.to else "",
        f"Cc: {m.cc}" if m.cc else "",
        f"Date: {m.date}" if m.date else "",
        f"Subject: {m.subject}" if m.subject else "",
    ]))
    body = m.body or ""
    atts = [a.longFilename or a.shortFilename for a in m.attachments if (a.longFilename or a.shortFilename)]
    if atts:
        body += "\n\n[Attachments: " + ", ".join(atts) + "]"
    m.close()
    return {"text": _clean(header + "\n\n" + body), "pages": 0, "warning": ""}


def _parse_text(path):
    for enc in ("utf-8", "latin-1"):
        try:
            with open(path, encoding=enc) as f:
                return {"text": _clean(f.read()), "pages": 0, "warning": ""}
        except UnicodeDecodeError:
            continue
    return {"text": "", "pages": 0, "warning": "Could not decode text file."}


def _strip_html(html):
    html = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    html = re.sub(r"<br\s*/?>|</p>|</div>|</tr>", "\n", html, flags=re.I)
    html = re.sub(r"<[^>]+>", " ", html)
    import html as h
    return h.unescape(html)
