"""DelayLens Team Edition — FastAPI routes with team authentication."""
import os
import re
import shutil
import urllib.parse

from fastapi import Depends, FastAPI, File, HTTPException, Response as Resp, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import auth, db, exports, parsers, sources
from .ai_providers import ProviderError, test_key
from .extraction import EVENT_TYPES, start_analysis

app = FastAPI(title="DelayLens Team", docs_url=None, redoc_url=None)
db.init_db()

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
COOKIE_SECURE = os.environ.get("DELAYLENS_SECURE_COOKIES", "1") == "1"


# ---------- models ----------
class RegisterIn(BaseModel):
    name: str = ""
    email: str
    password: str
    invite_code: str = ""


class LoginIn(BaseModel):
    email: str
    password: str


class ProjectIn(BaseModel):
    name: str
    description: str = ""


class SettingsIn(BaseModel):
    anthropic_api_key: str | None = None
    gemini_api_key: str | None = None
    default_provider: str | None = None
    claude_model: str | None = None
    gemini_model: str | None = None
    chunk_size: str | None = None


class AnalyzeIn(BaseModel):
    topic: str
    provider: str = "claude"
    model: str = ""


class EventPatch(BaseModel):
    event_date: str | None = None
    title: str | None = None
    description: str | None = None
    event_type: str | None = None
    parties: str | None = None
    source_ref: str | None = None
    relevance: str | None = None
    included: int | None = None
    notes: str | None = None


class SharePointIn(BaseModel):
    share_url: str
    access_token: str = ""


class S3In(BaseModel):
    access_key: str
    secret_key: str
    region: str = "us-east-1"
    bucket: str
    prefix: str = ""


class UrlsIn(BaseModel):
    urls: list[str]


class FolderIn(BaseModel):
    path: str


# ---------- auth ----------
def _set_session(resp, user_id):
    resp.set_cookie(auth.SESSION_COOKIE, auth.make_token(user_id), max_age=auth.SESSION_TTL,
                    httponly=True, samesite="lax", secure=COOKIE_SECURE)


@app.get("/api/auth/bootstrap")
def bootstrap():
    return {"has_users": auth.user_count() > 0}


@app.post("/api/auth/register")
def register(body: RegisterIn, response: Resp):
    u = auth.register(body.name, body.email, body.password, body.invite_code)
    _set_session(response, u["id"])
    return {"ok": True, "is_admin": u["is_admin"]}


@app.post("/api/auth/login")
def login(body: LoginIn, response: Resp):
    u = auth.login(body.email, body.password)
    _set_session(response, u["id"])
    return {"ok": True}


@app.post("/api/auth/logout")
def logout(response: Resp):
    response.delete_cookie(auth.SESSION_COOKIE)
    return {"ok": True}


@app.get("/api/auth/me")
def me(user=Depends(auth.current_user)):
    out = dict(user)
    if user["is_admin"]:
        out["invite_code"] = auth.invite_code()
    return out


# ---------- settings (per user) ----------
def _mask(k):
    return (k[:6] + "…" + k[-4:]) if len(k) > 12 else ("set" if k else "")


@app.get("/api/settings")
def get_settings(user=Depends(auth.current_user)):
    s = db.get_user_settings(user["id"])
    return {**s,
            "anthropic_api_key": _mask(s["anthropic_api_key"]),
            "gemini_api_key": _mask(s["gemini_api_key"]),
            "anthropic_key_set": bool(s["anthropic_api_key"]),
            "gemini_key_set": bool(s["gemini_api_key"])}


@app.put("/api/settings")
def put_settings(body: SettingsIn, user=Depends(auth.current_user)):
    updates = {k: v for k, v in body.model_dump().items() if v is not None and "…" not in str(v)}
    db.save_user_settings(user["id"], updates)
    return {"ok": True}


@app.get("/api/test_provider")
def test_provider(provider: str, user=Depends(auth.current_user)):
    s = db.get_user_settings(user["id"])
    if provider == "demo":
        return {"ok": True, "reply": "Demo mode ready (no API key required)."}
    key = s["anthropic_api_key"] if provider == "claude" else s["gemini_api_key"]
    model = s["claude_model"] if provider == "claude" else s["gemini_model"]
    try:
        return {"ok": True, "reply": test_key(provider, model, key)}
    except ProviderError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)


