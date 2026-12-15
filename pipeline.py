import sys
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from config import LOCAL_TIME, LOG_FILE, STATE_FILE, VAULT
from dedup import (all_notices, classify, load_next_fetch_from, load_state, mark_done,
                   save_next_fetch_from, save_state)
from fetch_austender import fetch_all
from fetch_vic import fetch_vic
from parse_austender import load_notices
from parse_vic import load_vic_notices
from report import build_report
from runlog import append_run_log
from send_email import send_email
from summarise import summarise
from wiki import is_open_tender, render_notice, write_wiki

SECONDS_PER_NOTICE = 12   # measured on the 10-notice test: roughly 9-17 s each
FIRST_FETCH_FROM = "2026-11-01"   # where the first batch of raw/ files ends
MAX_PAGES = 1000                  # safety limit for one fetch
BATCH_SIZE = 10                   # notices summarised between saves
NEW_DAYS = 7                      # "New this week": today and the 6 days before


def fetch_new(vault: Path = VAULT, today: date | None = None) -> bool:
    """Download everything modified since the last complete fetch.

    Input:  vault - the notes folder, which holds the state database
            today - date in UTC, as the API uses; pass one to test
    Output: True if the fetch was complete and its date was saved
    """
    today = today or datetime.now(timezone.utc).date()
    start_date = load_next_fetch_from(vault / STATE_FILE) or FIRST_FETCH_FROM
    end_date = (today + timedelta(days=1)).isoformat()   # includes all of today
    print(f"fetching notices modified from {start_date} to {end_date}")
    if not fetch_all(start_date, end_date, max_pages=MAX_PAGES):
        print("fetch incomplete: the date is not moved, so the next run retries")
        return False
    save_next_fetch_from(today.isoformat(), vault / STATE_FILE)
    return True


def plan(vault: Path = VAULT) -> dict:
    """Step 1: work out what needs doing. Changes nothing.

    Input:  vault - the notes folder, which also holds the state database
    Output: dict with these keys
              contracts              int, AusTender construction contracts found
              open_tenders           int, Victorian construction tenders found
              skipped_rows           int, Victorian rows that could not be read
              notices                list of parsed notices (all of them)
              state                  dict, what is saved in the state database
              new, changed, duplicates   lists of parsed notices
    """
    contract_notices, contract_count = load_notices()
    vic_notices, skipped_row_count = load_vic_notices()
    notices = contract_notices + vic_notices
    state = load_state(vault / STATE_FILE)
    new, changed, duplicates = classify(notices, state)
    return {
        "contracts": contract_count,
        "open_tenders": len(vic_notices),
        "skipped_rows": skipped_row_count,
        "notices": notices,
        "state": state,
        "new": new,
        "changed": changed,
        "duplicates": duplicates,
    }


def summarise_batch(
    notices_to_summarise: list[dict],
    limit: int,
    summarise_one: Callable[[dict], dict | None] = summarise,
) -> tuple[list[dict], list[str]]:
    """Step 2: ask the model about at most `limit` notices. Writes nothing.

    Input:  notices_to_summarise - list of parsed notices
            limit - the most notices to attempt
            summarise_one - function: parsed notice -> summarised notice, or
                            None if it failed. Swap in a fake to test.
    Output: (summarised_notices, failed_ids)
    """
    summarised_notices, failed_ids = [], []
    for notice in notices_to_summarise[:limit]:
        summarised_notice = summarise_one(notice)
        if summarised_notice is None:   # every attempt failed: skip it, keep going
            failed_ids.append(notice["id"])
        else:
            summarised_notices.append(summarised_notice)
    return summarised_notices, failed_ids


def added_this_week(added_dates: dict[str, str], today: date) -> dict[str, str]:
    """Input:  added_dates - {notice_id: "YYYY-MM-DD"}; today - Australian date
    Output: only the entries from the last NEW_DAYS days
    """
    last_date_too_old = (today - timedelta(days=NEW_DAYS)).isoformat()
    # "YYYY-MM-DD" text sorts in date order, so it can be compared directly
    return {notice_id: added_date for notice_id, added_date in added_dates.items()
            if added_date > last_date_too_old}


