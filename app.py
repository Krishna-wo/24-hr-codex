import os
import math
import sqlite3
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from flask import Flask, jsonify, render_template, request, send_from_directory
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev")
app.config["DATABASE_URL"] = os.getenv("DATABASE_URL", "incidents.db")
UPLOAD_DIR = "uploads"
os.makedirs(UPLOAD_DIR, exist_ok=True)


def get_db():
    conn = sqlite3.connect(app.config["DATABASE_URL"])
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS incidents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                type TEXT NOT NULL,
                severity TEXT NOT NULL,
                description TEXT NOT NULL,
                photo_url TEXT,
                timestamp TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Active',
                votes INTEGER NOT NULL DEFAULT 0,
                verified INTEGER NOT NULL DEFAULT 0,
                resolved_at TEXT,
                alerted INTEGER NOT NULL DEFAULT 0
            )
            """
        )


def haversine_meters(lat1, lon1, lat2, lon2):
    r = 6371000
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def severity_order(value):
    return {"Critical": 3, "Medium": 2, "Low": 1}.get(value, 0)


def maybe_verify_incident(conn, incident_id, lat, lon, ts):
    window_start = (ts - timedelta(minutes=30)).isoformat()
    rows = conn.execute(
        "SELECT id, latitude, longitude FROM incidents WHERE timestamp >= ?",
        (window_start,),
    ).fetchall()
    matches = [r for r in rows if haversine_meters(lat, lon, r["latitude"], r["longitude"]) <= 200]
    if len(matches) >= 3:
        ids = [m["id"] for m in matches]
        q = ",".join("?" * len(ids))
        conn.execute(f"UPDATE incidents SET verified = 1 WHERE id IN ({q})", ids)


def maybe_escalate(conn):
    now = datetime.now(timezone.utc)
    threshold = (now - timedelta(hours=2)).isoformat()
    rows = conn.execute(
        """
        SELECT id FROM incidents
        WHERE severity = 'Critical'
          AND status != 'Resolved'
          AND timestamp <= ?
          AND alerted = 0
        """,
        (threshold,),
    ).fetchall()
    for row in rows:
        print(f"[NOTIFICATION] Critical incident #{row['id']} unresolved for more than 2 hours")
        conn.execute("UPDATE incidents SET alerted = 1 WHERE id = ?", (row["id"],))


def row_to_dict(row):
    d = dict(row)
    d["severity_rank"] = severity_order(d["severity"])
    d["estimated_response_time"] = {
        "Critical": "15-30 mins",
        "Medium": "30-60 mins",
        "Low": "1-2 hrs",
    }.get(d["severity"], "Unknown")
    return d


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/uploads/<path:filename>")
def uploads(filename):
    return send_from_directory(UPLOAD_DIR, filename)


@app.route("/api/report", methods=["POST"])
def report():
    form = request.form
    lat = float(form.get("latitude", 0))
    lon = float(form.get("longitude", 0))
    incident_type = form.get("type", "")
    severity = form.get("severity", "Low")
    description = form.get("description", "").strip()
    if not incident_type or not description:
        return jsonify({"error": "Missing required fields"}), 400

    photo_url = None
    file = request.files.get("photo")
    if file and file.filename:
        ext = os.path.splitext(file.filename)[1].lower() or ".jpg"
        filename = f"{uuid4().hex}{ext}"
        path = os.path.join(UPLOAD_DIR, filename)
        file.save(path)
        photo_url = f"/uploads/{filename}"

    now = datetime.now(timezone.utc)
    with get_db() as conn:
        cur = conn.execute(
            """
            INSERT INTO incidents (latitude, longitude, type, severity, description, photo_url, timestamp, status, votes)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'Active', 0)
            """,
            (lat, lon, incident_type, severity, description, photo_url, now.isoformat()),
        )
        incident_id = cur.lastrowid
        maybe_verify_incident(conn, incident_id, lat, lon, now)
        row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
    return jsonify(row_to_dict(row)), 201


@app.route("/api/incidents", methods=["GET"])
def get_incidents():
    with get_db() as conn:
        maybe_escalate(conn)
        rows = conn.execute("SELECT * FROM incidents").fetchall()
    incidents = [row_to_dict(r) for r in rows]
    incidents.sort(key=lambda x: (x["severity_rank"], x["timestamp"]), reverse=True)
    return jsonify(incidents)


@app.route("/api/map", methods=["GET"])
def map_data():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, latitude, longitude, type, severity, status, timestamp, verified FROM incidents"
        ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/incidents/<int:incident_id>/resolve", methods=["PATCH"])
def resolve_incident(incident_id):
    with get_db() as conn:
        conn.execute(
            "UPDATE incidents SET status = 'Resolved', resolved_at = ? WHERE id = ?",
            (datetime.now(timezone.utc).isoformat(), incident_id),
        )
        row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
    if not row:
        return jsonify({"error": "Not found"}), 404
    return jsonify(row_to_dict(row))


@app.route("/api/incidents/<int:incident_id>/under-response", methods=["PATCH"])
def under_response_incident(incident_id):
    with get_db() as conn:
        conn.execute("UPDATE incidents SET status = 'Under Response' WHERE id = ?", (incident_id,))
        row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
    if not row:
        return jsonify({"error": "Not found"}), 404
    return jsonify(row_to_dict(row))


@app.route("/api/vote", methods=["POST"])
def vote():
    data = request.get_json(silent=True) or {}
    incident_id = data.get("id")
    delta = int(data.get("delta", 0))
    if delta not in (-1, 1):
        return jsonify({"error": "Invalid vote"}), 400
    with get_db() as conn:
        conn.execute("UPDATE incidents SET votes = votes + ? WHERE id = ?", (delta, incident_id))
        row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
    if not row:
        return jsonify({"error": "Not found"}), 404
    return jsonify(row_to_dict(row))


@app.route("/api/dashboard", methods=["GET"])
def dashboard():
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM incidents").fetchall()
    incidents = [dict(r) for r in rows]
    total = len(incidents)
    critical = sum(1 for i in incidents if i["severity"] == "Critical")
    response_times = []
    for i in incidents:
        if i["resolved_at"]:
            start = datetime.fromisoformat(i["timestamp"])
            end = datetime.fromisoformat(i["resolved_at"])
            response_times.append((end - start).total_seconds() / 60)
    avg = round(sum(response_times) / len(response_times), 1) if response_times else 0
    incidents.sort(key=lambda x: (severity_order(x["severity"]), x["timestamp"]), reverse=True)
    return jsonify({"total": total, "critical": critical, "average_response_time": avg, "incidents": incidents})


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=5000, debug=True)
else:
    init_db()
