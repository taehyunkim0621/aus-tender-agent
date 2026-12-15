import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from config import LOCAL_TIME, STATE_FILE, VAULT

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
    supplier   TEXT,
    value_aud  REAL,
    start_date TEXT NOT NULL,
    end_date   TEXT NOT NULL,
    category   TEXT NOT NULL,
    summary    TEXT NOT NULL,
    tags       TEXT NOT NULL,
    -- the last three are only used by Buying for Victoria
    rfx_number   TEXT,
    unspsc_codes TEXT,
    url          TEXT,
    -- an awarded AusTender contract must still have a supplier and a value
    CHECK (source != 'AusTender' OR (supplier IS NOT NULL AND value_aud IS NOT NULL))
)
"""

# Columns that are NULL for AusTender; load_state leaves them out of the notice.
OPTIONAL_KEYS = ("rfx_number", "unspsc_codes", "url")
# The columns a database made by the earlier version has.
OLD_COLUMNS = ("id, hash, source, title, agency, supplier, value_aud, "
               "start_date, end_date, category, summary, tags")

CREATE_RUNS = "CREATE TABLE IF NOT EXISTS runs (finished_at TEXT NOT NULL)"
CREATE_FETCHES = "CREATE TABLE IF NOT EXISTS fetches (next_fetch_from TEXT NOT NULL)"
# The day each notice was first added to the wiki, for "New this week".
CREATE_ADDED = "CREATE TABLE IF NOT EXISTS added (notice_id TEXT PRIMARY KEY, added_date TEXT NOT NULL)"
# "OR IGNORE": a notice that already has a date keeps it.
SAVE_ADDED = "INSERT OR IGNORE INTO added (notice_id, added_date) VALUES (?, ?)"

# "OR REPLACE": a changed notice overwrites the old row with the same id.
SAVE_NOTICE = """
INSERT OR REPLACE INTO notices
    (id, hash, source, title, agency, supplier, value_aud,
     start_date, end_date, category, summary, tags, rfx_number, unspsc_codes, url)
VALUES
    (:id, :hash, :source, :title, :agency, :supplier, :value_aud,
     :start_date, :end_date, :category, :summary, :tags, :rfx_number, :unspsc_codes, :url)
"""


def fingerprint(notice: dict) -> str:
    """Output: SHA-256 hash of the notice's source fields (AI keys left out)."""
    source_only = {key: value for key, value in notice.items() if key not in AI_KEYS}
    # sort_keys makes the JSON text identical for identical content,
    # so the same notice always produces the same hash.
    canonical_json = json.dumps(source_only, sort_keys=True)
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


def has_table(connection: sqlite3.Connection, table_name: str) -> bool:
    """Output: True if the database has this table. A database saved by an
    earlier version of the pipeline lacks the newer tables.
    """
    found_row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table_name,)
    ).fetchone()
    return found_row is not None


def upgrade_database(state_path: str | Path) -> bool:
    """Rebuild the notices table of a database made by the earlier version.
    SQLite cannot remove NOT NULL from a column, so the rows are copied into a
    new table. A backup file is written first.

    Input:  state_path - the database file
    Output: True if it was upgraded, False if there was nothing to do
    """
    state_path = Path(state_path)
    if not state_path.exists():
        return False
    connection = sqlite3.connect(state_path)
    try:
        # table_info gives one row per column; item 1 is the column's name.
        column_names = [row[1] for row in connection.execute("PRAGMA table_info(notices)")]
        if not column_names or "url" in column_names:
            return False
        backup_path = state_path.with_name(state_path.name + ".bak")
        backup_connection = sqlite3.connect(backup_path)
        try:
            connection.backup(backup_connection)
        finally:
            backup_connection.close()
        # One transaction: if any step fails, the old table is left as it was.
        # BEGIN is explicit because Python does not start one for ALTER TABLE.
        with connection:
            connection.execute("BEGIN")
            connection.execute("ALTER TABLE notices RENAME TO notices_old")
            connection.execute(CREATE_NOTICES)
            connection.execute(
                f"INSERT INTO notices ({OLD_COLUMNS}) SELECT {OLD_COLUMNS} FROM notices_old"
            )
            connection.execute("DROP TABLE notices_old")
    finally:
        connection.close()
    print(f"database upgraded; backup saved to {backup_path}")
    return True


def load_state(state_path: str | Path) -> dict:
    """Read the saved state from the database.

    Output: {"last_run": str or None,
             "notices": {notice_id: {"hash": str, "notice": summarised notice}},
             "added_dates": {notice_id: "YYYY-MM-DD"}}
    """
    state_path = Path(state_path)
    # Checked first, because sqlite3.connect would create an empty file.
    if not state_path.exists():
        return {"last_run": None, "notices": {}, "added_dates": {}}
    # A damaged database raises sqlite3.DatabaseError and stops the run.
    connection = sqlite3.connect(state_path)
    try:
        connection.row_factory = sqlite3.Row  # rows can be read by column name
        notices = {}
        for row in connection.execute("SELECT * FROM notices"):
            notice = dict(row)
            saved_hash = notice.pop("hash")  # the hash is not part of the notice
            notice["tags"] = json.loads(notice["tags"])  # JSON text -> list
            if notice.get("unspsc_codes") is not None:
                notice["unspsc_codes"] = json.loads(notice["unspsc_codes"])  # -> dict
            for key in OPTIONAL_KEYS:
                if notice.get(key) is None:
                    notice.pop(key, None)
            notices[notice["id"]] = {"hash": saved_hash, "notice": notice}
        # MAX gives the latest finish time, or None if there are no runs yet.
        last_run = connection.execute("SELECT MAX(finished_at) FROM runs").fetchone()[0]
        added_dates = {}
        if has_table(connection, "added"):
            # each row is (notice_id, added_date), which dict() turns into pairs
            added_dates = dict(connection.execute("SELECT notice_id, added_date FROM added"))
    finally:
        connection.close()
    return {"last_run": last_run, "notices": notices, "added_dates": added_dates}