def write_notes(
    state: dict, summarised_notices: list[dict], vault: Path = VAULT, today: date | None = None
) -> tuple[Counter, list[str], list[dict]]:
    """Step 3: write notes for saved notices plus this run's notices, so agency,
    supplier and index totals cover all of them.

    Input:  state - dict from load_state
            summarised_notices - list of notices summarised in this run
            vault - folder to write into
            today - Australian date; pass one to test
    Output: (counts, errors, written_notices), as returned by write_wiki, with
            errors also listing run notices that could not become a note
    """
    notices_by_id = {notice["id"]: notice for notice in all_notices(state)}
    render_errors, renderable_notices = [], []
    for notice in summarised_notices:
        try:
            render_notice(notice)   # only a check: builds the text, writes nothing
        except (KeyError, ValueError) as error:
            render_errors.append(f"{notice.get('id')}: {error!r}")
            continue                # keep the saved version, if there is one
        notices_by_id[notice["id"]] = notice   # a changed notice replaces the old one
        renderable_notices.append(notice)

    today = today or datetime.now(LOCAL_TIME).date()
    # The dates as they will be once these notices are saved (nothing is saved here).
    added_dates = mark_done(state, renderable_notices, today.isoformat())["added_dates"]
    new_dates = added_this_week(added_dates, today)
    counts, errors, written_notices = write_wiki(list(notices_by_id.values()), vault, new_dates)
    return counts, render_errors + errors, written_notices


def process_in_batches(
    notices_to_summarise: list[dict],
    state: dict,
    vault: Path = VAULT,
    batch_size: int = BATCH_SIZE,
    summarise_one: Callable[[dict], dict | None] = summarise,
) -> tuple[int, list[str], list[str]]:
    """Steps 2 to 4, a few notices at a time, so a stopped run keeps the
    batches it already finished.

    Input:  notices_to_summarise - every parsed notice to handle in this run
            state - dict from load_state
            vault - folder for the notes and the state database
            batch_size - notices summarised between saves
            summarise_one - swap in a fake to test
    Output: (saved_count, failed_ids, errors)
    """
    saved_count, failed_ids, errors = 0, [], []
    if not notices_to_summarise:
        # Still rewrite the notes, so old entries leave "New this week".
        _, errors, _ = write_notes(state, [], vault)
    for start in range(0, len(notices_to_summarise), batch_size):
        batch = notices_to_summarise[start:start + batch_size]
        summarised_notices, batch_failed_ids = summarise_batch(batch, batch_size, summarise_one)
        _, batch_errors, written_notices = write_notes(state, summarised_notices, vault)

        # Remember only notices whose note was written, so a failed one is
        # retried next run. mark_done changes nothing on disk; save_state does.
        state = mark_done(state, written_notices)
        save_state(state, vault / STATE_FILE)

        written_ids = {notice["id"] for notice in written_notices}
        saved_count += sum(notice["id"] in written_ids for notice in summarised_notices)
        failed_ids += batch_failed_ids
        errors += [error for error in batch_errors if error not in errors]
        print(f"  {start + len(batch)} of {len(notices_to_summarise)} tried, {saved_count} saved")
    return saved_count, failed_ids, errors


def read_notes(vault: Path) -> dict[Path, str]:
    """Output: the text of every note in the vault, keyed by file path."""
    return {path: path.read_text(encoding="utf-8") for path in vault.rglob("*.md")}


def count_changes(notes_before: dict[Path, str], notes_after: dict[Path, str]) -> tuple[int, int]:
    """Compare two read_notes results, so each file is counted once.

    Output: (created_count, updated_count)
    """
    created_count = sum(path not in notes_before for path in notes_after)
    updated_count = sum(path in notes_before and notes_before[path] != text
                        for path, text in notes_after.items())
    return created_count, updated_count


