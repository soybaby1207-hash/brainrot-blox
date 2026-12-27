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
  DISCORD_WEBHOOK_URL Discord webhook for signup/login alerts
  BRAINROT_CORS       "*" or origin    (default *)

Admin account: username `byvortex2k`, password VORTEX_PASSWORD (or wbabyklk).
Discord webhook URL can also live in a local `webhook.txt` beside this file
(git-ignored) so the public repo never carries the credential.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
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
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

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


def _load_webhook_url() -> str:
    # The URL is a credential: keep it in the environment (Render) or in the
    # ignored sibling webhook.txt, never committed to the public repo.
    raw = (
        os.environ.get("DISCORD_WEBHOOK_URL")
        or os.environ.get("BRAINROT_WEBHOOK")
        or ""
    ).strip()
    if not raw:
        try:
            local = HERE / "webhook.txt"
            if local.is_file():
                raw = local.read_text(encoding="utf-8").strip()
        except OSError:
            raw = ""
    return raw.splitlines()[0].strip() if raw else ""


WEBHOOK_URL = _load_webhook_url()
GSID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
PRESENCE_ONLINE = 15.0
PRESENCE_KEEP = 600
PRESENCE_PRUNE = 24 * 3600
MAX_PRESENCE_LIST = 200
MAX_ADMIN_MSG = 400
MAX_GUEST_REPLY = 1000
TELEPORT_CLAIM_TIMEOUT = 30
MAX_TELEPORT_ORDERS = 200
GEO_TTL = 24 * 3600
WEBHOOK_TIMEOUT = 8.0
GEO_EMPTY = {"city": "", "region": "", "country": "", "country_code": ""}
GEO_MEM: dict[str, dict] = {}
GEO_PENDING: set[str] = set()
GEO_LOCK = threading.Lock()
GEO_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="geo")
WEBHOOK_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="webhook")