def classify(notices: list[dict], state: dict) -> tuple[list[dict], list[dict], list[dict]]:
    """Input:  notices - parsed notices; state - dict from load_state
    Output: (new, changed, duplicates), three lists of parsed notices
    """
    saved_notices = state["notices"]
    new, changed, duplicates = [], [], []
    for notice in notices:
        saved_entry = saved_notices.get(notice["id"])
        if saved_entry is None:
            new.append(notice)
        elif saved_entry["hash"] != fingerprint(notice):
            changed.append(notice)
        else:
            duplicates.append(notice)
    return new, changed, duplicates


def mark_done(state: dict, finished_notices: list[dict], today: str | None = None) -> dict:
    """Call this only for notices whose notes were written successfully. Each is
    stored whole, so agency, supplier and index notes can be rebuilt later.

    Input:  state - dict from load_state
            finished_notices - list of summarised notices
            today - Australian date "YYYY-MM-DD"; pass one to test
    Output: a new state dict with these notices and an updated last_run
    """
    today = today or datetime.now(LOCAL_TIME).date().isoformat()
    notices_by_id = dict(state["notices"])
    added_dates = dict(state["added_dates"])
    for notice in finished_notices:
        if notice["id"] not in notices_by_id:   # first time seen, not just changed
            added_dates[notice["id"]] = today
        notices_by_id[notice["id"]] = {"hash": fingerprint(notice), "notice": notice}
    return {
        "last_run": datetime.now(timezone.utc).isoformat(),
        "notices": notices_by_id,
        "added_dates": added_dates,
    }


def all_notices(state: dict) -> list[dict]:
    """Output: every saved summarised notice."""
    return [saved_entry["notice"] for saved_entry in state["notices"].values()]


def save_state(state: dict, state_path: str | Path) -> None:
    """Write the state to the database, all in one transaction."""
    state_path = Path(state_path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    upgrade_database(state_path)
    connection = sqlite3.connect(state_path)  # creates the file if it is missing
    try:
        # One transaction: every write below is saved together, or none are.
        with connection:
            connection.execute(CREATE_NOTICES)
            connection.execute(CREATE_RUNS)
            connection.execute(CREATE_ADDED)
            for notice_id, added_date in state["added_dates"].items():
                connection.execute(SAVE_ADDED, (notice_id, added_date))
            for saved_entry in state["notices"].values():
                notice = saved_entry["notice"]
                # A column cannot hold a list, so tags are stored as JSON text.
                unspsc_codes = notice.get("unspsc_codes")
                database_row = {
                    "rfx_number": None, "url": None,    # overwritten if the notice has them
                    **notice,
                    "hash": saved_entry["hash"],
                    "tags": json.dumps(notice["tags"]),
                    "unspsc_codes": None if unspsc_codes is None else json.dumps(unspsc_codes),
                }
                # ":name" placeholders keep values separate from the SQL text,
                # so a hostile title is only ever stored, never run.
                connection.execute(SAVE_NOTICE, database_row)
            connection.execute("INSERT INTO runs (finished_at) VALUES (?)", (state["last_run"],))
    finally:
        connection.close()


def load_next_fetch_from(state_path: str | Path) -> str | None:
    """Output: the date ("YYYY-MM-DD") the next fetch starts from, or None."""
    state_path = Path(state_path)
    if not state_path.exists():
        return None
    connection = sqlite3.connect(state_path)
    try:
        # A database saved before this table existed has no "fetches" table.
        if not has_table(connection, "fetches"):
            return None
        return connection.execute("SELECT MAX(next_fetch_from) FROM fetches").fetchone()[0]
    finally:
        connection.close()


def save_next_fetch_from(next_fetch_from: str, state_path: str | Path) -> None:
    """Record a complete fetch. Call only when fetch_all returned True."""
    state_path = Path(state_path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(state_path)
    try:
        with connection:
            # load_state expects these two tables whenever the file exists.
            connection.execute(CREATE_NOTICES)
            connection.execute(CREATE_RUNS)
            connection.execute(CREATE_FETCHES)
            connection.execute("INSERT INTO fetches (next_fetch_from) VALUES (?)", (next_fetch_from,))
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
    newest_release_by_id = latest_releases(releases)
    construction_contract_ids = construction_ids({"releases": releases})
    notices = [to_notice(newest_release_by_id[contract_id]) for contract_id in construction_contract_ids]
    notices = [notice for notice in notices if notice is not None]

    state = load_state(state_path)
    new, changed, duplicates = classify(notices, state)
    print(f"new: {len(new)}  changed: {len(changed)}  duplicates: {len(duplicates)}")