@app.get("/api/event_types")
def event_types(user=Depends(auth.current_user)):
    return EVENT_TYPES


# ---------- projects ----------
@app.get("/api/projects")
def list_projects(user=Depends(auth.current_user)):
    with db.get_conn() as c:
        return db.rows_to_dicts(c.execute(
            "SELECT p.*, (SELECT COUNT(*) FROM documents d WHERE d.project_id=p.id) AS doc_count,"
            " (SELECT COUNT(*) FROM events e WHERE e.project_id=p.id) AS event_count,"
            " (SELECT name FROM users u WHERE u.id=p.created_by) AS owner_name"
            " FROM projects p ORDER BY created_at DESC").fetchall())


@app.post("/api/projects")
def create_project(body: ProjectIn, user=Depends(auth.current_user)):
    pid = db.new_id()
    with db.get_conn() as c:
        c.execute("INSERT INTO projects (id,name,description,created_by,created_at) VALUES (?,?,?,?,?)",
                  (pid, body.name.strip()[:200], body.description.strip()[:1000], user["id"], db.now()))
    return {"id": pid}


@app.get("/api/projects/{pid}")
def get_project(pid: str, user=Depends(auth.current_user)):
    with db.get_conn() as c:
        p = c.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        if not p:
            raise HTTPException(404)
        docs = db.rows_to_dicts(c.execute(
            "SELECT * FROM documents WHERE project_id=? ORDER BY created_at DESC", (pid,)).fetchall())
        analyses = db.rows_to_dicts(c.execute(
            "SELECT a.*, u.name AS user_name FROM analyses a LEFT JOIN users u ON u.id=a.user_id"
            " WHERE a.project_id=? ORDER BY a.created_at DESC", (pid,)).fetchall())
    return {"project": dict(p), "documents": docs, "analyses": analyses}


@app.delete("/api/projects/{pid}")
def delete_project(pid: str, user=Depends(auth.current_user)):
    with db.get_conn() as c:
        c.execute("DELETE FROM events WHERE project_id=?", (pid,))
        c.execute("DELETE FROM analyses WHERE project_id=?", (pid,))
        c.execute("DELETE FROM documents WHERE project_id=?", (pid,))
        c.execute("DELETE FROM projects WHERE id=?", (pid,))
    shutil.rmtree(db.project_upload_dir(pid), ignore_errors=True)
    shutil.rmtree(os.path.join(db.DATA_DIR, "extracted", pid), ignore_errors=True)
    return {"ok": True}


# ---------- document intake ----------
@app.post("/api/projects/{pid}/documents")
async def upload_documents(pid: str, files: list[UploadFile] = File(...), user=Depends(auth.current_user)):
    results = []
    for f in files:
        data = await f.read()
        results.append(sources.register_document(pid, f.filename or "file", data, "upload"))
    return results


@app.post("/api/projects/{pid}/import/sharepoint")
def import_sharepoint(pid: str, body: SharePointIn, user=Depends(auth.current_user)):
    try:
        return sources.ingest_sharepoint(pid, body.share_url, body.access_token)
    except Exception as e:
        raise HTTPException(400, str(e)[:500])


@app.post("/api/projects/{pid}/import/s3")
def import_s3(pid: str, body: S3In, user=Depends(auth.current_user)):
    try:
        return sources.ingest_s3(pid, body.access_key, body.secret_key, body.region, body.bucket, body.prefix)
    except Exception as e:
        raise HTTPException(400, str(e)[:500])


@app.post("/api/projects/{pid}/import/urls")
def import_urls(pid: str, body: UrlsIn, user=Depends(auth.current_user)):
    try:
        return sources.ingest_urls(pid, body.urls)
    except Exception as e:
        raise HTTPException(400, str(e)[:500])


@app.post("/api/projects/{pid}/import/folder")
def import_folder(pid: str, body: FolderIn, user=Depends(auth.current_user)):
    if not user["is_admin"]:
        raise HTTPException(403, "Only the admin can import from a server folder.")
    try:
        return sources.ingest_folder(pid, body.path)
    except Exception as e:
        raise HTTPException(400, str(e)[:500])


