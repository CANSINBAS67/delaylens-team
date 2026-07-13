"""Document intake connectors: direct upload, SharePoint/OneDrive share links,
AWS S3, plain URLs, and a folder on the server (mapped local/network drive)."""
import base64
import os
import re

import httpx

from . import db, parsers

MAX_FILE_MB = 60
MAX_FILES = 300
GRAPH = "https://graph.microsoft.com/v1.0"


def register_document(project_id: str, filename: str, data: bytes, source: str = "upload") -> dict:
    """Save bytes, parse text, insert document row. Returns result dict."""
    fname = re.sub(r"[^\w.\-() ]", "_", os.path.basename(filename or "file"))
    ext = parsers.detect_type(fname)
    doc_id = db.new_id()
    dest = os.path.join(db.project_upload_dir(project_id), doc_id + "_" + fname)
    with open(dest, "wb") as out:
        out.write(data)
    status, err, chars, pages = "parsed", "", 0, 0
    if len(data) > MAX_FILE_MB * 1024 * 1024:
        status, err = "error", f"File exceeds {MAX_FILE_MB} MB limit"
    elif ext not in parsers.SUPPORTED_EXT:
        status, err = "unsupported", f"Unsupported type {ext}"
    else:
        try:
            res = parsers.parse_file(dest, fname)
            chars, pages = len(res["text"]), res["pages"]
            with open(db.doc_text_path(project_id, doc_id), "w", encoding="utf-8") as tf:
                tf.write(res["text"])
            if res["warning"]:
                err = res["warning"]
            if not res["text"].strip():
                status = "empty"
        except Exception as e:
            status, err = "error", str(e)[:400]
    with db.get_conn() as c:
        c.execute("INSERT INTO documents (id,project_id,filename,filetype,status,char_count,"
                  "pages,source,error,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (doc_id, project_id, fname, ext, status, chars, pages, source, err, db.now()))
    return {"id": doc_id, "filename": fname, "status": status, "error": err}


# ---------------- SharePoint / OneDrive (Microsoft Graph) ----------------
def _share_id(url: str) -> str:
    b = base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
    return "u!" + b


def ingest_sharepoint(project_id: str, share_url: str, access_token: str = ""):
    """Ingest a shared file or folder link. With an access token (Microsoft Graph),
    folders are traversed; without one, a direct-download of the link is attempted."""
    results = []
    if access_token:
        headers = {"Authorization": f"Bearer {access_token}"}
        sid = _share_id(share_url.strip())
        with httpx.Client(timeout=120, follow_redirects=True) as cx:
            r = cx.get(f"{GRAPH}/shares/{sid}/driveItem", headers=headers)
            if r.status_code != 200:
                raise RuntimeError(f"Microsoft Graph error {r.status_code}: {r.text[:300]}")
            item = r.json()
            _graph_walk(cx, headers, item, project_id, results, depth=0)
    else:
        # anonymous single-file share links often allow ?download=1
        url = share_url.strip()
        url += ("&" if "?" in url else "?") + "download=1"
        with httpx.Client(timeout=120, follow_redirects=True) as cx:
            r = cx.get(url)
            if r.status_code != 200 or "text/html" in r.headers.get("content-type", ""):
                raise RuntimeError(
                    "Could not download from this link anonymously. Provide a Microsoft Graph "
                    "access token (see Help in the import panel) or use a direct file link.")
            fname = _filename_from_response(r, share_url)
            results.append(register_document(project_id, fname, r.content, "sharepoint"))
    return results


def _graph_walk(cx, headers, item, project_id, results, depth):
    if len(results) >= MAX_FILES or depth > 4:
        return
    if "file" in item:
        dl = item.get("@microsoft.graph.downloadUrl")
        if dl:
            r = cx.get(dl)
            if r.status_code == 200:
                results.append(register_document(project_id, item.get("name", "file"), r.content, "sharepoint"))
        return
    if "folder" in item:
        url = f"{GRAPH}/drives/{item['parentReference']['driveId']}/items/{item['id']}/children" \
            if item.get("parentReference", {}).get("driveId") else None
        if not url:
            return
        while url and len(results) < MAX_FILES:
            r = cx.get(url, headers=headers)
            if r.status_code != 200:
                return
            data = r.json()
            for child in data.get("value", []):
                _graph_walk(cx, headers, child, project_id, results, depth + 1)
            url = data.get("@odata.nextLink")


def _filename_from_response(r, fallback_url):
    cd = r.headers.get("content-disposition", "")
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", cd)
    if m:
        import urllib.parse
        return urllib.parse.unquote(m.group(1))
    return os.path.basename(fallback_url.split("?")[0]) or "downloaded_file"


# ---------------- AWS S3 ----------------
def ingest_s3(project_id: str, access_key: str, secret_key: str, region: str,
              bucket: str, prefix: str = ""):
    try:
        import boto3
    except ImportError:
        raise RuntimeError("boto3 is not installed on the server (pip install boto3).")
    s3 = boto3.client("s3", aws_access_key_id=access_key.strip(),
                      aws_secret_access_key=secret_key.strip(),
                      region_name=(region.strip() or "us-east-1"))
    results, count = [], 0
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket.strip(), Prefix=prefix.strip()):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            if key.endswith("/") or obj["Size"] == 0:
                continue
            ext = parsers.detect_type(key)
            if ext not in parsers.SUPPORTED_EXT:
                continue
            if obj["Size"] > MAX_FILE_MB * 1024 * 1024:
                continue
            body = s3.get_object(Bucket=bucket.strip(), Key=key)["Body"].read()
            results.append(register_document(project_id, os.path.basename(key), body, "s3"))
            count += 1
            if count >= MAX_FILES:
                return results
    return results


# ---------------- plain URLs ----------------
def ingest_urls(project_id: str, urls: list):
    results = []
    with httpx.Client(timeout=120, follow_redirects=True) as cx:
        for u in urls[:MAX_FILES]:
            u = u.strip()
            if not u:
                continue
            try:
                r = cx.get(u)
                if r.status_code != 200:
                    results.append({"filename": u, "status": "error", "error": f"HTTP {r.status_code}"})
                    continue
                results.append(register_document(project_id, _filename_from_response(r, u), r.content, "url"))
            except Exception as e:
                results.append({"filename": u, "status": "error", "error": str(e)[:200]})
    return results


# ---------------- server folder (mapped drive) ----------------
def ingest_folder(project_id: str, path: str):
    path = os.path.abspath(os.path.expanduser(path.strip()))
    if not os.path.isdir(path):
        raise RuntimeError(f"Folder not found on server: {path}")
    results = []
    for root, _dirs, files in os.walk(path):
        for f in sorted(files):
            if len(results) >= MAX_FILES:
                return results
            if parsers.detect_type(f) not in parsers.SUPPORTED_EXT:
                continue
            full = os.path.join(root, f)
            try:
                if os.path.getsize(full) > MAX_FILE_MB * 1024 * 1024:
                    continue
                with open(full, "rb") as fh:
                    results.append(register_document(project_id, f, fh.read(), "folder"))
            except OSError as e:
                results.append({"filename": f, "status": "error", "error": str(e)[:200]})
    return results
