import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_STATE_PATH = Path("TenderWiki/.state/state.json")

# Keys the LLM adds. They are left out of the fingerprint, so a freshly parsed
# notice and its finished (summarised) version get the same fingerprint.
AI_KEYS = ("summary", "category", "tags")


def fingerprint(notice):
    source_only = {k: v for k, v in notice.items() if k not in AI_KEYS}
    # sort_keys makes the JSON text identical for identical content,
    # so the same notice always produces the same hash.
    text = json.dumps(source_only, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def valid_entry(entry):
    return isinstance(entry, dict) and "hash" in entry and isinstance(entry.get("notice"), dict)


def load_state(path):
    # State shape: {"last_run": ..., "notices": {id: {"hash": ..., "notice": {...}}}}
    empty = {"last_run": None, "notices": {}}
    try:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
        notices = state.get("notices")
        if not isinstance(notices, dict) or not all(valid_entry(e) for e in notices.values()):
            raise ValueError("'notices' has an unexpected shape")
        return state
    except FileNotFoundError:
        return empty
    except (ValueError, AttributeError) as error:
        # The state is only a cache: start fresh rather than crash the run.
        print(f"state file unreadable, starting empty: {error!r}")
        return empty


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
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(temp, path)  # atomic: readers see the old or new file, never half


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