@app.delete("/api/documents/{doc_id}")
def delete_document(doc_id: str, user=Depends(auth.current_user)):
    with db.get_conn() as c:
        d = c.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        if not d:
            raise HTTPException(404)
        c.execute("DELETE FROM documents WHERE id=?", (doc_id,))
        c.execute("DELETE FROM events WHERE source_doc_id=?", (doc_id,))
    try:
        os.remove(db.doc_text_path(d["project_id"], doc_id))
    except OSError:
        pass
    updir = db.project_upload_dir(d["project_id"])
    for f in os.listdir(updir):
        if f.startswith(doc_id + "_"):
            os.remove(os.path.join(updir, f))
    return {"ok": True}


# ---------- analysis ----------
@app.post("/api/projects/{pid}/analyze")
def analyze(pid: str, body: AnalyzeIn, user=Depends(auth.current_user)):
    if not body.topic.strip():
        raise HTTPException(400, "Analysis topic is required.")
    s = db.get_user_settings(user["id"])
    provider = body.provider or s["default_provider"]
    model = body.model or (s["claude_model"] if provider == "claude" else s["gemini_model"])
    if provider == "claude" and not s["anthropic_api_key"]:
        raise HTTPException(400, "Your Anthropic API key is not set. Open Settings and add it, or use Demo mode.")
    if provider == "gemini" and not s["gemini_api_key"]:
        raise HTTPException(400, "Your Gemini API key is not set. Open Settings and add it, or use Demo mode.")
    aid = db.new_id()
    with db.get_conn() as c:
        c.execute("INSERT INTO analyses (id,project_id,user_id,topic,provider,model,status,created_at)"
                  " VALUES (?,?,?,?,?,?,'queued',?)",
                  (aid, pid, user["id"], body.topic.strip(), provider, model, db.now()))
    start_analysis(aid)
    return {"analysis_id": aid}


@app.get("/api/analyses/{aid}")
def analysis_status(aid: str, user=Depends(auth.current_user)):
    with db.get_conn() as c:
        a = c.execute("SELECT * FROM analyses WHERE id=?", (aid,)).fetchone()
    if not a:
        raise HTTPException(404)
    return dict(a)


# ---------- events ----------
@app.get("/api/projects/{pid}/events")
def list_events(pid: str, analysis_id: str = "", user=Depends(auth.current_user)):
    q = ("SELECT e.*, d.filename AS source_file FROM events e "
         "LEFT JOIN documents d ON d.id=e.source_doc_id WHERE e.project_id=?")
    args = [pid]
    if analysis_id:
        q += " AND e.analysis_id=?"
        args.append(analysis_id)
    q += " ORDER BY e.event_date, e.created_at"
    with db.get_conn() as c:
        return db.rows_to_dicts(c.execute(q, args).fetchall())


@app.patch("/api/events/{eid}")
def patch_event(eid: str, body: EventPatch, user=Depends(auth.current_user)):
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if not updates:
        return {"ok": True}
    sets = ", ".join(f"{k}=?" for k in updates)
    with db.get_conn() as c:
        c.execute(f"UPDATE events SET {sets} WHERE id=?", (*updates.values(), eid))
    return {"ok": True}


@app.delete("/api/events/{eid}")
def delete_event(eid: str, user=Depends(auth.current_user)):
    with db.get_conn() as c:
        c.execute("DELETE FROM events WHERE id=?", (eid,))
    return {"ok": True}


# ---------- exports ----------
@app.get("/api/projects/{pid}/export/{fmt}")
def export(pid: str, fmt: str, analysis_id: str = "", user=Depends(auth.current_user)):
    with db.get_conn() as c:
        p = c.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        if not p:
            raise HTTPException(404)
        a = c.execute("SELECT * FROM analyses WHERE id=?", (analysis_id,)).fetchone() if analysis_id else None
    p, a = dict(p), (dict(a) if a else None)
    safe = re.sub(r"[^\w\- ]", "", p["name"])[:40].strip() or "chronology"
    if fmt == "docx":
        data = exports.export_docx(p, a)
        mt = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        fn = f"{safe} - Chronology.docx"
    elif fmt == "xlsx":
        data = exports.export_xlsx(p, a)
        mt = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        fn = f"{safe} - Event Register.xlsx"
    else:
        raise HTTPException(400, "Format must be docx or xlsx")
    disp = f"attachment; filename*=UTF-8''{urllib.parse.quote(fn)}"
    return Response(content=data, media_type=mt, headers={"Content-Disposition": disp})


# ---------- static ----------
@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
