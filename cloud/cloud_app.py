"""Cloud dashboard server.

Edge devices (your laptop running app.py) send events and status here.
People open the website, log in, and see every site.
"""
import csv, hmac, io, json, math, os, re, secrets, sqlite3, time
from collections import deque
from datetime import datetime, timezone, timedelta
from functools import wraps

from flask import (Flask, Response, abort, g, jsonify, redirect, request,
                   send_from_directory, session)

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("DATA_DIR", os.path.join(BASE, "data"))
SNAPS, FRAMES = os.path.join(DATA, "snapshots"), os.path.join(DATA, "frames")
DB = os.path.join(DATA, "cloud.db")
API_KEY = os.environ.get("API_KEY", "")
PASSWORD = os.environ.get("DASH_PASSWORD", "")
MAX_EVENTS = int(os.environ.get("MAX_EVENTS", "3000"))
ONLINE_WITHIN = 40            # seconds without a heartbeat -> offline
LEVELS = ("CAUTION", "HIGH RISK")
SITE_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
UID_RE = re.compile(r"^[A-Za-z0-9]{8,64}$")

for folder in (SNAPS, FRAMES):
    os.makedirs(folder, exist_ok=True)

SCHEMA = """
CREATE TABLE IF NOT EXISTS sites (
  id TEXT PRIMARY KEY, name TEXT, last_seen REAL, status TEXT);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT UNIQUE, site TEXT, ts REAL,
  location TEXT, level TEXT, objects TEXT, ttc REAL, snapshot INTEGER);
CREATE INDEX IF NOT EXISTS ev_ts ON events(ts);
CREATE INDEX IF NOT EXISTS ev_site ON events(site, ts);
"""
with sqlite3.connect(DB) as _c:
    _c.executescript(SCHEMA)
    _c.execute("PRAGMA journal_mode=WAL")


def _secret_key():
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    path = os.path.join(DATA, "secret.key")      # kept so logins survive restarts
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    with open(path) as f:
        return f.read().strip()


app = Flask(__name__, static_folder="static", static_url_path="/assets")
app.secret_key = _secret_key()
app.config.update(
    MAX_CONTENT_LENGTH=3 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("INSECURE_COOKIES") != "1",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
)

CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data:; connect-src 'self'; form-action 'self'; "
       "frame-ancestors 'none'; base-uri 'none'")


@app.after_request
def headers(resp):
    resp.headers["Content-Security-Policy"] = CSP
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.before_request
def configured():
    if not API_KEY or not PASSWORD:
        return Response("Server not configured: set API_KEY and DASH_PASSWORD.",
                        503, mimetype="text/plain")


@app.errorhandler(400)
@app.errorhandler(413)
def bad(err):
    return jsonify(error=getattr(err, "description", "bad request")), err.code


# ---------------------------------------------------------------- helpers
def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB, timeout=10)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_):
    conn = g.pop("db", None)
    if conn:
        conn.close()


def clean(value, limit):
    return "".join(ch for ch in str(value or "")[:limit] if ch.isprintable())


def num(value, default=0.0, lo=-1e9, hi=1e9):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return default
    return default if math.isnan(value) else min(max(value, lo), hi)


def csv_safe(text):
    text = str(text)
    return "'" + text if text[:1] in "=+-@\t\r" else text


def require_key(fn):
    @wraps(fn)
    def inner(*a, **k):
        sent = request.headers.get("X-API-Key", "")
        if not hmac.compare_digest(sent.encode(), API_KEY.encode()):
            return jsonify(error="invalid api key"), 401
        return fn(*a, **k)
    return inner


def login_required(fn):
    @wraps(fn)
    def inner(*a, **k):
        if not session.get("ok"):
            if request.path.startswith(("/api/", "/snap/")):
                return jsonify(error="login required"), 401
            return redirect("/login")
        return fn(*a, **k)
    return inner


def read_meta():
    try:
        meta = json.loads(request.form.get("meta", ""))
    except ValueError:
        abort(400, "meta must be JSON")
    if not isinstance(meta, dict):
        abort(400, "meta must be an object")
    return meta


def read_jpeg(field):
    upload = request.files.get(field)
    if not upload:
        return None
    data = upload.read(2_000_000)
    return data if data[:3] == b"\xff\xd8\xff" else None