USERNAME_RE = re.compile(r"^[a-zA-Z0-9_]{2,24}$")
EMAIL_RE = re.compile(r"^[^\s@]{2,64}@[^\s@]{2,64}\.[^\s@]{2,16}$")
MAX_BODY = 64 * 1024
MAX_CREATORS = 200
SESSION_TTL = 7 * 24 * 3600
MAX_PHOTO_CHARS = 400_000  # ~300 KB binary as base64 data URL
LIVE_TTL = 25.0
LIVE_TIMEOUT = 8.0
PLAYER_ID_RE = re.compile(r"^[A-Z0-9]{8}$")
MAX_ROLL_TYPE_LEN = 32
MAX_ROLL_SEAL_LEN = 16
MAX_ROLL_GAME_ID_LEN = 24
MAX_ROLLS_PER_PLAYER = 2000  # verification returns every kept roll; oldest trimmed past this
ROLL_TYPES = {"d4", "d6", "d8", "d10", "d12", "d20", "color-dice", "perya-color-game"}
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
            CREATE TABLE IF NOT EXISTS players (
                player_id TEXT PRIMARY KEY,
                ip TEXT NOT NULL DEFAULT '',
                user_agent TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL,
                last_seen_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS rolls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                player_id TEXT NOT NULL REFERENCES players(player_id) ON DELETE CASCADE,
                roll_type TEXT NOT NULL,
                values_json TEXT NOT NULL,
                seal TEXT NOT NULL DEFAULT '',
                game_id TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_rolls_player_id ON rolls(player_id, id DESC);
            CREATE TABLE IF NOT EXISTS geo_cache (
                ip TEXT PRIMARY KEY,
                city TEXT NOT NULL DEFAULT '',
                region TEXT NOT NULL DEFAULT '',
                country TEXT NOT NULL DEFAULT '',
                country_code TEXT NOT NULL DEFAULT '',
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS presence (
                gsid TEXT PRIMARY KEY,
                ip TEXT NOT NULL DEFAULT '',
                user_id INTEGER,
                username TEXT NOT NULL DEFAULT '',
                email TEXT NOT NULL DEFAULT '',
                user_agent TEXT NOT NULL DEFAULT '',
                page TEXT NOT NULL DEFAULT '',
                player_id TEXT NOT NULL DEFAULT '',
                first_seen_at INTEGER NOT NULL,
                last_seen_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_presence_last_seen ON presence(last_seen_at DESC);
            CREATE TABLE IF NOT EXISTS admin_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                gsid TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'question',
                text TEXT NOT NULL DEFAULT '',
                created_by INTEGER,
                created_at INTEGER NOT NULL,
                delivered_at INTEGER NOT NULL DEFAULT 0,
                reply TEXT NOT NULL DEFAULT '',
                replied_at INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_admin_messages_gsid ON admin_messages(gsid, id);
            CREATE TABLE IF NOT EXISTS admin_hidden (
                kind TEXT NOT NULL,
                key TEXT NOT NULL COLLATE NOCASE,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (kind, key)
            );
            CREATE TABLE IF NOT EXISTS teleport_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                place_id TEXT NOT NULL DEFAULT '',
                job_id TEXT NOT NULL DEFAULT '',
                direct INTEGER NOT NULL DEFAULT 1,
                server_mode TEXT NOT NULL DEFAULT 'new',
                roll_n INTEGER NOT NULL DEFAULT 2,
                target_user TEXT NOT NULL DEFAULT '',
                target_player_id TEXT NOT NULL DEFAULT '',
                armed INTEGER NOT NULL DEFAULT 0,
                done INTEGER NOT NULL DEFAULT 0,
                armed_at INTEGER NOT NULL DEFAULT 0,
                fired_at INTEGER NOT NULL DEFAULT 0,
                updated_by INTEGER,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS teleport_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_user TEXT NOT NULL DEFAULT '' COLLATE NOCASE,
                target_player_id TEXT NOT NULL DEFAULT '',
                place_id TEXT NOT NULL,
                job_id TEXT NOT NULL DEFAULT '',
                direct INTEGER NOT NULL DEFAULT 1,
                server_mode TEXT NOT NULL DEFAULT 'new',
                reason TEXT NOT NULL DEFAULT 'manual',
                created_at INTEGER NOT NULL,
                delivered_gsid TEXT NOT NULL DEFAULT '',
                delivered_at INTEGER NOT NULL DEFAULT 0,
                acked_at INTEGER NOT NULL DEFAULT 0,
                ok INTEGER NOT NULL DEFAULT 0,
                via TEXT NOT NULL DEFAULT '',
                error TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_teleport_orders_target_old ON teleport_orders(target_user, acked_at, id);
            """
        )
        # Migrate databases created before per-device targets and panel hides.
        for table, want_cols in (
            ("presence", (("player_id", "TEXT NOT NULL DEFAULT ''"),)),
            ("teleport_state", (("target_player_id", "TEXT NOT NULL DEFAULT ''"),)),
            ("teleport_orders", (("target_player_id", "TEXT NOT NULL DEFAULT ''"),)),
        ):
            have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            for col_name, col_def in want_cols:
                if col_name not in have:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_presence_player ON presence(player_id)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_teleport_orders_pid ON teleport_orders(target_player_id, acked_at, id)"
        )
        conn.execute(
            "INSERT OR IGNORE INTO teleport_state(id, updated_at) VALUES (1, ?)",
            (int(time.time()),),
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


def make_player_id() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(8))


def normalize_player_code(raw: str | None) -> str:
    # New IDs are 8 plain characters (no BR prefix, no hyphen). Legacy input
    # like BR-XXXXXXXX is accepted and stripped to the same 8-character code.
    code = (raw or "").strip().upper().replace(" ", "")
    if code.startswith("BR-"):
        code = code[3:]
    return code.replace("-", "")


def clean_ip(raw: str | None) -> str:
    ip = (raw or "").strip()
    if not ip:
        return ""
    # X-Forwarded-For can be a comma chain; the first entry is the client.
    ip = ip.split(",", 1)[0].strip()
    if len(ip) > 64:
        ip = ip[:64]
    return ip


def player_public(row: sqlite3.Row) -> dict:
    return {
        "player_id": row["player_id"],
        "ip": row["ip"],
        "created_at": row["created_at"],
        "last_seen_at": row["last_seen_at"],
    }


def roll_public(row: sqlite3.Row) -> dict:
    try:
        values = json.loads(row["values_json"])
    except (TypeError, ValueError):
        values = []
    return {
        "id": row["id"],
        "player_id": row["player_id"],
        "type": row["roll_type"],
        "values": values if isinstance(values, list) else [],
        "seal": row["seal"],
        "gameId": row["game_id"],
        "t": row["created_at"] * 1000,
    }


def _is_local_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return True
    return bool(
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_reserved
        or addr.is_multicast
        or addr.is_unspecified
    )


def _geo_lookup_remote(ip: str) -> dict:
    out = dict(GEO_EMPTY)
    if _is_local_ip(ip):
        out["city"] = ""
        out["region"] = ""
        out["country"] = "Red local"
        out["country_code"] = ""
        return out
    headers = {"User-Agent": LIVE_UA, "Accept": "application/json"}
    # Primary: ipwho.is (HTTPS, no key). Fallback: ip-api.com (HTTP free tier).
    try:
        req = urllib.request.Request(
            f"https://ipwho.is/{quote(ip, safe='')}?lang=es", headers=headers
        )
        with urllib.request.urlopen(req, timeout=4.5) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        if isinstance(data, dict) and data.get("success"):
            out["city"] = str(data.get("city") or "")
            out["region"] = str(data.get("region") or "")
            out["country"] = str(data.get("country") or "")
            out["country_code"] = str(data.get("country_code") or "")
            return out
    except Exception:
        pass
    try:
        req = urllib.request.Request(
            "http://ip-api.com/json/"
            f"{quote(ip, safe='')}?fields=status,city,regionName,country,countryCode&lang=es",
            headers=headers,
        )
        with urllib.request.urlopen(req, timeout=4.5) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        if isinstance(data, dict) and data.get("status") == "success":
            out["city"] = str(data.get("city") or "")
            out["region"] = str(data.get("regionName") or "")
            out["country"] = str(data.get("country") or "")
            out["country_code"] = str(data.get("countryCode") or "")
    except Exception:
        pass
    return out


def _geo_store(ip: str, res: dict) -> dict:
    now = int(time.time())
    stored = {
        "city": str(res.get("city") or "")[:120],
        "region": str(res.get("region") or "")[:120],
        "country": str(res.get("country") or "")[:120],
        "country_code": str(res.get("country_code") or "")[:8],
        "updated_at": now,
    }
    try:
        conn = db()
        try:
            conn.execute(
                """INSERT INTO geo_cache(ip, city, region, country, country_code, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(ip) DO UPDATE SET
                     city=excluded.city, region=excluded.region,
                     country=excluded.country, country_code=excluded.country_code,
                     updated_at=excluded.updated_at""",
                (ip, stored["city"], stored["region"], stored["country"], stored["country_code"], now),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass
    with GEO_LOCK:
        GEO_MEM[ip] = dict(stored)
    return stored


def _geo_lookup_and_store(ip: str) -> dict:
    res = _geo_lookup_remote(ip)
    return _geo_store(ip, res)


def geo_cached(conn: sqlite3.Connection, ip: str, allow_fetch: bool = True) -> dict:
    """Return cached geo for ip; schedule a background lookup when stale/missing."""
    if not ip:
        return dict(GEO_EMPTY)
    now = int(time.time())
    with GEO_LOCK:
        mem = GEO_MEM.get(ip)
    if mem and now - int(mem.get("updated_at", 0)) < GEO_TTL:
        return dict(mem)
    row = None
    try:
        row = conn.execute(
            "SELECT city, region, country, country_code, updated_at FROM geo_cache WHERE ip = ?",
            (ip,),
        ).fetchone()
    except Exception:
        row = None
    if row is not None and now - int(row["updated_at"]) < GEO_TTL:
        res = {
            "city": row["city"],
            "region": row["region"],
            "country": row["country"],
            "country_code": row["country_code"],
            "updated_at": row["updated_at"],
        }
        with GEO_LOCK:
            GEO_MEM[ip] = dict(res)
        return res
    if allow_fetch:
        schedule = False
        with GEO_LOCK:
            if ip not in GEO_PENDING:
                GEO_PENDING.add(ip)
                schedule = True
        if schedule:
            def job() -> None:
                try:
                    _geo_lookup_and_store(ip)
                finally:
                    with GEO_LOCK:
                        GEO_PENDING.discard(ip)

            try:
                GEO_POOL.submit(job)
            except Exception:
                with GEO_LOCK:
                    GEO_PENDING.discard(ip)
    if row is not None:
        return {
            "city": row["city"],
            "region": row["region"],
            "country": row["country"],
            "country_code": row["country_code"],
            "updated_at": row["updated_at"],
        }
    return dict(GEO_EMPTY)


def geo_blocking(ip: str) -> dict:
    """Cached geo with a blocking lookup on miss (used by webhook worker threads)."""
    if not ip:
        return dict(GEO_EMPTY)
    now = int(time.time())
    with GEO_LOCK:
        mem = GEO_MEM.get(ip)
    if mem and now - int(mem.get("updated_at", 0)) < GEO_TTL:
        return dict(mem)
    try:
        conn = db()
        try:
            row = conn.execute(
                "SELECT city, region, country, country_code, updated_at FROM geo_cache WHERE ip = ?",
                (ip,),
            ).fetchone()
        finally:
            conn.close()
        if row is not None and now - int(row["updated_at"]) < GEO_TTL:
            res = {
                "city": row["city"],
                "region": row["region"],
                "country": row["country"],
                "country_code": row["country_code"],
                "updated_at": row["updated_at"],
            }
            with GEO_LOCK:
                GEO_MEM[ip] = dict(res)
            return res
    except Exception:
        pass
    return _geo_lookup_and_store(ip)


def _trunc_field(value: str, limit: int = 200) -> str:
    text = " ".join(str(value or "").split())
    return (text[:limit] if text else "—")


def _post_discord_webhook(payload: dict) -> None:
    if not WEBHOOK_URL:
        return
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        WEBHOOK_URL,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "BrainrotBlox/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=WEBHOOK_TIMEOUT) as resp:
            resp.read(256)
    except Exception as err:
        sys.stdout.write(f"discord webhook failed: {type(err).__name__}\n")
        sys.stdout.flush()


def notify_auth_event(event: str, user: dict, ip: str, user_agent: str) -> None:
    """Worker: geolocate the IP and post signup/login details to Discord."""
    try:
        geo = geo_blocking(ip)
        is_signup = event == "signup"
        city = geo.get("city") or "—"
        country = geo.get("country") or "—"
        code = geo.get("country_code") or ""
        if code and country != "—":
            country = f"{country} ({code})"
        fields = [
            {"name": "Usuario", "value": _trunc_field(user.get("username")), "inline": True},
            {"name": "Email", "value": _trunc_field(user.get("email")), "inline": True},
            {"name": "IP", "value": _trunc_field(ip), "inline": True},
            {"name": "Ciudad", "value": _trunc_field(city), "inline": True},
            {"name": "País", "value": _trunc_field(country), "inline": True},
            {"name": "Región", "value": _trunc_field(geo.get("region") or "—"), "inline": True},
            {"name": "Navegador", "value": _trunc_field(user_agent, 300), "inline": False},
        ]
        if user.get("isAdmin"):
            fields.insert(0, {"name": "Tipo", "value": "Administrador", "inline": True})
        embed = {
            "title": "Cuenta creada" if is_signup else "Inicio de sesión",
            "color": 0x3DDC84 if is_signup else 0x3E8BFF,
            "fields": fields,
            "footer": {"text": "Brainrot-blox"},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        _post_discord_webhook(
            {
                "username": "Brainrot-blox",
                "allowed_mentions": {"parse": []},
                "embeds": [embed],
            }
        )
    except Exception as err:
        sys.stdout.write(f"discord notify error: {type(err).__name__}\n")
        sys.stdout.flush()


def schedule_auth_notification(event: str, user: dict, ip: str, user_agent: str) -> None:
    if not WEBHOOK_URL:
        return
    try:
        WEBHOOK_POOL.submit(notify_auth_event, event, dict(user), ip, user_agent)
    except Exception:
        pass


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

    # ---------- players / roll history ----------
    def client_ip(self) -> str:
        # Behind Render/Cloudflare the socket peer is the proxy, so trust the
        # forwarding headers those put in front of every proxied request.
        for header in ("CF-Connecting-IP", "X-Forwarded-For", "X-Real-IP"):
            ip = clean_ip(self.headers.get(header))
            if ip:
                return ip
        return clean_ip(self.client_address[0] if self.client_address else "")

    def resolve_player(
        self, conn: sqlite3.Connection, wanted: str = "", ip: str = "", create: bool = True
    ) -> sqlite3.Row | None:
        wanted = normalize_player_code(wanted)
        if wanted and not PLAYER_ID_RE.match(wanted):
            raise ApiError(400, "ID de jugador no válido (8 letras o números, sin guiones).")
        now = int(time.time())
        row = None
        if wanted:
            row = conn.execute("SELECT * FROM players WHERE player_id = ?", (wanted,)).fetchone()
            if row is None:
                # Legacy rows stored as BR-XXXXXXXX still resolve to the plain code.
                row = conn.execute(
                    "SELECT * FROM players WHERE player_id = ?", ("BR-" + wanted,)
                ).fetchone()
        # No IP fallback: two browsers behind the same NAT (or two profiles on
        # one PC) must keep separate dice IDs so a Teleport by ID hits one device.
        if row is not None:
            legacy_id = row["player_id"]
            plain_id = normalize_player_code(legacy_id)
            if PLAYER_ID_RE.match(plain_id) and plain_id != legacy_id:
                existing = conn.execute(
                    "SELECT * FROM players WHERE player_id = ?", (plain_id,)
                ).fetchone()
                if existing is None:
                    conn.execute(
                        "UPDATE players SET player_id = ? WHERE player_id = ?", (plain_id, legacy_id)
                    )
                    conn.execute(
                        "UPDATE rolls SET player_id = ? WHERE player_id = ?", (plain_id, legacy_id)
                    )
                else:
                    conn.execute(
                        "UPDATE rolls SET player_id = ? WHERE player_id = ?", (plain_id, legacy_id)
                    )
                    conn.execute("DELETE FROM players WHERE player_id = ?", (legacy_id,))
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM players WHERE player_id = ?", (plain_id,)
                ).fetchone()
            if ip and row["ip"] != ip:
                conn.execute(
                    "UPDATE players SET ip = ?, user_agent = ?, last_seen_at = ? WHERE player_id = ?",
                    (ip, self.headers.get("User-Agent", "")[:200], now, row["player_id"]),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM players WHERE player_id = ?", (row["player_id"],)
                ).fetchone()
            else:
                conn.execute(
                    "UPDATE players SET last_seen_at = ? WHERE player_id = ?", (now, row["player_id"])
                )
                conn.commit()
            return row
        if wanted and not create:
            return None
        if wanted:
            # A client-supplied ID that never existed is adopted with this IP.
            pid = wanted
        else:
            pid = ""
            for _ in range(8):
                cand = make_player_id()
                if conn.execute("SELECT 1 FROM players WHERE player_id = ?", (cand,)).fetchone() is None:
                    pid = cand
                    break
            if not pid:
                raise ApiError(500, "No se pudo crear el ID de jugador.")
        conn.execute(
            "INSERT INTO players(player_id, ip, user_agent, created_at, last_seen_at) VALUES (?, ?, ?, ?, ?)",
            (pid, ip, self.headers.get("User-Agent", "")[:200], now, now),
        )
        conn.commit()
        return conn.execute("SELECT * FROM players WHERE player_id = ?", (pid,)).fetchone()

    def rolls_for(
        self, conn: sqlite3.Connection, player_id: str, limit: int | None = None
    ) -> list[dict]:
        # None means "every roll kept for this player" (up to MAX_ROLLS_PER_PLAYER).
        if limit is None:
            bound = MAX_ROLLS_PER_PLAYER
        else:
            bound = max(1, min(MAX_ROLLS_PER_PLAYER, int(limit)))
        rows = conn.execute(
            "SELECT * FROM rolls WHERE player_id = ? ORDER BY id DESC LIMIT ?", (player_id, bound)
        ).fetchall()
        return [roll_public(r) for r in rows]

    def find_player_for_code(self, conn: sqlite3.Connection, raw: str) -> str | None:
        # Accept an 8-character player ID or the game ID printed on a roll.
        code = normalize_player_code(raw)
        if PLAYER_ID_RE.match(code):
            return code
        if re.match(r"^[A-Z0-9]{4,24}$", code):
            row = conn.execute(
                "SELECT player_id FROM rolls WHERE game_id = ? COLLATE NOCASE ORDER BY id DESC LIMIT 1",
                (code,),
            ).fetchone()
            if row is not None:
                return row["player_id"]
        return None

    def validate_roll(self, data: dict) -> tuple[str, list[int], str, str]:
        roll_type = str(data.get("type", "")).strip()
        if roll_type not in ROLL_TYPES:
            raise ApiError(400, "Tipo de dado no válido.")
        raw_values = data.get("values")
        if not isinstance(raw_values, list) or not raw_values or len(raw_values) > 100:
            raise ApiError(400, "Tirada sin valores válidos (1-100 dados).")
        values: list[int] = []
        lo, hi = (0, 9) if roll_type == "d10" else (1, 6 if roll_type in ("color-dice", "perya-color-game") else int(roll_type[1:]))
        for v in raw_values:
            if isinstance(v, bool) or not isinstance(v, int) or v < lo or v > hi:
                raise ApiError(400, "Valor de dado fuera de rango.")
            values.append(v)
        seal = str(data.get("seal", "")).strip()
        if len(seal) > MAX_ROLL_SEAL_LEN or (seal and not re.match(r"^[A-Za-z0-9]+$", seal)):
            raise ApiError(400, "Sello no válido.")
        game_id = str(data.get("gameId", "")).strip()
        if len(game_id) > MAX_ROLL_GAME_ID_LEN or (game_id and not re.match(r"^[A-Za-z0-9]+$", game_id)):
            raise ApiError(400, "ID de juego no válido.")
        return roll_type, values, seal, game_id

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
        if path in ("/tp-directo.bat", "/activar-tp-silencioso.bat"):
            bat = HERE / "activar-tp-silencioso.bat"
            if not bat.is_file():
                raise ApiError(404, "Falta activar-tp-silencioso.bat junto al servidor.")
            data = bat.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", 'attachment; filename="activar-tp-silencioso.bat"')
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.cors_headers()
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)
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
            if path in ("/api/player", "/api/identity"):
                qs = parse_qs(urlparse(self.path).query)
                wanted = (
                    (qs.get("id") or qs.get("player_id") or [""])[0]
                    or self.headers.get("X-Player-Id", "")
                    or (qs.get("player") or [""])[0]
                ).strip()
                ip = self.client_ip()
                create = (qs.get("create") or ["1"])[0] != "0"
                row = self.resolve_player(conn, wanted=wanted, ip=ip, create=create)
                if row is None:
                    raise ApiError(404, "Jugador no encontrado.")
                limit = None
                if qs.get("limit") and qs["limit"][0] not in ("", "0", "all"):
                    try:
                        limit = int(qs["limit"][0])
                    except ValueError:
                        raise ApiError(400, "Límite no válido.")
                self.send_json(
                    200,
                    {
                        "ok": True,
                        "player": player_public(row),
                        "rolls": self.rolls_for(conn, row["player_id"], limit),
                    },
                )
                return
            if path in ("/api/rolls", "/api/history"):
                qs = parse_qs(urlparse(self.path).query)
                wanted = (
                    (qs.get("id") or qs.get("player_id") or [""])[0]
                    or self.headers.get("X-Player-Id", "")
                ).strip()
                if not wanted:
                    raise ApiError(400, "Falta el ID de jugador.")
                limit = None
                if qs.get("limit") and qs["limit"][0] not in ("", "0", "all"):
                    try:
                        limit = int(qs["limit"][0])
                    except ValueError:
                        raise ApiError(400, "Límite no válido.")
                player_code = self.find_player_for_code(conn, wanted)
                if player_code is None:
                    code = normalize_player_code(wanted)
                    if PLAYER_ID_RE.match(code) or re.match(r"^[A-Z0-9]{4,24}$", code):
                        raise ApiError(404, "ID no encontrado. Revisa el ID (8 letras o números, sin guiones).")
                    raise ApiError(400, "ID no válido. Usa un ID de jugador de 8 caracteres o un GAME ID de una tirada.")
                row = self.resolve_player(conn, wanted=player_code, ip=self.client_ip(), create=False)
                if row is None:
                    raise ApiError(404, "ID no encontrado. Revisa el ID (8 letras o números, sin guiones).")
                self.send_json(
                    200,
                    {
                        "ok": True,
                        "player": player_public(row),
                        "rolls": self.rolls_for(conn, row["player_id"], limit),
                    },
                )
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
            if path == "/api/admin/presence":
                self.handle_admin_presence(conn)
                return
            if path == "/api/admin/panel/lookup":
                qs = parse_qs(urlparse(self.path).query)
                self.handle_admin_panel_lookup(conn, qs)
                return
            if path == "/api/admin/teleport":
                self.handle_admin_teleport_orders(conn)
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
            if path == "/api/presence":
                self.handle_presence(conn, data)
                return
            if path == "/api/guest/reply":
                self.handle_guest_reply(conn, data)
                return
            if path == "/api/admin/message":
                self.handle_admin_message(conn, data)
                return
            if path == "/api/admin/teleport":
                self.handle_admin_teleport(conn, data)
                return
            if path == "/api/teleport/ack":
                self.handle_teleport_ack(conn, data)
                return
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
            if path in ("/api/player", "/api/identity"):
                wanted = str(data.get("player_id") or data.get("id") or "").strip()
                if not wanted:
                    wanted = self.headers.get("X-Player-Id", "").strip()
                row = self.resolve_player(conn, wanted=wanted, ip=self.client_ip(), create=True)
                limit = data.get("limit")
                if limit not in (None, "", 0, "0", "all"):
                    try:
                        limit = int(limit)
                    except (TypeError, ValueError):
                        raise ApiError(400, "Límite no válido.")
                else:
                    limit = None
                self.send_json(
                    200,
                    {
                        "ok": True,
                        "player": player_public(row),
                        "rolls": self.rolls_for(conn, row["player_id"], limit),
                    },
                )
                return
            if path in ("/api/rolls", "/api/history"):
                self.handle_add_roll(conn, data)
                return
            raise ApiError(404, "No encontrado")
        finally:
            conn.close()

    def do_DELETE(self) -> None:
        try:
            path = urlparse(self.path).path
            conn = db()
            try:
                self.require_admin(conn)
                m = re.match(r"^/api/creators/(\d+)$", path)
                if m:
                    cid = int(m.group(1))
                    cur = conn.execute("DELETE FROM creators WHERE id = ?", (cid,))
                    conn.commit()
                    if cur.rowcount == 0:
                        raise ApiError(404, "Creador no encontrado")
                    self.send_json(200, {"ok": True})
                    return
                # Same action the X button on a row performs: drop that device's
                # live row/messages and hide a registered account from the lists.
                if path == "/api/admin/panel/entry":
                    self.handle_admin_panel_remove(conn, parse_qs(urlparse(self.path).query))
                    return
                raise ApiError(404, "No encontrado")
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
        schedule_auth_notification(
            "signup", public_user(row), self.client_ip(), self.headers.get("User-Agent", "")
        )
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
        schedule_auth_notification(
            "login", public_user(row), self.client_ip(), self.headers.get("User-Agent", "")
        )
        self.send_json(200, {"ok": True, "token": token, "user": public_user(row)})

    # ---------- presence, guests, admin messages ----------
    def _prune_presence(self, conn: sqlite3.Connection, now: int) -> None:
        try:
            old = conn.execute(
                "DELETE FROM presence WHERE last_seen_at < ?", (now - PRESENCE_PRUNE,)
            )
            if old.rowcount:
                conn.execute(
                    "DELETE FROM admin_messages WHERE gsid NOT IN (SELECT gsid FROM presence)"
                )
        except Exception:
            pass

    def handle_presence(self, conn: sqlite3.Connection, data: dict) -> None:
        now = int(time.time())
        raw = str(data.get("gsid") or "").strip()
        gsid = raw if GSID_RE.match(raw) else "g" + secrets.token_hex(12)
        ip = self.client_ip()
        user = self.current_user(conn)
        ua = self.headers.get("User-Agent", "")[:300]
        page = str(data.get("page") or "")[:300]
        pid = normalize_player_code(data.get("player_id"))
        if PLAYER_ID_RE.match(pid):
            prow = self.resolve_player(conn, wanted=pid, ip=ip, create=True)
            pid = prow["player_id"] if prow is not None else ""
        else:
            pid = ""
        conn.execute(
            """INSERT INTO presence(gsid, ip, user_id, username, email, user_agent, page, player_id, first_seen_at, last_seen_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(gsid) DO UPDATE SET
                 ip=excluded.ip, user_id=excluded.user_id, username=excluded.username,
                 email=excluded.email, user_agent=excluded.user_agent, page=excluded.page,
                 player_id=CASE WHEN excluded.player_id <> '' THEN excluded.player_id ELSE presence.player_id END,
                 last_seen_at=excluded.last_seen_at""",
            (
                gsid,
                ip,
                user["id"] if user else None,
                user["username"] if user else "",
                user["email"] if user else "",
                ua,
                page,
                pid,
                now,
                now,
            ),
        )
        pending_rows = conn.execute(
            """SELECT id, kind, text, created_at FROM admin_messages
               WHERE gsid = ? AND delivered_at = 0 ORDER BY id ASC LIMIT 20""",
            (gsid,),
        ).fetchall()
        if pending_rows:
            ids = [r["id"] for r in pending_rows]
            placeholders = ",".join("?" for _ in ids)
            conn.execute(
                f"UPDATE admin_messages SET delivered_at = ? WHERE id IN ({placeholders})",
                (now, *ids),
            )
        if secrets.randbelow(40) == 0:
            self._prune_presence(conn, now)
        teleports = self.teleport_claim(conn, now, gsid, user, pid)
        conn.commit()
        geo_cached(conn, ip)
        pending = [
            {
                "id": r["id"],
                "kind": r["kind"],
                "text": r["text"],
                "createdAt": r["created_at"],
            }
            for r in pending_rows
        ]
        self.send_json(
            200,
            {"ok": True, "gsid": gsid, "pending": pending, "teleports": teleports},
        )

    # ---------- teleport dispatch (admin panel -> target device) ----------
    def teleport_settings(self, data: dict) -> tuple[str, str, str, int, bool]:
        place = str(data.get("placeId") or "").strip()
        if not re.match(r"^\d{5,25}$", place):
            raise ApiError(400, "Place ID inválido: solo dígitos (5-25).")
        job = str(data.get("jobId") or "").strip()
        if job and not re.match(r"^[A-Za-z0-9_-]{1,64}$", job):
            raise ApiError(400, "Job ID inválido.")
        mode = str(data.get("serverMode") or "new").strip().lower()
        if mode not in ("new", "normal"):
            mode = "new"
        if mode == "normal" and not job:
            raise ApiError(400, "Job ID requerido para Normal Player Server.")
        try:
            roll_n = int(data.get("rollN", 2))
        except (TypeError, ValueError):
            raise ApiError(400, "Número de tiradas no válido.")
        roll_n = max(1, min(99, roll_n))
        direct = bool(data.get("direct", True))
        return place, job, mode, roll_n, direct

    def teleport_player_row(self, conn: sqlite3.Connection, raw_pid: str) -> sqlite3.Row | None:
        pid = normalize_player_code(raw_pid)
        if not PLAYER_ID_RE.match(pid):
            raise ApiError(400, "ID de dados inválido (8 letras o números, sin guiones).")
        row = conn.execute(
            "SELECT player_id FROM players WHERE player_id = ?", (pid,)
        ).fetchone()
        if row is None:
            # A typed ID may not have rolled yet, so it gets a row on first use.
            row = self.resolve_player(conn, wanted=pid, ip="", create=True)
        return row

    def teleport_player_owner(self, conn: sqlite3.Connection, pid: str) -> str:
        """Registered username whose live presence last carried this dice ID."""
        if not pid:
            return ""
        row = conn.execute(
            """SELECT u.username FROM presence p
               JOIN users u ON u.id = p.user_id
               WHERE p.player_id = ? AND p.user_id IS NOT NULL
               ORDER BY p.last_seen_at DESC LIMIT 1""",
            (pid,),
        ).fetchone()
        return row["username"] if row is not None else ""

    def teleport_target_pair(
        self, conn: sqlite3.Connection, raw_user: str = "", raw_pid: str = ""
    ) -> tuple[str, str]:
        """Resolve a target by registered username or by dice (player) ID."""
        pid = normalize_player_code(raw_pid) if raw_pid else ""
        if pid:
            prow = self.teleport_player_row(conn, pid)
            if prow is None:
                raise ApiError(404, "Ese ID de dados no existe.")
            return self.teleport_player_owner(conn, prow["player_id"]), prow["player_id"]
        name = str(raw_user or "").strip()
        if not name:
            return "", ""
        row = conn.execute(
            "SELECT id, username FROM users WHERE username = ? COLLATE NOCASE", (name,)
        ).fetchone()
        if row is None:
            # A dice ID typed into the same target field resolves as an ID.
            norm = normalize_player_code(name)
            if PLAYER_ID_RE.match(norm):
                prow = self.teleport_player_row(conn, norm)
                if prow is None:
                    raise ApiError(404, "Ese usuario o ID de dados no existe.")
                return self.teleport_player_owner(conn, prow["player_id"]), prow["player_id"]
            raise ApiError(404, "Ese usuario no está registrado.")
        # Username targets follow the account on any device; only explicit dice
        # IDs lock the order to the device carrying that player_id.
        return row["username"], ""

    def teleport_target(self, conn: sqlite3.Connection, raw: str, allow_empty: bool = True) -> str:
        if not str(raw or "").strip() and allow_empty:
            return ""
        name, _pid = self.teleport_target_pair(conn, raw_user=str(raw or ""))
        if not name:
            raise ApiError(400, "Selecciona un usuario registrado o un ID de dados como objetivo.")
        return name

    def teleport_state_public(self, conn: sqlite3.Connection) -> dict:
        r = conn.execute("SELECT * FROM teleport_state WHERE id = 1").fetchone()
        if r is None:
            return {
                "placeId": "", "jobId": "", "direct": True, "serverMode": "new",
                "rollN": 2, "targetUser": "", "targetPlayerId": "", "armed": False, "done": 0,
                "armedAt": 0, "firedAt": 0, "updatedAt": 0,
            }
        return {
            "placeId": r["place_id"] or "",
            "jobId": r["job_id"] or "",
            "direct": bool(r["direct"]),
            "serverMode": r["server_mode"] or "new",
            "rollN": int(r["roll_n"] or 2),
            "targetUser": r["target_user"] or "",
            "targetPlayerId": r["target_player_id"] or "",
            "armed": bool(r["armed"]),
            "done": int(r["done"] or 0),
            "armedAt": int(r["armed_at"] or 0),
            "firedAt": int(r["fired_at"] or 0),
            "updatedAt": int(r["updated_at"] or 0),
        }

    def teleport_order_public(self, r: sqlite3.Row) -> dict:
        return {
            "id": int(r["id"]),
            "targetUser": r["target_user"] or "",
            "targetPlayerId": r["target_player_id"] or "",
            "placeId": r["place_id"] or "",
            "jobId": r["job_id"] or "",
            "direct": bool(r["direct"]),
            "serverMode": r["server_mode"] or "new",
            "reason": r["reason"] or "manual",
            "createdAt": int(r["created_at"] or 0),
            "ackedAt": int(r["acked_at"] or 0),
            "ok": bool(r["ok"]),
            "via": r["via"] or "",
            "error": r["error"] or "",
        }

    def teleport_claim(
        self,
        conn: sqlite3.Connection,
        now: int,
        gsid: str,
        user: sqlite3.Row | None,
        player_id: str = "",
    ) -> list[dict]:
        """Deliver pending teleport orders to the target's own device."""
        if not gsid or not GSID_RE.match(gsid):
            return []
        uname = (user["username"] or "").strip() if user is not None else ""
        pid = normalize_player_code(player_id)
        if not PLAYER_ID_RE.match(pid):
            pid = ""
        clauses: list[str] = []
        params: list[object] = []
        if uname:
            clauses.append("(target_player_id = '' AND target_user = ? COLLATE NOCASE)")
            params.append(uname)
        if pid:
            own = conn.execute(
                "SELECT player_id FROM presence WHERE gsid = ?", (gsid,)
            ).fetchone()
            own_pid = normalize_player_code(own["player_id"]) if own is not None else ""
            owns_pid = own_pid == pid
            if not owns_pid and uname:
                owns_pid = conn.execute(
                    """SELECT 1 FROM presence p JOIN users u ON u.id = p.user_id
                       WHERE p.player_id = ? AND u.username = ? COLLATE NOCASE
                       LIMIT 1""",
                    (pid, uname),
                ).fetchone() is not None
            if owns_pid:
                clauses.append("(target_player_id <> '' AND target_player_id = ?)")
                params.append(pid)
        if not clauses:
            return []
        rows = conn.execute(
            f"""SELECT * FROM teleport_orders
                WHERE acked_at = 0
                  AND (delivered_at = 0 OR delivered_at <= ?)
                  AND ({" OR ".join(clauses)})
                ORDER BY id ASC LIMIT 5""",
            [now - TELEPORT_CLAIM_TIMEOUT, *params],
        ).fetchall()
        if not rows:
            return []
        ids = [int(r["id"]) for r in rows]
        marks = ",".join("?" for _ in ids)
        conn.execute(
            f"UPDATE teleport_orders SET delivered_gsid = ?, delivered_at = ? WHERE id IN ({marks})",
            [gsid, now, *ids],
        )
        return [self.teleport_order_public(r) for r in rows]

    def teleport_insert(
        self,
        conn: sqlite3.Connection,
        now: int,
        target_user: str,
        target_player_id: str,
        place: str,
        job: str,
        mode: str,
        direct: bool,
        reason: str,
    ) -> int:
        cur = conn.execute(
            """INSERT INTO teleport_orders
               (target_user, target_player_id, place_id, job_id, direct, server_mode, reason, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (target_user, target_player_id, place, job, 1 if direct else 0, mode, reason, now),
        )
        conn.execute(
            """DELETE FROM teleport_orders WHERE acked_at > 0 AND acked_at < ?
               OR delivered_at > 0 AND delivered_at < ?""",
            (now - PRESENCE_KEEP, now - PRESENCE_KEEP),
        )
        conn.execute(
            """DELETE FROM teleport_orders WHERE id NOT IN (
               SELECT id FROM teleport_orders ORDER BY id DESC LIMIT ?)""",
            (MAX_TELEPORT_ORDERS,),
        )
        return int(cur.lastrowid)

    def teleport_after_roll(
        self,
        conn: sqlite3.Connection,
        now: int,
        user: sqlite3.Row | None,
        gsid: str,
        player_id: str = "",
    ) -> list[dict]:
        """Advance the armed target counter; on the roll that reaches rollN, queue a launch."""
        st = conn.execute("SELECT * FROM teleport_state WHERE id = 1").fetchone()
        if st is None or not st["armed"]:
            return []
        uname = (user["username"] or "").strip() if user is not None else ""
        pid = normalize_player_code(player_id)
        if not PLAYER_ID_RE.match(pid):
            pid = ""
        target_pid = normalize_player_code(st["target_player_id"])
        target = (st["target_user"] or "").strip()
        if target_pid:
            if pid != target_pid:
                return []
        else:
            if user is None or not uname:
                return []
            if target and target.lower() != uname.lower():
                return []
        roll_n = max(1, min(99, int(st["roll_n"] or 1)))
        done = int(st["done"] or 0) + 1
        if done < roll_n:
            conn.execute(
                "UPDATE teleport_state SET done = ?, updated_at = ? WHERE id = 1",
                (done, now),
            )
            return []
        conn.execute(
            "UPDATE teleport_state SET done = ?, armed = 0, fired_at = ?, updated_at = ? WHERE id = 1",
            (roll_n, now, now),
        )
        place = str(st["place_id"] or "")
        job = str(st["job_id"] or "")
        mode = str(st["server_mode"] or "new")
        if (
            not re.match(r"^\d{5,25}$", place)
            or (job and not re.match(r"^[A-Za-z0-9_-]{1,64}$", job))
            or (mode == "normal" and not job)
        ):
            return []
        self.teleport_insert(
            conn, now, uname, target_pid, place, job, mode, bool(st["direct"]), "roll"
        )
        return self.teleport_claim(conn, now, gsid, user, pid)

    def handle_admin_teleport(self, conn: sqlite3.Connection, data: dict) -> None:
        user = self.require_admin(conn)
        now = int(time.time())
        action = str(data.get("action") or "save").strip().lower()
        if action not in ("save", "arm", "disarm", "clear", "send"):
            raise ApiError(400, "Acción de teleport no válida.")
        raw_target = str(data.get("targetUser") or "").strip()
        raw_pid = str(data.get("targetPlayerId") or "").strip()
        st0 = self.teleport_state_public(conn)
        target, target_pid = self.teleport_target_pair(conn, raw_target, raw_pid)
        if action == "clear":
            target, target_pid = "", ""
        elif action == "save" and not raw_target and not raw_pid:
            # Saving only destination fields keeps the selected target.
            target, target_pid = st0["targetUser"], st0["targetPlayerId"]
        elif action in ("arm", "send") and not target and not target_pid:
            raise ApiError(400, "Selecciona un usuario registrado o un ID de dados como objetivo.")
        if action in ("clear", "disarm"):
            place, job, mode, roll_n, direct = self.teleport_settings({**st0, **data})
        else:
            place, job, mode, roll_n, direct = self.teleport_settings(data)
        if action == "save":
            if "armed" in data:
                armed = bool(data.get("armed"))
                done = 0
                armed_at = now if armed else 0
            else:
                armed = bool(st0["armed"])
                done = int(st0["done"] or 0)
                armed_at = int(st0["armedAt"] or 0)
            fired_at = int(st0["firedAt"] or 0)
        elif action == "arm":
            armed, done, armed_at, fired_at = True, 0, now, 0
        else:
            armed, done, armed_at, fired_at = False, 0, 0, 0
        conn.execute(
            """UPDATE teleport_state SET
                 place_id = ?, job_id = ?, direct = ?, server_mode = ?, roll_n = ?,
                 target_user = ?, target_player_id = ?, armed = ?, done = ?,
                 armed_at = ?, fired_at = ?, updated_by = ?, updated_at = ?
               WHERE id = 1""",
            (
                place, job, 1 if direct else 0, mode, roll_n,
                target, target_pid, 1 if armed else 0, done, armed_at, fired_at,
                user["id"], now,
            ),
        )
        orders: list[dict] = []
        if action == "send":
            oid = self.teleport_insert(
                conn, now, target, target_pid, place, job, mode, direct, "manual"
            )
            row = conn.execute("SELECT * FROM teleport_orders WHERE id = ?", (oid,)).fetchone()
            orders.append(self.teleport_order_public(row))
        conn.commit()
        self.send_json(
            200,
            {"ok": True, "state": self.teleport_state_public(conn), "orders": orders},
        )

    def teleport_owns_pid(
        self,
        conn: sqlite3.Connection,
        gsid: str,
        user: sqlite3.Row | None,
        pid: str,
    ) -> bool:
        if not pid or not PLAYER_ID_RE.match(pid):
            return False
        if gsid and GSID_RE.match(gsid):
            own = conn.execute(
                "SELECT player_id FROM presence WHERE gsid = ?", (gsid,)
            ).fetchone()
            if own is not None and normalize_player_code(own["player_id"]) == pid:
                return True
        if user is not None:
            row = conn.execute(
                """SELECT 1 FROM presence p JOIN users u ON u.id = p.user_id
                   WHERE p.player_id = ? AND u.username = ? COLLATE NOCASE LIMIT 1""",
                (pid, (user["username"] or "").strip()),
            ).fetchone()
            if row is not None:
                return True
        return False

    def handle_teleport_ack(self, conn: sqlite3.Connection, data: dict) -> None:
        user = self.current_user(conn)
        now = int(time.time())
        try:
            oid = int(data.get("id"))
        except (TypeError, ValueError):
            raise ApiError(400, "Orden de teleport no válida.")
        row = conn.execute("SELECT * FROM teleport_orders WHERE id = ?", (oid,)).fetchone()
        if row is None:
            raise ApiError(404, "Orden de teleport no encontrada.")
        gsid = str(data.get("gsid") or "").strip()
        qpid = normalize_player_code(data.get("player_id"))
        if not self.teleport_owns_pid(conn, gsid, user, qpid):
            qpid = ""
            if GSID_RE.match(gsid):
                pr = conn.execute(
                    "SELECT player_id FROM presence WHERE gsid = ?", (gsid,)
                ).fetchone()
                if pr is not None:
                    qpid = normalize_player_code(pr["player_id"])
        target_pid = normalize_player_code(row["target_player_id"])
        uname = (user["username"] or "").strip() if user is not None else ""
        authorized = False
        if target_pid:
            authorized = bool(qpid) and qpid == target_pid and self.teleport_owns_pid(
                conn, gsid, user, qpid
            )
        elif uname:
            authorized = uname.lower() == (row["target_user"] or "").lower()
        if not authorized:
            self.send_json(200, {"ok": True, "acked": 0})
            return
        ok = 1 if data.get("ok") else 0
        via = str(data.get("via") or "")[:32]
        error = str(data.get("error") or "")[:300]
        cur = conn.execute(
            """UPDATE teleport_orders SET acked_at = ?, ok = ?, via = ?, error = ?
               WHERE id = ? AND acked_at = 0""",
            (now, ok, via, error, oid),
        )
        conn.commit()
        self.send_json(200, {"ok": True, "acked": cur.rowcount})

    def handle_admin_teleport_orders(self, conn: sqlite3.Connection) -> None:
        self.require_admin(conn)
        now = int(time.time())
        rows = conn.execute(
            """SELECT * FROM teleport_orders WHERE created_at >= ?
               ORDER BY id DESC LIMIT 100""",
            (now - PRESENCE_KEEP,),
        ).fetchall()
        self.send_json(
            200,
            {
                "ok": True,
                "now": now,
                "state": self.teleport_state_public(conn),
                "teleportOrders": [self.teleport_order_public(r) for r in rows],
            },
        )

    def handle_guest_reply(self, conn: sqlite3.Connection, data: dict) -> None:
        gsid = str(data.get("gsid") or "").strip()
        if not GSID_RE.match(gsid):
            raise ApiError(400, "Sesión de visitante no válida.")
        try:
            mid = int(data.get("id"))
        except (TypeError, ValueError):
            raise ApiError(400, "Pregunta no válida.")
        reply = str(data.get("reply") or "").strip()[:MAX_GUEST_REPLY]
        if not reply:
            raise ApiError(400, "Escribe una respuesta.")
        cur = conn.execute(
            "UPDATE admin_messages SET reply = ?, replied_at = ? WHERE id = ? AND gsid = ?",
            (reply, int(time.time()), mid, gsid),
        )
        conn.commit()
        if cur.rowcount == 0:
            raise ApiError(404, "Esa pregunta ya no existe.")
        self.send_json(200, {"ok": True})

    def handle_admin_message(self, conn: sqlite3.Connection, data: dict) -> None:
        admin = self.require_admin(conn)
        gsid = str(data.get("gsid") or "").strip()
        if not GSID_RE.match(gsid):
            raise ApiError(400, "Visitante no válido.")
        if conn.execute("SELECT 1 FROM presence WHERE gsid = ?", (gsid,)).fetchone() is None:
            raise ApiError(404, "Ese visitante ya no está en la página.")
        kind = str(data.get("kind") or "question").strip().lower()
        if kind not in ("question", "login"):
            raise ApiError(400, "Tipo de mensaje no válido.")
        text = str(data.get("text") or "").strip()[:MAX_ADMIN_MSG]
        if kind == "question" and not text:
            raise ApiError(400, "Escribe la pregunta.")
        if kind == "login" and not text:
            text = "El administrador te pide iniciar sesión para continuar."
        cur = conn.execute(
            """INSERT INTO admin_messages(gsid, kind, text, created_by, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (gsid, kind, text, admin["id"], int(time.time())),
        )
        conn.commit()
        self.send_json(
            200,
            {
                "ok": True,
                "message": {"id": cur.lastrowid, "gsid": gsid, "kind": kind, "text": text},
            },
        )

    def handle_admin_presence(self, conn: sqlite3.Connection) -> None:
        self.require_admin(conn)
        now = int(time.time())
        cutoff = now - PRESENCE_KEEP
        rows = conn.execute(
            """SELECT * FROM presence WHERE last_seen_at >= ?
               ORDER BY last_seen_at DESC LIMIT ?""",
            (cutoff, MAX_PRESENCE_LIST),
        ).fetchall()
        hidden_gsids = {
            r["key"].lower()
            for r in conn.execute(
                "SELECT key FROM admin_hidden WHERE kind = 'gsid'"
            ).fetchall()
        }
        hidden_users_rows = conn.execute(
            "SELECT key FROM admin_hidden WHERE kind = 'user' ORDER BY key"
        ).fetchall()
        hidden_users = {r["key"].lower() for r in hidden_users_rows}
        hidden_players_rows = conn.execute(
            "SELECT key FROM admin_hidden WHERE kind = 'player' ORDER BY key"
        ).fetchall()
        hidden_players = {r["key"].upper() for r in hidden_players_rows}
        visible_rows = []
        for r in rows:
            if (r["gsid"] or "").lower() in hidden_gsids:
                continue
            if (r["player_id"] or "").upper() in hidden_players:
                continue
            if r["user_id"]:
                uname = (r["username"] or "").lower()
                if not uname:
                    u = conn.execute(
                        "SELECT username FROM users WHERE id = ?", (r["user_id"],)
                    ).fetchone()
                    uname = (u["username"] or "").lower() if u is not None else ""
                if uname and uname in hidden_users:
                    continue
            visible_rows.append(r)
        rows = visible_rows
        gsids = [r["gsid"] for r in rows]
        msgs_by: dict[str, list[dict]] = {}
        if gsids:
            placeholders = ",".join("?" for _ in gsids)
            msg_rows = conn.execute(
                f"""SELECT * FROM admin_messages WHERE gsid IN ({placeholders})
                    ORDER BY id DESC LIMIT 500""",
                gsids,
            ).fetchall()
            for m in msg_rows:
                msgs_by.setdefault(m["gsid"], []).append(
                    {
                        "id": m["id"],
                        "kind": m["kind"],
                        "text": m["text"],
                        "reply": m["reply"] or "",
                        "createdAt": m["created_at"],
                        "deliveredAt": m["delivered_at"],
                        "repliedAt": m["replied_at"],
                    }
                )
        guests: list[dict] = []
        users: list[dict] = []
        for r in rows:
            geo = geo_cached(conn, r["ip"])
            item = {
                "gsid": r["gsid"],
                "ip": r["ip"],
                "city": geo.get("city") or "",
                "region": geo.get("region") or "",
                "country": geo.get("country") or "",
                "countryCode": geo.get("country_code") or "",
                "userAgent": r["user_agent"] or "",
                "page": r["page"] or "",
                "playerId": r["player_id"] or "",
                "firstSeenAt": r["first_seen_at"],
                "lastSeenAt": r["last_seen_at"],
                "online": (now - int(r["last_seen_at"])) <= PRESENCE_ONLINE,
                "messages": msgs_by.get(r["gsid"], []),
            }
            if r["user_id"]:
                item["userId"] = r["user_id"]
                item["username"] = r["username"] or ""
                item["email"] = r["email"] or ""
                users.append(item)
            else:
                guests.append(item)
        # Online rows first, then most recently seen.
        guests.sort(key=lambda x: (not x["online"], -x["lastSeenAt"]))
        users.sort(key=lambda x: (not x["online"], -x["lastSeenAt"]))
        recent_orders = conn.execute(
            """SELECT * FROM teleport_orders WHERE created_at >= ?
               ORDER BY id DESC LIMIT 50""",
            (now - PRESENCE_KEEP,),
        ).fetchall()
        self.send_json(
            200,
            {
                "ok": True,
                "now": now,
                "onlineSeconds": PRESENCE_ONLINE,
                "guests": guests,
                "users": users,
                "hiddenUsers": [r["key"] for r in hidden_users_rows],
                "hiddenPlayers": [r["key"] for r in hidden_players_rows],
                "teleportState": self.teleport_state_public(conn),
                "teleportOrders": [self.teleport_order_public(r) for r in recent_orders],
            },
        )

    def handle_admin_panel_lookup(self, conn: sqlite3.Connection, qs: dict) -> None:
        """Admin lookup by registered user ID/name or by dice player ID, with IP and last rolls."""
        self.require_admin(conn)
        now = int(time.time())
        raw_player = self._q1(qs, "playerId")
        raw_user = self._q1(qs, "username")
        if not raw_player and not raw_user:
            raw_user = self._q1(qs, "q") or self._q1(qs, "id")
        if raw_player:
            pid = normalize_player_code(raw_player)
            if not PLAYER_ID_RE.match(pid):
                raise ApiError(400, "ID de dados inválido (8 letras o números, sin guiones).")
            prow = conn.execute(
                "SELECT * FROM players WHERE player_id = ?", (pid,)
            ).fetchone()
            if prow is None:
                raise ApiError(404, "Ese ID de dados no existe todavía. Que tire una vez o revisa el ID.")
            self.send_json(200, {"ok": True, "target": self.admin_panel_player(conn, prow, now)})
            return
        if raw_user:
            urow = None
            if re.fullmatch(r"\d{1,10}", raw_user):
                urow = conn.execute(
                    "SELECT id, username, email, is_admin, created_at FROM users WHERE id = ?",
                    (int(raw_user),),
                ).fetchone()
            if urow is None:
                urow = conn.execute(
                    "SELECT id, username, email, is_admin, created_at FROM users WHERE username = ? COLLATE NOCASE",
                    (raw_user,),
                ).fetchone()
            if urow is not None:
                self.send_json(200, {"ok": True, "target": self.admin_panel_user(conn, urow, now)})
                return
            norm = normalize_player_code(raw_user)
            if PLAYER_ID_RE.match(norm):
                prow = conn.execute(
                    "SELECT * FROM players WHERE player_id = ?", (norm,)
                ).fetchone()
                if prow is not None:
                    self.send_json(
                        200, {"ok": True, "target": self.admin_panel_player(conn, prow, now)}
                    )
                    return
            raise ApiError(404, "Ese usuario o ID de dados no existe.")
        if not raw_user:
            raise ApiError(400, "Pon un usuario o un ID de dados.")

    @staticmethod
    def _q1(qs: dict, name: str) -> str:
        vals = qs.get(name) or [""]
        return str(vals[0] if vals else "").strip()

    def admin_panel_player(
        self, conn: sqlite3.Connection, prow: sqlite3.Row, now: int
    ) -> dict:
        pid = prow["player_id"]
        pres = conn.execute(
            """SELECT * FROM presence WHERE player_id = ?
               ORDER BY last_seen_at DESC LIMIT 20""",
            (pid,),
        ).fetchall()
        latest = pres[0] if pres else None
        ip = (latest["ip"] if latest is not None else "") or (prow["ip"] or "")
        geo = geo_cached(conn, ip)
        owner = self.teleport_player_owner(conn, pid)
        devices = []
        for r in pres:
            g = geo_cached(conn, r["ip"])
            devices.append(
                {
                    "gsid": r["gsid"],
                    "ip": r["ip"] or "",
                    "username": r["username"] or "",
                    "userId": r["user_id"],
                    "city": g.get("city") or "",
                    "region": g.get("region") or "",
                    "country": g.get("country") or "",
                    "countryCode": g.get("country_code") or "",
                    "online": (now - int(r["last_seen_at"])) <= PRESENCE_ONLINE,
                    "lastSeenAt": r["last_seen_at"],
                }
            )
        online = any(d["online"] for d in devices)
        rolls = conn.execute(
            "SELECT * FROM rolls WHERE player_id = ? ORDER BY id DESC LIMIT 5", (pid,)
        ).fetchall()
        total = conn.execute(
            "SELECT COUNT(*) FROM rolls WHERE player_id = ?", (pid,)
        ).fetchone()[0]
        return {
            "kind": "player",
            "key": pid,
            "playerId": pid,
            "username": owner,
            "ip": ip,
            "location": self._geo_label(geo),
            "city": geo.get("city") or "",
            "region": geo.get("region") or "",
            "country": geo.get("country") or "",
            "countryCode": geo.get("country_code") or "",
            "online": online,
            "lastSeenAt": latest["last_seen_at"] if latest is not None else int(prow["last_seen_at"] or 0),
            "rollCount": int(total),
            "recentRolls": [self._panel_roll(r) for r in rolls],
            "devices": devices,
            "canTeleport": True,
        }

    def admin_panel_user(
        self, conn: sqlite3.Connection, urow: sqlite3.Row, now: int
    ) -> dict:
        uid = int(urow["id"])
        uname = urow["username"] or ""
        pres = conn.execute(
            "SELECT * FROM presence WHERE user_id = ? ORDER BY last_seen_at DESC LIMIT 20",
            (uid,),
        ).fetchall()
        latest = pres[0] if pres else None
        ip = ""
        for r in pres:
            if r["ip"]:
                ip = r["ip"]
                break
        geo = geo_cached(conn, ip)
        pids: list[str] = []
        for r in pres:
            p = normalize_player_code(r["player_id"])
            if PLAYER_ID_RE.match(p) and p not in pids:
                pids.append(p)
        devices = []
        for r in pres:
            g = geo_cached(conn, r["ip"])
            devices.append(
                {
                    "gsid": r["gsid"],
                    "ip": r["ip"] or "",
                    "playerId": r["player_id"] or "",
                    "city": g.get("city") or "",
                    "region": g.get("region") or "",
                    "country": g.get("country") or "",
                    "countryCode": g.get("country_code") or "",
                    "online": (now - int(r["last_seen_at"])) <= PRESENCE_ONLINE,
                    "lastSeenAt": r["last_seen_at"],
                }
            )
        online = any(d["online"] for d in devices)
        rolls: list[dict] = []
        total = 0
        for pid in pids[:3]:
            rows = conn.execute(
                "SELECT * FROM rolls WHERE player_id = ? ORDER BY id DESC LIMIT 5", (pid,)
            ).fetchall()
            rolls.extend(self._panel_roll(r) for r in rows)
            total += int(
                conn.execute(
                    "SELECT COUNT(*) FROM rolls WHERE player_id = ?", (pid,)
                ).fetchone()[0]
            )
        rolls.sort(key=lambda x: x["at"], reverse=True)
        main_pid = pids[0] if pids else ""
        return {
            "kind": "user",
            "key": uname,
            "username": uname,
            "userId": uid,
            "email": urow["email"] or "",
            "isAdmin": bool(urow["is_admin"]),
            "playerId": main_pid,
            "playerIds": pids,
            "ip": ip,
            "location": self._geo_label(geo),
            "city": geo.get("city") or "",
            "region": geo.get("region") or "",
            "country": geo.get("country") or "",
            "countryCode": geo.get("country_code") or "",
            "online": online,
            "lastSeenAt": latest["last_seen_at"] if latest is not None else 0,
            "rollCount": total,
            "recentRolls": rolls[:5],
            "devices": devices,
            "canTeleport": True,
        }

    @staticmethod
    def _geo_label(geo: dict) -> str:
        parts = [
            str(geo.get("city") or "").strip(),
            str(geo.get("region") or "").strip(),
            str(geo.get("country") or "").strip(),
        ]
        return ", ".join(p for p in parts if p)

    @staticmethod
    def _panel_roll(row: sqlite3.Row) -> dict:
        try:
            values = json.loads(row["values_json"])
        except (TypeError, ValueError):
            values = []
        return {
            "id": int(row["id"]),
            "type": row["roll_type"] or "",
            "values": values if isinstance(values, list) else [],
            "gameId": row["game_id"] or "",
            "at": int(row["created_at"] or 0),
        }

    def handle_admin_panel_remove(self, conn: sqlite3.Connection, qs: dict) -> None:
        """Remove a person/device/player row from the admin panel (the X action)."""
        self.require_admin(conn)
        kind = self._q1(qs, "kind").lower()
        key = self._q1(qs, "key")
        if kind == "user":
            if not key:
                raise ApiError(400, "Usuario no válido.")
            u = conn.execute(
                "SELECT id, username FROM users WHERE username = ? COLLATE NOCASE", (key,)
            ).fetchone()
            if u is None:
                raise ApiError(404, "Ese usuario no está registrado.")
            gsids = [
                r["gsid"]
                for r in conn.execute(
                    """SELECT gsid FROM presence WHERE user_id = ?
                       OR lower(username) = lower(?)""",
                    (u["id"], u["username"]),
                ).fetchall()
            ]
            if gsids:
                marks = ",".join("?" for _ in gsids)
                conn.execute(f"DELETE FROM admin_messages WHERE gsid IN ({marks})", gsids)
            conn.execute(
                "DELETE FROM presence WHERE user_id = ? OR lower(username) = lower(?)",
                (u["id"], u["username"]),
            )
            conn.execute(
                """INSERT INTO admin_hidden(kind, key, created_at) VALUES ('user', ?, ?)
                   ON CONFLICT(kind, key) DO UPDATE SET created_at = excluded.created_at""",
                (u["username"], int(time.time())),
            )
        elif kind == "gsid":
            if not GSID_RE.match(key):
                raise ApiError(400, "Visitante no válido.")
            conn.execute("DELETE FROM admin_messages WHERE gsid = ?", (key,))
            conn.execute("DELETE FROM presence WHERE gsid = ?", (key,))
            conn.execute(
                """INSERT INTO admin_hidden(kind, key, created_at) VALUES ('gsid', ?, ?)
                   ON CONFLICT(kind, key) DO UPDATE SET created_at = excluded.created_at""",
                (key, int(time.time())),
            )
        elif kind == "player":
            pid = normalize_player_code(key)
            if not PLAYER_ID_RE.match(pid):
                raise ApiError(400, "ID de dados inválido.")
            gsids = [
                r["gsid"]
                for r in conn.execute(
                    "SELECT gsid FROM presence WHERE player_id = ?", (pid,)
                ).fetchall()
            ]
            if gsids:
                marks = ",".join("?" for _ in gsids)
                conn.execute(f"DELETE FROM admin_messages WHERE gsid IN ({marks})", gsids)
            conn.execute("DELETE FROM presence WHERE player_id = ?", (pid,))
            conn.execute(
                """INSERT INTO admin_hidden(kind, key, created_at) VALUES ('player', ?, ?)
                   ON CONFLICT(kind, key) DO UPDATE SET created_at = excluded.created_at""",
                (pid, int(time.time())),
            )
        else:
            raise ApiError(400, "Tipo de entrada no válido.")
        conn.commit()
        self.send_json(200, {"ok": True, "removed": {"kind": kind, "key": key}})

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

    def handle_add_roll(self, conn: sqlite3.Connection, data: dict) -> None:
        wanted = str(data.get("player_id") or data.get("id") or "").strip()
        if not wanted:
            wanted = self.headers.get("X-Player-Id", "").strip()
        player = self.resolve_player(conn, wanted=wanted, ip=self.client_ip(), create=True)
        roll_type, values, seal, game_id = self.validate_roll(data)
        raw_gsid = str(data.get("gsid") or "").strip()
        gsid = raw_gsid if GSID_RE.match(raw_gsid) else ""
        now = int(time.time())
        cur = conn.execute(
            "INSERT INTO rolls(player_id, roll_type, values_json, seal, game_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (player["player_id"], roll_type, json.dumps(values), seal, game_id, now),
        )
        # keep only the newest MAX_ROLLS_PER_PLAYER per player
        conn.execute(
            "DELETE FROM rolls WHERE player_id = ? AND id NOT IN ("
            "SELECT id FROM rolls WHERE player_id = ? ORDER BY id DESC LIMIT ?)",
            (player["player_id"], player["player_id"], MAX_ROLLS_PER_PLAYER),
        )
        teleport_orders = self.teleport_after_roll(
            conn, now, self.current_user(conn), gsid, player["player_id"]
        )
        conn.commit()
        row = conn.execute("SELECT * FROM rolls WHERE id = ?", (cur.lastrowid,)).fetchone()
        total = conn.execute(
            "SELECT COUNT(*) FROM rolls WHERE player_id = ?", (player["player_id"],)
        ).fetchone()[0]
        self.send_json(
            201,
            {
                "ok": True,
                "player": player_public(player),
                "roll": roll_public(row),
                "count": total,
                "teleports": teleport_orders,
            },
        )


def main() -> None:
    global PAGE
    if not PAGE.is_file():
        fallback = Path(r"C:\Users\pcdem\Downloads\BRAINROT BLOX – Roll Virtual Dice Online (1).html")
        if fallback.is_file():
            PAGE = fallback
    init_db()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"BRAINROT server on http://{HOST}:{PORT}  page={PAGE}  db={DB_PATH}", flush=True)
    print(
        f"BRAINROT discord webhook: {'active' if WEBHOOK_URL else 'off (set DISCORD_WEBHOOK_URL or add webhook.txt)'}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
