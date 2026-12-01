"""Exyu - social media analytics dashboard (Flask + SQLite + Chart.js)."""
import csv
import io
import os
import random
import sqlite3
import tempfile
from datetime import date, datetime, timedelta

from flask import Flask, Response, g, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PLATFORMS = ["Instagram", "YouTube", "TikTok"]
BASE_FOLLOWERS = {"Instagram": 12400, "YouTube": 8200, "TikTok": 4290}
MAX_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_IMPORT_ROWS = 5000
REQUIRED_COLUMNS = ["date", "followers", "reach", "views", "engagement"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL DEFAULT 'sample',
    platform TEXT NOT NULL,
    day TEXT NOT NULL,
    followers INTEGER NOT NULL,
    reach INTEGER NOT NULL,
    views INTEGER NOT NULL,
    engagement REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_metrics ON metrics (source, platform, day);
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    platform TEXT NOT NULL,
    likes INTEGER NOT NULL,
    comments INTEGER NOT NULL,
    shares INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS audience (
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    value INTEGER NOT NULL,
    position INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS competitors (
    name TEXT NOT NULL,
    followers INTEGER NOT NULL,
    engagement REAL NOT NULL
);
"""


# ----------------------------------------------------------------- database
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(g.db_path if "db_path" in g else DEFAULT_DB)
        g.db.row_factory = sqlite3.Row
    return g.db


DEFAULT_DB = os.environ.get("DATABASE_PATH", os.path.join(BASE_DIR, "instance", "exyu.db"))


def seed(db):
    """Fill empty tables with demo data (deterministic)."""
    if not db.execute("SELECT 1 FROM metrics LIMIT 1").fetchone():
        today = date.today()
        days = 90
        rows = []
        for platform in PLATFORMS:
            rnd = random.Random(platform)
            base = BASE_FOLLOWERS[platform]
            followers = base * 0.88
            for i in range(days):
                followers += base * 0.12 / days + rnd.uniform(-30, 30)
                reach = int(followers * rnd.uniform(0.18, 0.30))
                views = int(reach * rnd.uniform(2.4, 3.2))
                engagement = round(rnd.uniform(5.5, 9.0), 2)
                day = (today - timedelta(days=days - 1 - i)).isoformat()
                rows.append(("sample", platform, day, int(followers), reach, views, engagement))
        db.executemany(
            "INSERT INTO metrics (source, platform, day, followers, reach, views, engagement)"
            " VALUES (?,?,?,?,?,?,?)", rows)

    if not db.execute("SELECT 1 FROM posts LIMIT 1").fetchone():
        rnd = random.Random(7)
        topics = ["Behind the scenes", "Product launch", "Tips & tricks", "Q&A session",
                  "Day in the life", "Tutorial", "Giveaway", "Trend remix", "Case study",
                  "Team story", "Reel challenge", "Live recap"]
        posts = []
        for i, title in enumerate(topics):
            likes = rnd.randint(500, 9000)
            posts.append((title, PLATFORMS[i % 3], likes,
                          likes // rnd.randint(8, 20), likes // rnd.randint(10, 30)))
        db.executemany(
            "INSERT INTO posts (title, platform, likes, comments, shares) VALUES (?,?,?,?,?)", posts)

    if not db.execute("SELECT 1 FROM audience LIMIT 1").fetchone():
        data = {
            "age": {"13-17": 6, "18-24": 34, "25-34": 38, "35-44": 14, "45+": 8},
            "location": {"India": 46, "USA": 18, "UK": 9, "UAE": 7, "Canada": 6, "Other": 14},
            "hours": {str(h): v for h, v in enumerate(
                [2, 1, 1, 1, 2, 4, 7, 10, 12, 11, 10, 12, 14, 13, 12, 13, 15, 18, 22, 25, 21, 14, 8, 4])},
        }
        rows = [(kind, label, value, pos)
                for kind, items in data.items()
                for pos, (label, value) in enumerate(items.items())]
        db.executemany("INSERT INTO audience (kind, label, value, position) VALUES (?,?,?,?)", rows)

    if not db.execute("SELECT 1 FROM competitors LIMIT 1").fetchone():
        db.executemany("INSERT INTO competitors (name, followers, engagement) VALUES (?,?,?)", [
            ("You", 24890, 7.8), ("Rival A", 31200, 5.9),
            ("Rival B", 18700, 8.4), ("Rival C", 12100, 6.2)])
    db.commit()


# ------------------------------------------------------------------ helpers
def pct(new, old):
    return round((new - old) / old * 100, 1) if old else 0.0


def has_import(db):
    return db.execute("SELECT 1 FROM metrics WHERE source = 'import' LIMIT 1").fetchone() is not None


def get_series(db, platform, days):
    """Daily rows (oldest first). Imported data, when present, replaces the sample data."""
    source = "import" if has_import(db) else "sample"
    sql = ("SELECT day, SUM(followers) AS followers, SUM(reach) AS reach, SUM(views) AS views,"
           " AVG(engagement) AS engagement FROM metrics WHERE source = ?")
    args = [source]
    if source == "sample" and platform != "all":
        sql += " AND platform = ?"
        args.append(platform)
    sql += " GROUP BY day ORDER BY day DESC LIMIT ?"
    args.append(days)
    rows = db.execute(sql, args).fetchall()
    return [{"date": r["day"], "followers": int(r["followers"]), "reach": int(r["reach"]),
             "views": int(r["views"]), "engagement": round(r["engagement"], 2)}
            for r in reversed(rows)]


def query_params():
    platform = request.args.get("platform", "all")
    if platform not in PLATFORMS:
        platform = "all"
    try:
        days = int(request.args.get("days", 30))
    except (TypeError, ValueError):
        days = 30
    return platform, min(max(days, 1), 365)


def parse_import(text):
    """Validate CSV text and return rows ready for insertion. Raises ValueError."""
    reader = csv.DictReader(io.StringIO(text))
    fields = [(f or "").strip().lower() for f in (reader.fieldnames or [])]
    missing = [c for c in REQUIRED_COLUMNS if c not in fields]
    if missing:
        raise ValueError("Missing column(s): " + ", ".join(missing))
    out = []
    for n, raw in enumerate(reader, start=2):  # row 1 is the header
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        if not any(row.values()):
            continue
        try:
            day = datetime.strptime(row["date"], "%Y-%m-%d").date().isoformat()
            followers = int(row["followers"].replace(",", ""))
            reach = int(row["reach"].replace(",", ""))
            views = int(row["views"].replace(",", ""))
            engagement = float(row["engagement"])
        except ValueError:
            raise ValueError(f"Row {n}: invalid value (date must be YYYY-MM-DD, others numeric)")
        if min(followers, reach, views) < 0 or engagement < 0:
            raise ValueError(f"Row {n}: numbers cannot be negative")
        out.append(("import", "Imported", day, followers, reach, views, engagement))
        if len(out) > MAX_IMPORT_ROWS:
            raise ValueError(f"Too many rows (max {MAX_IMPORT_ROWS})")
    if not out:
        raise ValueError("The CSV has no data rows")
    return out


# --------------------------------------------------------------- app factory
def create_app(db_path=None):
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
    app.json.sort_keys = False
    if db_path is not None:
        path = db_path
    elif os.environ.get("DATABASE_PATH"):
        path = os.environ["DATABASE_PATH"]
    elif os.environ.get("VERCEL"):
        path = os.path.join(tempfile.gettempdir(), "exyu.db")
    else:
        path = DEFAULT_DB
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)

    @app.before_request
    def _bind_db():
        g.db_path = path

    @app.teardown_appcontext
    def _close_db(_exc):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    with app.app_context():
        g.db_path = path
        db = get_db()
        db.executescript(SCHEMA)
        seed(db)

    @app.errorhandler(HTTPException)
    def _http_error(e):
        if request.path.startswith("/api/"):
            return jsonify(ok=False, error=e.description), e.code
        return e

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/api/overview")
    def overview():
        db = get_db()
        platform, days = query_params()
        r = get_series(db, platform, days)
        imported = has_import(db)
        if not r:
            zero = [0, 0.0]
            return jsonify(series=[], imported=imported, platforms=[],
                           kpis={"followers": zero, "reach": zero, "engagement": zero, "views": zero})
        h = max(len(r) // 2, 1)
        total = lambda k, s: sum(x[k] for x in s)
        avg = lambda s: sum(x["engagement"] for x in s) / max(len(s), 1)
        kpis = {
            "followers": [r[-1]["followers"], pct(r[-1]["followers"], r[0]["followers"])],
            "reach": [total("reach", r), pct(total("reach", r[h:]), total("reach", r[:h]))],
            "engagement": [round(avg(r), 2), pct(avg(r[h:]), avg(r[:h]))],
            "views": [total("views", r), pct(total("views", r[h:]), total("views", r[:h]))],
        }
        if imported:
            platforms = [{"name": "Imported", "followers": r[-1]["followers"],
                          "growth": pct(r[-1]["followers"], r[0]["followers"])}]
        else:
            platforms = []
            for name in PLATFORMS:
                s = get_series(db, name, days)
                if s:
                    platforms.append({"name": name, "followers": s[-1]["followers"],
                                      "growth": pct(s[-1]["followers"], s[0]["followers"])})
        return jsonify(series=r, kpis=kpis, platforms=platforms, imported=imported)

    @app.route("/api/posts")
    def posts():
        platform, _ = query_params()
        q = request.args.get("q", "").strip().lower()[:100]
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        sql = "SELECT title, platform, likes, comments, shares FROM posts WHERE LOWER(title) LIKE ? ESCAPE '\\'"
        args = [like]
        if platform != "all":
            sql += " AND platform = ?"
            args.append(platform)
        sql += " ORDER BY likes DESC"
        return jsonify([dict(r) for r in get_db().execute(sql, args).fetchall()])

    @app.route("/api/audience")
    def audience():
        db = get_db()
        out = {}
        for kind in ("age", "location", "hours"):
            rows = db.execute(
                "SELECT label, value FROM audience WHERE kind = ? ORDER BY position", (kind,)).fetchall()
            out[kind] = [{"label": r["label"], "value": r["value"]} for r in rows]
        return jsonify(out)

    @app.route("/api/competitors")
    def competitors():
        rows = get_db().execute("SELECT name, followers, engagement FROM competitors").fetchall()
        return jsonify([dict(r) for r in rows])

    @app.route("/api/export.csv")
    def export():
        platform, days = query_params()
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=REQUIRED_COLUMNS)
        writer.writeheader()
        writer.writerows(get_series(get_db(), platform, days))
        return Response(buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=exyu.csv"})

    @app.route("/api/import", methods=["POST"])
    def import_csv():
        file = request.files.get("file")
        if not file or not file.filename:
            return jsonify(ok=False, error="No file uploaded"), 400
        try:
            text = file.read().decode("utf-8-sig")
        except UnicodeDecodeError:
            return jsonify(ok=False, error="File must be UTF-8 text (CSV)"), 400
        try:
            rows = parse_import(text)
        except (ValueError, csv.Error) as e:
            return jsonify(ok=False, error=str(e)), 400
        db = get_db()
        with db:
            db.execute("DELETE FROM metrics WHERE source = 'import'")
            db.executemany(
                "INSERT INTO metrics (source, platform, day, followers, reach, views, engagement)"
                " VALUES (?,?,?,?,?,?,?)", rows)
        return jsonify(ok=True, rows=len(rows))

    @app.route("/api/reset", methods=["POST"])
    def reset():
        db = get_db()
        with db:
            db.execute("DELETE FROM metrics WHERE source = 'import'")
        return jsonify(ok=True)

    return app


app = create_app()
if __name__ == "__main__":
    app.run(debug=True)
