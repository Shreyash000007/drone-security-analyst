"""Durable frame index. Description search is literal text, not AI detection."""
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

DB_PATH = Path(os.environ.get("PATROL_DB_PATH", str(Path(__file__).resolve().parent / "data" / "patrol.db")))


@contextmanager
def connect(db_path=DB_PATH):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize(db_path=DB_PATH):
    with connect(db_path) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS frames (
                patrol_id TEXT NOT NULL,
                frame_id TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                observed_at REAL NOT NULL,
                location TEXT NOT NULL,
                description TEXT NOT NULL,
                raw_json TEXT NOT NULL,
                PRIMARY KEY (patrol_id, frame_id)
            );
            CREATE INDEX IF NOT EXISTS idx_frames_time ON frames(observed_at);
            CREATE INDEX IF NOT EXISTS idx_frames_location_time ON frames(location, observed_at);
            CREATE TABLE IF NOT EXISTS observations (
                patrol_id TEXT NOT NULL, frame_id TEXT NOT NULL,
                object_type TEXT NOT NULL, event_json TEXT NOT NULL,
                PRIMARY KEY (patrol_id, frame_id, object_type)
            );
            CREATE TABLE IF NOT EXISTS alerts (
                patrol_id TEXT NOT NULL, alert_id TEXT NOT NULL,
                observed_at REAL NOT NULL, alert_json TEXT NOT NULL,
                PRIMARY KEY (patrol_id, alert_id)
            );
            CREATE INDEX IF NOT EXISTS idx_observations_type ON observations(patrol_id, object_type);
            CREATE TABLE IF NOT EXISTS patrol_runs (
                patrol_id TEXT PRIMARY KEY, processed_at TEXT NOT NULL,
                rules_version TEXT NOT NULL, frame_count INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS ai_responses (
                cache_key TEXT PRIMARY KEY, patrol_id TEXT NOT NULL,
                response_json TEXT NOT NULL
            );
        """)


def save_patrol(patrol, db_path=DB_PATH):
    """Validate the entire batch before saving; repeated imports do not duplicate frames."""
    patrol_id = patrol["patrol_id"]
    rows = []
    seen = set()
    for frame in patrol["frames"]:
        timestamp = datetime.fromisoformat(frame["timestamp"])
        if timestamp.utcoffset() is None:
            raise ValueError("Every timestamp must include its timezone.")
        if frame["frame_id"] in seen:
            raise ValueError("Frame IDs must be unique within a patrol.")
        seen.add(frame["frame_id"])
        rows.append((patrol_id, frame["frame_id"], frame["timestamp"], timestamp.timestamp(),
                     frame["location"], frame["description"], json.dumps(frame, ensure_ascii=False)))
    initialize(db_path)
    with connect(db_path) as db:
        before = db.execute("SELECT COUNT(*) FROM frames WHERE patrol_id = ?", (patrol_id,)).fetchone()[0]
        db.executemany("""INSERT INTO frames VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(patrol_id, frame_id) DO UPDATE SET
            timestamp=excluded.timestamp, observed_at=excluded.observed_at,
            location=excluded.location, description=excluded.description, raw_json=excluded.raw_json""", rows)
        # Legacy raw-only imports invalidate analysis until the patrol is processed again.
        for table in ("observations", "alerts", "patrol_runs"):
            db.execute(f"DELETE FROM {table} WHERE patrol_id = ?", (patrol_id,))
        after = db.execute("SELECT COUNT(*) FROM frames WHERE patrol_id = ?", (patrol_id,)).fetchone()[0]
    return after - before


def search_frames(patrol_id, keyword="", location=None, start=None, end=None, db_path=DB_PATH, object_type=None):
    if start is not None and end is not None and start > end:
        raise ValueError("Start time must be before or equal to end time.")
    sql = "SELECT * FROM frames WHERE patrol_id = ?"
    params = [patrol_id]
    if keyword.strip():
        sql += " AND instr(lower(description), lower(?)) > 0"
        params.append(keyword.strip())
    if location:
        sql += " AND location = ?"
        params.append(location)
    if start is not None:
        sql += " AND observed_at >= ?"
        params.append(start)
    if end is not None:
        sql += " AND observed_at <= ?"
        params.append(end)
    if object_type:
        sql += " AND EXISTS (SELECT 1 FROM observations o WHERE o.patrol_id = frames.patrol_id AND o.frame_id = frames.frame_id AND o.object_type = ?)"
        params.append(object_type)
    sql += " ORDER BY observed_at, frame_id"
    with connect(db_path) as db:
        return [dict(row) for row in db.execute(sql, params).fetchall()]


def process_patrol(patrol, db_path=DB_PATH, extractor=None):
    """Analyse then atomically replace this demo patrol's saved snapshot/results."""
    from analysis import analyse_patrol
    result = analyse_patrol(patrol, extractor=extractor) if extractor is not None else analyse_patrol(patrol)
    pid = patrol["patrol_id"]
    rows = [(pid, f["frame_id"], f["timestamp"], datetime.fromisoformat(f["timestamp"]).timestamp(),
             f["location"], f["description"], json.dumps(f, ensure_ascii=False)) for f in patrol["frames"]]
    initialize(db_path)
    with connect(db_path) as db:
        existing_ids = {r[0] for r in db.execute("SELECT frame_id FROM frames WHERE patrol_id = ?", (pid,))}
        # Replace only this scenario's snapshot; other patrols remain intact.
        for table in ("observations", "alerts", "frames"):
            db.execute(f"DELETE FROM {table} WHERE patrol_id = ?", (pid,))
        db.executemany("INSERT INTO frames VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        db.executemany("INSERT INTO observations VALUES (?, ?, ?, ?)",
                       [(pid, e["frame_id"], e["object_type"], json.dumps(e, ensure_ascii=False)) for e in result["events"]])
        db.executemany("INSERT INTO alerts VALUES (?, ?, ?, ?)",
                       [(pid, a["alert_id"], datetime.fromisoformat(a["timestamp"]).timestamp(), json.dumps(a, ensure_ascii=False)) for a in result["alerts"]])
        db.execute("INSERT INTO patrol_runs VALUES (?, ?, ?, ?) ON CONFLICT(patrol_id) DO UPDATE SET processed_at=excluded.processed_at, rules_version=excluded.rules_version, frame_count=excluded.frame_count",
                   (pid, datetime.now().astimezone().isoformat(), result["rules_version"], len(rows)))
    return {**result, "new_frames": len({f["frame_id"] for f in patrol["frames"]} - existing_ids), "frame_count": len(rows)}


def read_results(patrol_id, db_path=DB_PATH):
    with connect(db_path) as db:
        events = [json.loads(row[0]) for row in db.execute("SELECT o.event_json FROM observations o JOIN frames f ON o.patrol_id = f.patrol_id AND o.frame_id = f.frame_id WHERE o.patrol_id = ? ORDER BY f.observed_at, o.frame_id, o.object_type", (patrol_id,))]
        alerts = [json.loads(row[0]) for row in db.execute("SELECT alert_json FROM alerts WHERE patrol_id = ? ORDER BY observed_at, alert_id", (patrol_id,))]
        run = db.execute("SELECT * FROM patrol_runs WHERE patrol_id = ?", (patrol_id,)).fetchone()
    return {"events": events, "alerts": alerts, "run": dict(run) if run else None}


def get_ai_response(cache_key, db_path=DB_PATH):
    with connect(db_path) as db:
        row = db.execute("SELECT response_json FROM ai_responses WHERE cache_key = ?", (cache_key,)).fetchone()
    return json.loads(row[0]) if row else None


def save_ai_response(cache_key, patrol_id, response, db_path=DB_PATH):
    with connect(db_path) as db:
        db.execute("INSERT INTO ai_responses VALUES (?, ?, ?) ON CONFLICT(cache_key) DO UPDATE SET response_json=excluded.response_json",
                   (cache_key, patrol_id, json.dumps(response, ensure_ascii=False)))
