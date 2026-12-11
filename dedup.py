import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_STATE_PATH = Path("TenderWiki/.state/state.json")


def fingerprint(notice):
    # sort_keys makes the JSON text identical for identical content,
    # so the same notice always produces the same hash.
    text = json.dumps(notice, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_state(path):
    empty = {"last_run": None, "notices": {}}
    try:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(state.get("notices"), dict):
            raise ValueError("'notices' is not an object")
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
        old_hash = known.get(notice["id"])
        if old_hash is None:
            new.append(notice)
        elif old_hash != fingerprint(notice):
            changed.append(notice)
        else:
            duplicates.append(notice)
    return new, changed, duplicates


def mark_done(state, notices):
    # Call this only for notices whose notes were written successfully.
    updated = dict(state["notices"])
    for notice in notices:
        updated[notice["id"]] = fingerprint(notice)
    return {
        "last_run": datetime.now(timezone.utc).isoformat(),
        "notices": updated,
    }


def save_state(state, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(temp, path)  # atomic: readers see the old or new file, never half


if __name__ == "__main__":
    # Checkpoint demo: classify the real parsed notices, then save them as done.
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

    save_state(mark_done(state, new + changed), state_path)
    print(f"state saved to {state_path}")
