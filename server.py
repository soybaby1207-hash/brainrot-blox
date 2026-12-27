#!/usr/bin/env python3
"""BRAINROT BLOX account + creators server.

Serves the BRAINROT page and a small JSON API backed by SQLite.
Stdlib only: run `python server.py` (defaults to 0.0.0.0:8080).

Environment:
  BRAINROT_HOST       bind host        (default 0.0.0.0)
  BRAINROT_PORT       bind port        (default 8080)
  BRAINROT_PAGE       path to the HTML (default sibling of this file)
  BRAINROT_DB         sqlite path      (default brainrot.db beside this file)
  VORTEX_PASSWORD     admin password   (default wbabyklk)
  BRAINROT_CORS       "*" or origin    (default *)

Admin account: username `byvortex2k`, password VORTEX_PASSWORD (or wbabyklk).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HOST = os.environ.get("BRAINROT_HOST", "0.0.0.0")
PORT = int(os.environ.get("BRAINROT_PORT") or os.environ.get("PORT") or "8080")
HERE = Path(__file__).resolve().parent
DOWNLOAD_PAGE = Path(r"C:\Users\pcdem\Downloads\BRAINROT BLOX – Roll Virtual Dice Online (1).html")
DEFAULT_PAGE = (
    HERE / "brainrot.html"
    if (HERE / "brainrot.html").is_file()
    else (DOWNLOAD_PAGE if DOWNLOAD_PAGE.is_file() else HERE / "brainrot.html")
)
PAGE = Path(os.environ.get("BRAINROT_PAGE", DEFAULT_PAGE))
DB_PATH = Path(os.environ.get("BRAINROT_DB", HERE / "brainrot.db"))
CORS = os.environ.get("BRAINROT_CORS", "*")
ADMIN_USER = "byvortex2k"
ADMIN_PASSWORD = os.environ.get("VORTEX_PASSWORD", "wbabyklk")

USERNAME_RE = re.compile(r"^[a-zA-Z0-9_]{2,24}$")
EMAIL_RE = re.compile(r"^[^\s@]{2,64}@[^\s@]{2,64}\.[^\s@]{2,16}$")
MAX_BODY = 64 * 1024
MAX_CREATORS = 200
SESSION_TTL = 7 * 24 * 3600
MAX_PHOTO_CHARS = 400_000  # ~300 KB binary as base64 data URL
LIVE_TTL = 25.0
LIVE_TIMEOUT = 8.0
LIVE_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
LIVE_CACHE: dict[str, tuple[float, bool | None]] = {}
LIVE_LOCK = threading.Lock()
LIVE_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="livecheck")


# ---------------------------------------------------------------------------
# Live-link parsing + live-status detection
# ---------------------------------------------------------------------------
def parse_live_url(url: str) -> dict | None:
    """Accept only live-stream links and return {platform, handle, url}."""
    raw = (url or "").strip()
    if not raw:
        return None
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw):
        raw = "https://" + raw
    try:
        u = urlparse(raw)
    except Exception:
        return None
    if u.scheme not in ("http", "https"):
        return None
    host = (u.hostname or "").lower()
    for prefix in ("www.", "m."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    parts = [p for p in u.path.split("/") if p]
    query = parse_qs(u.query or "")

    if host in ("tiktok.com", "vm.tiktok.com") and parts:
        seg = parts[0]
        if seg.startswith("@"):
            handle = seg[1:].strip()
            # Only the LIVE link counts: tiktok.com/@user/live
            if len(parts) > 1 and parts[1].lower() == "live":
                if handle and re.match(r"^[A-Za-z0-9_.]{2,40}$", handle):
                    return {"platform": "tiktok", "handle": handle,
                            "url": f"https://www.tiktok.com/@{handle}/live"}
        return None

    if host == "kick.com" and parts:
        handle = parts[0]
        if handle.lower() in ("categories", "video", "videos", "search", "following"):
            return None
        if re.match(r"^[A-Za-z0-9_]{2,40}$", handle):
            return {"platform": "kick", "handle": handle, "url": f"https://kick.com/{handle}"}
        return None

    if host in ("twitch.tv", "clips.twitch.tv") and parts:
        handle = parts[0]
        if handle.lower() in ("directory", "videos", "search", "settings", "downloads"):
            return None
        if re.match(r"^[A-Za-z0-9_]{2,40}$", handle):
            return {"platform": "twitch", "handle": handle, "url": f"https://www.twitch.tv/{handle}"}
        return None

    if host in ("youtube.com", "youtu.be"):
        if host == "youtu.be" and parts:
            vid = parts[0]
            if re.match(r"^[A-Za-z0-9_-]{6,20}$", vid):
                return {"platform": "youtube", "handle": f"watch:{vid}",
                        "url": f"https://www.youtube.com/watch?v={vid}"}
            return None
        if parts and parts[0].startswith("@"):
            handle = parts[0]
            if re.match(r"^@[A-Za-z0-9_.-]{2,60}$", handle):
                if len(parts) > 1 and parts[1].lower() == "live":
                    return {"platform": "youtube", "handle": f"live:{handle.lower()}",
                            "url": f"https://www.youtube.com/{handle}/live"}
                return None
        if parts[:1] == ["watch"] and query.get("v"):
            vid = query["v"][0]
            if re.match(r"^[A-Za-z0-9_-]{6,20}$", vid):
                return {"platform": "youtube", "handle": f"watch:{vid}",
                        "url": f"https://www.youtube.com/watch?v={vid}"}
        if len(parts) >= 3 and parts[0] == "channel" and parts[2] == "live":
            return {"platform": "youtube", "handle": f"channel:{parts[1]}",
                    "url": f"https://www.youtube.com/channel/{parts[1]}/live"}
        return None

    return None


def _http_get(url: str, accept: str = "text/html,application/xhtml+xml,*/*;q=0.8") -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": LIVE_UA,
            "Accept": accept,
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=LIVE_TIMEOUT) as resp:
        return resp.read().decode("utf-8", "replace")


def _check_tiktok(handle: str) -> bool | None:
    try:
        html = _http_get(f"https://www.tiktok.com/@{handle}/live")
    except Exception:
        return None
    m = re.search(r'<script id="SIGI_STATE" type="application/json">(.*?)</script>', html, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(1))
    except Exception:
        return None
    lr = data.get("LiveRoom") or {}
    info = lr.get("liveRoomUserInfo") or {}
    room = info.get("liveRoom") or {}
    status = room.get("status")
    top = lr.get("liveRoomStatus")
    if status == 2 or top == 2:
        return True
    if status in (4,) or top == 0:
        return False
    return None


def _check_kick(handle: str) -> bool | None:
    try:
        raw = _http_get(f"https://kick.com/api/v2/channels/{handle}", "application/json")
        data = json.loads(raw)
    except urllib.error.HTTPError as err:
        return False if err.code == 404 else None
    except Exception:
        return None
    if data.get("is_live") is True:
        return True
    return bool(data.get("livestream"))


def _check_twitch(handle: str) -> bool | None:
    try:
        html = _http_get(f"https://www.twitch.tv/{handle}")
    except Exception:
        return None
    if '"isLiveBroadcast":true' in html or " - Live on Twitch" in html:
        return True
    if '"isLiveBroadcast":false' in html or "<title>" in html:
        return False
    return None


def _check_youtube(handle: str, url: str) -> bool | None:
    try:
        html = _http_get(url)
    except Exception:
        return None
    if '"isLiveNow":true' in html:
        return True
    if '"isLiveNow":false' in html:
        return False
    if '"liveBroadcastDetails"' in html and '"isLiveNow":true' in html.replace(" ", ""):
        return True
    return None


def check_live(platform: str, handle: str, url: str) -> bool | None:
    key = f"{platform}:{handle.lower()}"
    now = time.time()
    with LIVE_LOCK:
        hit = LIVE_CACHE.get(key)
        if hit and now - hit[0] < LIVE_TTL:
            return hit[1]
    if platform == "tiktok":
        live = _check_tiktok(handle)
    elif platform == "kick":
        live = _check_kick(handle)
    elif platform == "twitch":
        live = _check_twitch(handle)
    elif platform == "youtube":
        live = _check_youtube(handle, url)
    else:
        live = None
    with LIVE_LOCK:
        prev = LIVE_CACHE.get(key)
        if live is None and prev is not None:
            # transient network failure: keep the previous answer instead of flapping
            LIVE_CACHE[key] = (now - LIVE_TTL + 8, prev[1])
            live = prev[1]
        else:
            LIVE_CACHE[key] = (now, live)
    return live


def creator_public(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "url": row["url"],
        "profile": row["profile"] or "",
        "photo": row["photo"] or "",
        "platform": row["platform"] or "",
        "handle": row["handle"] or "",
        "col": int(row["col"] or 0),
    }


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    with db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                pass_hash TEXT NOT NULL,
                is_admin INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS creators (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                url TEXT NOT NULL DEFAULT '',
                profile TEXT NOT NULL DEFAULT '',
                photo TEXT NOT NULL DEFAULT '',
                platform TEXT NOT NULL DEFAULT '',
                handle TEXT NOT NULL DEFAULT '',
                col INTEGER NOT NULL DEFAULT 0,
                created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                created_at INTEGER NOT NULL
            );
            """
        )
        # migrate older databases that predate photo/platform/handle columns
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(creators)")}
        for col in ("photo", "platform", "handle", "profile"):
            if col not in cols:
                conn.execute(f"ALTER TABLE creators ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
        if "col" not in cols:
            # Existing rows came from the shared list added through the right-hand form.
            conn.execute("ALTER TABLE creators ADD COLUMN col INTEGER NOT NULL DEFAULT 1")
        # backfill platform/handle from existing links
        for r in conn.execute("SELECT id, url, platform, handle FROM creators").fetchall():
            if r["handle"]:
                continue
            parsed = parse_live_url(r["url"])
            if parsed:
                conn.execute(
                    "UPDATE creators SET platform = ?, handle = ?, url = ? WHERE id = ?",
                    (parsed["platform"], parsed["handle"], parsed["url"], r["id"]),
                )
        # drop duplicates before adding the unique index (one row per live channel per column)
        conn.execute("DROP INDEX IF EXISTS idx_creators_handle")
        conn.execute(
            """DELETE FROM creators WHERE id NOT IN (
                   SELECT MAX(id) FROM creators GROUP BY col, platform, handle COLLATE NOCASE
               ) AND handle <> ''"""
        )
        conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS idx_creators_handle_col
               ON creators(col, platform, handle COLLATE NOCASE) WHERE handle <> ''"""
        )
        # Migrate the old seeded `vortex` admin into the new byvortex2k account.
        old = conn.execute(
            "SELECT id, pass_hash FROM users WHERE username = 'vortex' COLLATE NOCASE"
        ).fetchone()
        row = conn.execute(
            "SELECT id, pass_hash FROM users WHERE username = ? COLLATE NOCASE",
            (ADMIN_USER,),
        ).fetchone()
        salt, digest = hash_password(ADMIN_PASSWORD)
        if row is None and old is not None:
            conn.execute(
                "UPDATE users SET username = ?, email = ?, pass_hash = ?, is_admin = 1 WHERE id = ?",
                (ADMIN_USER, "byvortex2k@brainrotblox.local", f"{salt}${digest}", old["id"]),
            )
        elif row is None:
            conn.execute(
                "INSERT INTO users(username, email, pass_hash, is_admin, created_at) VALUES (?, ?, ?, 1, ?)",
                (ADMIN_USER, "byvortex2k@brainrotblox.local", f"{salt}${digest}", int(time.time())),
            )
        elif os.environ.get("VORTEX_PASSWORD"):
            # Explicit env password always wins so the operator can rotate it.
            conn.execute(
                "UPDATE users SET pass_hash = ?, is_admin = 1 WHERE id = ?",
                (f"{salt}${digest}", row["id"]),
            )
        else:
            conn.execute("UPDATE users SET is_admin = 1 WHERE id = ?", (row["id"],))
            if old is not None:
                conn.execute("DELETE FROM users WHERE id = ?", (old["id"],))


def hash_password(password: str) -> tuple[str, str]:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000).hex()
    return salt, digest


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, expected = stored.split("$", 1)
    except ValueError:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000).hex()
    return hmac.compare_digest(actual, expected)


def public_user(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "username": row["username"],
        "email": row["email"],
        "isAdmin": bool(row["is_admin"]),
    }


def safe_url(raw: str) -> str | None:
    raw = (raw or "").strip()
    if not raw:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", raw):
        raw = "https://" + raw
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        return None
    return raw[:300]


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class Handler(BaseHTTPRequestHandler):
    server_version = "BrainrotBlox/1.0"
    protocol_version = "HTTP/1.1"

    # ---------- plumbing ----------
    def log_message(self, fmt: str, *args) -> None:
        sys.stdout.write("%s - %s\n" % (self.address_string(), fmt % args))
        sys.stdout.flush()

    def cors_headers(self) -> None:
        origin = CORS
        if origin != "*":
            origin = origin or self.headers.get("Origin", "")
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")

    def send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.cors_headers()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_file(self, path: Path, content_type: str) -> None:
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.cors_headers()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ApiError(400, "Content-Length inválido")
        if length <= 0:
            return {}
        if length > MAX_BODY:
            raise ApiError(413, "Cuerpo demasiado grande")
        raw = self.rfile.read(length)
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError(400, "JSON inválido")
        if not isinstance(obj, dict):
            raise ApiError(400, "Se esperaba un objeto JSON")
        return obj

    def bearer_token(self) -> str:
        auth = self.headers.get("Authorization", "")
        if auth[:7].lower() == "bearer ":
            return auth[7:].strip()
        return ""

    def current_user(self, conn: sqlite3.Connection) -> sqlite3.Row | None:
        token = self.bearer_token()
        if not token:
            return None
        row = conn.execute(
            """SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id
               WHERE s.token = ? AND s.created_at > ?""",
            (token, int(time.time()) - SESSION_TTL),
        ).fetchone()
        return row

    def require_user(self, conn: sqlite3.Connection) -> sqlite3.Row:
        user = self.current_user(conn)
        if user is None:
            raise ApiError(401, "Sesión no válida. Inicia sesión otra vez.")
        return user

    def require_admin(self, conn: sqlite3.Connection) -> sqlite3.Row:
        user = self.require_user(conn)
        if not user["is_admin"]:
            raise ApiError(403, "Solo el administrador puede hacer esto.")
        return user

    # ---------- routes ----------
    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.cors_headers()
        self.end_headers()

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        try:
            self.route_get()
        except ApiError as err:
            self.send_json(err.status, {"ok": False, "error": err.message})
        except Exception as err:  # keep the server alive on any bad request
            self.send_json(500, {"ok": False, "error": "Error interno: " + str(err)})

    def route_get(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/index.html", "/brainrot", "/brainrot.html"):
            if not PAGE.is_file():
                raise ApiError(404, "Falta la página BRAINROT.html junto al servidor.")
            self.send_file(PAGE, "text/html; charset=utf-8")
            return
        if path == "/health":
            self.send_json(200, {"ok": True, "service": "brainrotblox"})
            return

        conn = db()
        try:
            if path == "/api/creators":
                rows = conn.execute(
                    "SELECT id, name, url, profile, photo, platform, handle, col FROM creators ORDER BY id DESC"
                ).fetchall()
                items = [creator_public(r) for r in rows]
                if items:
                    futs = {
                        i: LIVE_POOL.submit(check_live, it["platform"], it["handle"], it["url"])
                        for i, it in enumerate(items)
                    }
                    for i, fut in futs.items():
                        try:
                            items[i]["live"] = fut.result(timeout=LIVE_TIMEOUT + 2)
                        except Exception:
                            items[i]["live"] = None
                self.send_json(200, {"ok": True, "creators": items})
                return
            if path == "/api/me":
                user = self.current_user(conn)
                self.send_json(200, {"ok": True, "user": public_user(user) if user else None})
                return
            if path == "/api/users":
                self.require_admin(conn)
                rows = conn.execute(
                    "SELECT id, username, email, is_admin, created_at FROM users ORDER BY created_at DESC"
                ).fetchall()
                users = [
                    {
                        "id": r["id"],
                        "username": r["username"],
                        "email": r["email"],
                        "isAdmin": bool(r["is_admin"]),
                        "createdAt": r["created_at"],
                    }
                    for r in rows
                ]
                self.send_json(200, {"ok": True, "users": users})
                return
            raise ApiError(404, "No encontrado")
        finally:
            conn.close()

    def do_POST(self) -> None:
        try:
            self.route_post()
        except ApiError as err:
            self.send_json(err.status, {"ok": False, "error": err.message})
        except Exception as err:
            self.send_json(500, {"ok": False, "error": "Error interno: " + str(err)})

    def route_post(self) -> None:
        path = urlparse(self.path).path
        data = self.read_json()
        conn = db()
        try:
            if path in ("/api/signup", "/api/register"):
                self.handle_signup(conn, data)
                return
            if path == "/api/login":
                self.handle_login(conn, data)
                return
            if path == "/api/logout":
                token = self.bearer_token()
                if token:
                    conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
                    conn.commit()
                self.send_json(200, {"ok": True})
                return
            if path == "/api/creators":
                self.handle_add_creator(conn, data)
                return
            raise ApiError(404, "No encontrado")
        finally:
            conn.close()

    def do_DELETE(self) -> None:
        try:
            path = urlparse(self.path).path
            conn = db()
            try:
                m = re.match(r"^/api/creators/(\d+)$", path)
                if not m:
                    raise ApiError(404, "No encontrado")
                self.require_admin(conn)
                cid = int(m.group(1))
                cur = conn.execute("DELETE FROM creators WHERE id = ?", (cid,))
                conn.commit()
                if cur.rowcount == 0:
                    raise ApiError(404, "Creador no encontrado")
                self.send_json(200, {"ok": True})
            finally:
                conn.close()
        except ApiError as err:
            self.send_json(err.status, {"ok": False, "error": err.message})
        except Exception as err:
            self.send_json(500, {"ok": False, "error": "Error interno: " + str(err)})

    # ---------- handlers ----------
    def issue_session(self, conn: sqlite3.Connection, user_id: int) -> str:
        token = secrets.token_urlsafe(32)
        conn.execute(
            "INSERT INTO sessions(token, user_id, created_at) VALUES (?, ?, ?)",
            (token, user_id, int(time.time())),
        )
        # prune stale sessions on login
        conn.execute("DELETE FROM sessions WHERE created_at <= ?", (int(time.time()) - SESSION_TTL,))
        conn.commit()
        return token

    def handle_signup(self, conn: sqlite3.Connection, data: dict) -> None:
        username = str(data.get("username", "")).strip()
        email = str(data.get("email", "")).strip()
        password = str(data.get("password", ""))
        if not USERNAME_RE.match(username):
            raise ApiError(400, "Usuario: 2-24 letras, números o guion bajo.")
        if username.lower() == ADMIN_USER.lower():
            raise ApiError(409, "Ese nombre está reservado.")
        if not EMAIL_RE.match(email):
            raise ApiError(400, "Pon un email válido.")
        if len(password) < 4:
            raise ApiError(400, "La contraseña debe tener al menos 4 caracteres.")
        salt, digest = hash_password(password)
        try:
            cur = conn.execute(
                "INSERT INTO users(username, email, pass_hash, is_admin, created_at) VALUES (?, ?, ?, 0, ?)",
                (username, email, f"{salt}${digest}", int(time.time())),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            raise ApiError(409, "Ese usuario o email ya existe.")
        token = self.issue_session(conn, cur.lastrowid)
        row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
        self.send_json(200, {"ok": True, "token": token, "user": public_user(row)})

    def handle_login(self, conn: sqlite3.Connection, data: dict) -> None:
        ident = str(data.get("username") or data.get("email") or "").strip().lower()
        password = str(data.get("password", ""))
        if not ident or not password:
            raise ApiError(400, "Usuario y contraseña obligatorios.")
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? COLLATE NOCASE OR email = ? COLLATE NOCASE",
            (ident, ident),
        ).fetchone()
        if row is None or not verify_password(password, row["pass_hash"]):
            raise ApiError(401, "Usuario o contraseña incorrectos.")
        token = self.issue_session(conn, row["id"])
        self.send_json(200, {"ok": True, "token": token, "user": public_user(row)})

    def handle_add_creator(self, conn: sqlite3.Connection, data: dict) -> None:
        user = self.require_admin(conn)
        name = " ".join(str(data.get("name", "")).split())[:40]
        if not name:
            raise ApiError(400, "El nombre del creador es obligatorio.")
        parsed = parse_live_url(str(data.get("url", "")))
        if parsed is None:
            raise ApiError(
                400,
                "Pon el link del directo (TikTok /live, Twitch, Kick o YouTube).",
            )
        profile = str(data.get("profile", "") or "").strip()
        if profile:
            clean_profile = safe_url(profile)
            if not clean_profile:
                raise ApiError(400, "El link del perfil no es válido.")
            profile = clean_profile
        photo = str(data.get("photo", "") or "").strip()
        if photo:
            if photo.startswith("data:image/"):
                if len(photo) > MAX_PHOTO_CHARS or not re.match(
                    r"^data:image/(png|jpeg|jpg|webp|gif);base64,[A-Za-z0-9+/=\s]+$", photo
                ):
                    raise ApiError(400, "La foto es demasiado grande o no es una imagen válida.")
            else:
                clean = safe_url(photo)
                if not clean:
                    raise ApiError(400, "El link de la foto no es válido.")
                photo = clean
        try:
            col_index = int(data.get("col", 0) or 0)
        except (TypeError, ValueError):
            col_index = 0
        if col_index not in (0, 1):
            raise ApiError(400, "Columna no válida.")
        dup = conn.execute(
            "SELECT id, name FROM creators WHERE col = ? AND platform = ? AND handle = ? COLLATE NOCASE",
            (col_index, parsed["platform"], parsed["handle"]),
        ).fetchone()
        if dup is not None:
            raise ApiError(409, "Ese creador ya está en esta columna.")
        count = conn.execute("SELECT COUNT(*) AS n FROM creators").fetchone()["n"]
        if count >= MAX_CREATORS:
            raise ApiError(400, "Límite de creadores alcanzado.")
        try:
            cur = conn.execute(
                """INSERT INTO creators(name, url, profile, photo, platform, handle, col, created_by, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (name, parsed["url"], profile, photo, parsed["platform"], parsed["handle"], col_index, user["id"], int(time.time())),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            raise ApiError(409, "Ese creador ya está añadido.")
        row = conn.execute("SELECT * FROM creators WHERE id = ?", (cur.lastrowid,)).fetchone()
        creator = creator_public(row)
        creator["live"] = check_live(creator["platform"], creator["handle"], creator["url"])
        self.send_json(201, {"ok": True, "creator": creator})


def main() -> None:
    global PAGE
    if not PAGE.is_file():
        fallback = Path(r"C:\Users\pcdem\Downloads\BRAINROT BLOX – Roll Virtual Dice Online (1).html")
        if fallback.is_file():
            PAGE = fallback
    init_db()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"BRAINROT server on http://{HOST}:{PORT}  page={PAGE}  db={DB_PATH}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