def save_file(folder, name, data):
    final = os.path.join(folder, name)
    tmp = final + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, final)


_ingested = 0


def prune():
    """Keep the newest MAX_EVENTS events and delete older photos."""
    conn = db()
    total = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    if total <= MAX_EVENTS:
        return
    old = conn.execute("SELECT id, uid, snapshot FROM events ORDER BY ts ASC LIMIT ?",
                       (total - MAX_EVENTS + 100,)).fetchall()
    for row in old:
        if row["snapshot"]:
            try:
                os.remove(os.path.join(SNAPS, row["uid"] + ".jpg"))
            except OSError:
                pass
    conn.executemany("DELETE FROM events WHERE id=?", [(r["id"],) for r in old])
    conn.commit()


# ---------------------------------------------------------------- ingest
@app.post("/api/ingest/heartbeat")
@require_key
def ingest_heartbeat():
    meta = read_meta()
    site = str(meta.get("site_id", ""))
    if not SITE_RE.match(site):
        return jsonify(error="bad site_id"), 400
    s = meta.get("status") if isinstance(meta.get("status"), dict) else {}
    ttc = s.get("ttc")
    status = dict(
        running=bool(s.get("running")), level=int(num(s.get("level"), 0, 0, 2)),
        fps=round(num(s.get("fps"), 0, 0, 1000), 1),
        peds=int(num(s.get("peds"), 0, 0, 10000)),
        vehicles=int(num(s.get("vehicles"), 0, 0, 10000)),
        ttc=None if ttc is None else round(num(ttc, 0, 0, 1000), 1),
        high_count=int(num(s.get("high_count"), 0, 0, 10**9)),
        caution_count=int(num(s.get("caution_count"), 0, 0, 10**9)))
    name = clean(meta.get("name"), 60) or site
    conn = db()
    conn.execute(
        "INSERT INTO sites(id,name,last_seen,status) VALUES(?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET name=excluded.name, "
        "last_seen=excluded.last_seen, status=excluded.status",
        (site, name, time.time(), json.dumps(status)))
    conn.commit()
    frame = read_jpeg("frame")
    if frame:
        save_file(FRAMES, site + ".jpg", frame)
    return jsonify(ok=True)


@app.post("/api/ingest/event")
@require_key
def ingest_event():
    global _ingested
    meta = read_meta()
    site, uid = str(meta.get("site_id", "")), str(meta.get("uid", ""))
    if not SITE_RE.match(site) or not UID_RE.match(uid):
        return jsonify(error="bad site_id or uid"), 400
    level = meta.get("level")
    if level not in LEVELS:
        return jsonify(error="bad level"), 400
    now = time.time()
    ts = num(meta.get("ts"), now, 0, 4e9)
    if not now - 7 * 86400 < ts < now + 3600:      # wrong laptop clock
        ts = now
    ttc = meta.get("ttc")
    photo = read_jpeg("snapshot")
    name = clean(meta.get("location"), 60) or site
    conn = db()
    conn.execute("INSERT OR IGNORE INTO sites(id,name,last_seen,status) VALUES(?,?,0,'{}')",
                 (site, name))
    conn.execute(
        "INSERT OR IGNORE INTO events(uid,site,ts,location,level,objects,ttc,snapshot) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (uid, site, ts, name, level, clean(meta.get("objects"), 80),
         None if ttc is None else num(ttc, 0, 0, 1000), 1 if photo else 0))
    conn.commit()
    if photo:
        save_file(SNAPS, uid + ".jpg", photo)
    _ingested += 1
    if _ingested % 50 == 0:
        prune()
    return jsonify(ok=True)


# ---------------------------------------------------------------- login
_fails, _all_fails = {}, deque()


def locked(ip):
    now = time.time()
    mine = _fails.setdefault(ip, deque())
    for q in (mine, _all_fails):
        while q and now - q[0] > 300:
            q.popleft()
    return len(mine) >= 5 or len(_all_fails) >= 30


def login_page(error=""):
    with open(os.path.join(BASE, "static", "login.html"), encoding="utf-8") as f:
        return Response(f.read().replace("<!--ERROR-->", error), mimetype="text/html")