def run_command(mode: str | None, limit: int, fetch: bool, tally: dict) -> None:
    """Do what the command line asked for.

    Input:  mode - "--write", "--summarise" or None (look only)
            limit - the most notices to send to the model
            fetch - download new notices first
            tally - numbers for the run log and email, filled in as the run
                    goes, so they survive a crash: {"fetched": int,
                    "fetched_tenders": int, "duplicates": int, "summarised": int,
                    "errors": list of str, "new_notices": list of parsed notices}
    """
    # python pipeline.py --summarise 2  -> call the model for 2 notices
    # python pipeline.py --write 20     -> summarise, write and save, in batches
    # --fetch may be added to any of these, to download new notices first
    call_model = mode in ("--summarise", "--write")

    if mode == "--write":
        print(f"RUN: notes and state are written to {VAULT}")
    elif call_model:
        print("TRIAL RUN: notices are sent to the local model, nothing is written")
    else:
        print("DRY RUN: nothing is sent to the model and no notes are written")

    # One source failing does not stop the other.
    if fetch and not fetch_new():
        tally["errors"].append("AusTender fetch incomplete")
    if fetch and not fetch_vic():
        tally["errors"].append("Buying for Victoria fetch incomplete")

    work_plan = plan()   # dict: see plan() for its keys
    notices_to_summarise = work_plan["new"] + work_plan["changed"]
    tally["fetched"] = len(notices_to_summarise)
    tally["fetched_tenders"] = sum(is_open_tender(notice) for notice in notices_to_summarise)
    tally["duplicates"] = len(work_plan["duplicates"])
    tally["new_notices"] = work_plan["new"]
    if work_plan["skipped_rows"]:
        tally["errors"].append(
            f"{work_plan['skipped_rows']} Buying for Victoria rows could not be read")
    minutes = round(len(notices_to_summarise) * SECONDS_PER_NOTICE / 60)

    print(f"construction contracts found : {work_plan['contracts']}")
    print(f"open Victorian tenders found : {work_plan['open_tenders']}")
    print(f"notices parsed               : {len(work_plan['notices'])}")
    print(f"already done (duplicates)    : {len(work_plan['duplicates'])}")
    print(f"new                          : {len(work_plan['new'])}")
    print(f"changed                      : {len(work_plan['changed'])}")
    print(f"would summarise              : {len(notices_to_summarise)} notices, about {minutes} minutes")
    for notice in notices_to_summarise[:5]:
        print(f"  e.g. {notice['id']}  {notice['title'][:60]}")

    if mode == "--summarise":
        # returns (list of summarised notices, list of failed id strings)
        summarised_notices, failed_ids = summarise_batch(notices_to_summarise, limit)
        print(f"summarised: {len(summarised_notices)}  failed: {len(failed_ids)}")
        for notice in summarised_notices:
            print(f"{notice['id']}  {notice['category']}  {notice['tags']}")
            print(f"  {notice['summary']}")

    if mode == "--write":
        # returns (number saved, list of failed id strings, list of error strings)
        saved_count, failed_ids, errors = process_in_batches(
            notices_to_summarise[:limit], work_plan["state"])
        tally["summarised"] = saved_count
        tally["errors"] += [f"{notice_id}: summary failed" for notice_id in failed_ids]
        tally["errors"] += errors
        print(f"saved this run: {saved_count}  failed to summarise: {len(failed_ids)}")
        for error in errors:
            print(f"  error: {error}")


def main() -> None:
    """Read the command line, run it, and log and report every --write run."""
    # --fetch may be added to any command, to download new notices first
    arguments = [argument for argument in sys.argv[1:] if argument != "--fetch"]
    mode, limit = (arguments[0], int(arguments[1])) if len(arguments) == 2 else (None, 0)

    started = datetime.now(timezone.utc)
    notes_before = read_notes(VAULT)
    tally = {"fetched": 0, "fetched_tenders": 0, "duplicates": 0, "summarised": 0, "errors": [], "new_notices": []}
    crashed = False
    try:
        run_command(mode, limit, "--fetch" in sys.argv, tally)
    except BaseException as error:       # includes Ctrl+C
        crashed = True
        # Only the error's type: its message could hold private details.
        tally["errors"].append(f"run stopped: {type(error).__name__}")
        raise                   # still stop, and still show the error
    finally:                    # runs after success and after a crash
        if mode == "--write":
            created_count, updated_count = count_changes(notes_before, read_notes(VAULT))
            print(append_run_log(VAULT / LOG_FILE, started, tally["fetched"],
                                 created_count, updated_count, len(tally["errors"])))
            # returns (subject string, body string)
            subject, body = build_report(
                started=started, collected=tally["fetched"],
                tenders_collected=tally["fetched_tenders"],
                duplicates=tally["duplicates"], summarised=tally["summarised"],
                created=created_count, updated=updated_count, errors=tally["errors"],
                new_notices=tally["new_notices"], crashed=crashed)
            try:
                send_email(subject, body)
                print("report emailed")
            except Exception as error:
                # send_email has logged the details. Raising here would fail a
                # good run, or replace the error that stopped a bad one.
                print(f"report not sent: {type(error).__name__}")


if __name__ == "__main__":
    main()
