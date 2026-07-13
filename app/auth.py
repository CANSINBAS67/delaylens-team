"""Team authentication: accounts, invite code, signed-cookie sessions (stdlib only)."""
import hashlib
import hmac
import secrets
import time

from fastapi import HTTPException, Request

from . import db

SESSION_COOKIE = "dl_session"
SESSION_TTL = 30 * 24 * 3600  # 30 days


def _secret():
    s = db.get_global("secret_key")
    if not s:
        s = secrets.token_hex(32)
        db.set_global("secret_key", s)
    return s


def hash_pw(pw: str) -> str:
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 200_000).hex()
    return f"{salt}${h}"


def verify_pw(pw: str, stored: str) -> bool:
    try:
        salt, h = stored.split("$")
    except ValueError:
        return False
    calc = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 200_000).hex()
    return hmac.compare_digest(calc, h)


def make_token(user_id: str) -> str:
    exp = str(int(time.time()) + SESSION_TTL)
    sig = hmac.new(_secret().encode(), f"{user_id}.{exp}".encode(), "sha256").hexdigest()
    return f"{user_id}.{exp}.{sig}"


def parse_token(tok: str):
    try:
        uid, exp, sig = tok.split(".")
        if int(exp) < time.time():
            return None
    except (ValueError, TypeError):
        return None
    good = hmac.new(_secret().encode(), f"{uid}.{exp}".encode(), "sha256").hexdigest()
    return uid if hmac.compare_digest(sig, good) else None


def current_user(request: Request) -> dict:
    tok = request.cookies.get(SESSION_COOKIE, "")
    uid = parse_token(tok) if tok else None
    if not uid:
        raise HTTPException(401, "Not signed in")
    with db.get_conn() as c:
        u = c.execute("SELECT id,email,name,is_admin FROM users WHERE id=?", (uid,)).fetchone()
    if not u:
        raise HTTPException(401, "Not signed in")
    return dict(u)


def user_count() -> int:
    with db.get_conn() as c:
        return c.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def invite_code() -> str:
    code = db.get_global("invite_code")
    if not code:
        code = secrets.token_hex(4).upper()
        db.set_global("invite_code", code)
    return code


def register(name, email, password, code_given) -> dict:
    email = email.strip().lower()
    if not email or "@" not in email or len(password) < 8:
        raise HTTPException(400, "Valid email and a password of at least 8 characters are required.")
    first = user_count() == 0
    if not first and code_given.strip().upper() != invite_code():
        raise HTTPException(403, "Invalid invite code. Ask your admin for the team invite code.")
    uid = db.new_id()
    try:
        with db.get_conn() as c:
            c.execute("INSERT INTO users (id,email,name,pw_hash,is_admin,created_at) VALUES (?,?,?,?,?,?)",
                      (uid, email, name.strip()[:80] or email.split("@")[0], hash_pw(password),
                       1 if first else 0, db.now()))
    except Exception:
        raise HTTPException(400, "An account with this email already exists.")
    if first:
        invite_code()  # generate now so admin can share it
    return {"id": uid, "email": email, "is_admin": 1 if first else 0}


def login(email, password) -> dict:
    with db.get_conn() as c:
        u = c.execute("SELECT * FROM users WHERE email=?", (email.strip().lower(),)).fetchone()
    if not u or not verify_pw(password, u["pw_hash"]):
        raise HTTPException(401, "Incorrect email or password.")
    return dict(u)
