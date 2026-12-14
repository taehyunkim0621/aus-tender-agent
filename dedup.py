import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from config import STATE_FILE, VAULT

DEFAULT_STATE_PATH = VAULT / STATE_FILE

# Keys the LLM adds. They are left out of the fingerprint, so a freshly parsed
# notice and its finished (summarised) version get the same fingerprint.
AI_KEYS = ("summary", "category", "tags")

CREATE_NOTICES = """
CREATE TABLE IF NOT EXISTS notices (
    id         TEXT PRIMARY KEY,
    hash       TEXT NOT NULL,
    source     TEXT NOT NULL,
    title      TEXT NOT NULL,
    agency     TEXT NOT NULL,
    supplier   TEXT NOT NULL,
    value_aud  REAL NOT NULL,
    start_date TEXT NOT NULL,
    end_date   TEXT NOT NULL,
    category   TEXT NOT NULL,
    summary    TEXT NOT NULL,
    tags       TEXT NOT NULL
)
"""

CREATE_RUNS = "CREATE TABLE IF NOT EXISTS runs (finished_at TEXT NOT NULL)"

# "OR REPLACE": a changed notice overwrites the old row with the same id.
SAVE_NOTICE = """
INSERT OR REPLACE INTO notices
    (id, hash, source, title, agency, supplier, value_aud,
     start_date, end_date, category, summary, tags)
VALUES
    (:id, :hash, :source, :title, :agency, :supplier, :value_aud,
     :start_date, :end_date, :category, :summary, :tags)
"""


def fingerprint(notice):
    source_only = {k: v for k, v in notice.items() if k not in AI_KEYS}
    # sort_keys makes the JSON text identical for identical content,
    # so the same notice always produces the same hash.
    text = json.dumps(source_only, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_state(path):
    # State shape: {"last_run": ..., "notices": {id: {"hash": ..., "notice": {...}}}}
    path = Path(path)
    # Checked first, because sqlite3.connect would create an empty file.
    if not path.exists():
        return {"last_run": None, "notices": {}}
    # A damaged database raises sqlite3.DatabaseError and stops the run.
    connection = sqlite3.connect(path)
    try:
        connection.row_factory = sqlite3.Row  # rows can be read by column name
        notices = {}
        for row in connection.execute("SELECT * FROM notices"):
            notice = dict(row)
            saved_hash = notice.pop("hash")  # the hash is not part of the notice
            notice["tags"] = json.loads(notice["tags"])  # JSON text -> list
            notices[notice["id"]] = {"hash": saved_hash, "notice": notice}
        # MAX gives the latest finish time, or None if there are no runs yet.
        last_run = connection.execute("SELECT MAX(finished_at) FROM runs").fetchone()[0]
    finally:
        connection.close()
    return {"last_run": last_run, "notices": notices}


def classify(notices, state):
    known = state["notices"]
    new, changed, duplicates = [], [], []
    for notice in notices:
        entry = known.get(notice["id"])
        if entry is None:
            new.append(notice)
        elif entry["hash"] != fingerprint(notice):
            changed.append(notice)
        else:
            duplicates.append(notice)
    return new, changed, duplicates


def mark_done(state, finished_notices):
    # Call this only for notices whose notes were written successfully.
    # Each one is stored whole, so agency, supplier and index notes can be
    # rebuilt later from every notice ever processed, not just today's.
    updated = dict(state["notices"])
    for notice in finished_notices:
        updated[notice["id"]] = {"hash": fingerprint(notice), "notice": notice}
    return {
        "last_run": datetime.now(timezone.utc).isoformat(),
        "notices": updated,
    }


def all_notices(state):
    return [entry["notice"] for entry in state["notices"].values()]


def save_state(state, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)  # creates the file if it is missing
    try:
        # One transaction: every write below is saved together, or none are.
        with connection:
            connection.execute(CREATE_NOTICES)
            connection.execute(CREATE_RUNS)
            for entry in state["notices"].values():
                notice = entry["notice"]
                # A column cannot hold a list, so tags are stored as JSON text.
                row = {**notice, "hash": entry["hash"], "tags": json.dumps(notice["tags"])}
                # ":name" placeholders keep values separate from the SQL text,
                # so a hostile title is only ever stored, never run.
                connection.execute(SAVE_NOTICE, row)
            connection.execute("INSERT INTO runs (finished_at) VALUES (?)", (state["last_run"],))
    finally:
        connection.close()


if __name__ == "__main__":
    # Read-only demo: classify the real parsed notices against a state file.
    # It never saves, because a saved notice must be a finished one (with summary).
    from fetch_austender import construction_ids
    from parse_austender import latest_releases, to_notice

    state_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_STATE_PATH

    releases = []
    for raw_path in sorted(Path("raw").glob("*.json")):
        releases += json.loads(raw_path.read_bytes())["releases"]
    latest = latest_releases(releases)
    wanted = construction_ids({"releases": releases})
    notices = [to_notice(latest[key]) for key in wanted]
    notices = [notice for notice in notices if notice is not None]

    state = load_state(state_path)
    new, changed, duplicates = classify(notices, state)
    print(f"new: {len(new)}  changed: {len(changed)}  duplicates: {len(duplicates)}")