@app.get("/login")
def login_form():
    return login_page()


@app.post("/login")
def login_submit():
    ip = request.remote_addr or "?"
    if locked(ip):
        return login_page("Too many attempts. Wait 5 minutes."), 429
    sent = request.form.get("password", "")
    if hmac.compare_digest(sent.encode(), PASSWORD.encode()):
        session.clear()
        session["ok"] = True
        session.permanent = True
        return redirect("/")
    _fails.setdefault(ip, deque()).append(time.time())
    _all_fails.append(time.time())
    return login_page("Wrong password."), 401


@app.post("/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


# ---------------------------------------------------------------- dashboard
@app.get("/")
@login_required
def index():
    return send_from_directory(os.path.join(BASE, "static"), "dashboard.html")


@app.get("/api/sites")
@login_required
def api_sites():
    now, out = time.time(), []
    for row in db().execute("SELECT * FROM sites ORDER BY name"):
        age = now - (row["last_seen"] or 0)
        status = json.loads(row["status"] or "{}")
        out.append(dict(id=row["id"], name=row["name"], age=int(age),
                        online=row["last_seen"] > 0 and age <= ONLINE_WITHIN, **status))
    return jsonify(out)


def event_filter():
    where, args = [], []
    site = request.args.get("site", "")
    if SITE_RE.match(site):
        where.append("site=?")
        args.append(site)
    level = request.args.get("level", "")
    if level in LEVELS:
        where.append("level=?")
        args.append(level)
    return (" WHERE " + " AND ".join(where)) if where else "", args


@app.get("/api/events")
@login_required
def api_events():
    where, args = event_filter()
    limit = int(num(request.args.get("limit"), 100, 1, 500))
    rows = db().execute(
        f"SELECT uid,site,ts,location,level,objects,ttc,snapshot FROM events{where} "
        "ORDER BY ts DESC LIMIT ?", (*args, limit)).fetchall()
    return jsonify([dict(r) for r in rows])


@app.get("/api/stats")
@login_required
def api_stats():
    now = time.time()
    site = request.args.get("site", "")
    extra, args = ("", [])
    if SITE_RE.match(site):
        extra, args = " AND site=?", [site]
    hourly = [dict(caution=0, high=0) for _ in range(24)]
    rows = db().execute(
        "SELECT CAST((?-ts)/3600 AS INTEGER) AS b, level, COUNT(*) AS n FROM events "
        f"WHERE ts>?{extra} GROUP BY b, level", (now, now - 86400, *args))
    for r in rows:
        if 0 <= r["b"] < 24:
            hourly[23 - r["b"]]["high" if r["level"] == "HIGH RISK" else "caution"] += r["n"]
    total = db().execute(f"SELECT COUNT(*) FROM events WHERE 1=1{extra}", args).fetchone()[0]
    return jsonify(now=now, hourly=hourly, total=total,
                   high_24h=sum(h["high"] for h in hourly),
                   caution_24h=sum(h["caution"] for h in hourly))


@app.get("/api/frame/<site>")
@login_required
def api_frame(site):
    if not SITE_RE.match(site) or not os.path.exists(os.path.join(FRAMES, site + ".jpg")):
        abort(404)
    resp = send_from_directory(FRAMES, site + ".jpg", mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/snap/<uid>.jpg")
@login_required
def snap(uid):
    if not UID_RE.match(uid) or not os.path.exists(os.path.join(SNAPS, uid + ".jpg")):
        abort(404)
    return send_from_directory(SNAPS, uid + ".jpg", mimetype="image/jpeg")


@app.get("/events.csv")
@login_required
def events_csv():
    where, args = event_filter()
    rows = db().execute(
        f"SELECT site,ts,location,level,objects,ttc FROM events{where} ORDER BY ts DESC",
        args).fetchall()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["time_utc", "site", "location", "level", "objects", "ttc_s"])
    for r in rows:
        stamp = datetime.fromtimestamp(r["ts"], timezone.utc).isoformat(timespec="seconds")
        writer.writerow([stamp, csv_safe(r["site"]), csv_safe(r["location"]), r["level"],
                         csv_safe(r["objects"]), r["ttc"]])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=events.csv"})


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")))
