import sys
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from config import STATE_FILE, VAULT
from dedup import (all_notices, classify, load_next_fetch_from, load_state, mark_done,
                   save_next_fetch_from, save_state)
from fetch_austender import fetch_all
from parse_austender import load_notices
from summarise import summarise
from wiki import render_notice, write_wiki

SECONDS_PER_NOTICE = 12   # measured on the 10-notice test: roughly 9-17 s each
FIRST_FETCH_FROM = "2026-11-01"   # where the first batch of raw/ files ends
MAX_PAGES = 1000                  # safety limit for one fetch
BATCH_SIZE = 10                   # notices summarised between saves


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
              contracts              int, construction contracts found
              notices                list of parsed notices (all of them)
              state                  dict, what is saved in the state database
              new, changed, duplicates   lists of parsed notices
    """
    notices, contract_count = load_notices()
    state = load_state(vault / STATE_FILE)
    new, changed, duplicates = classify(notices, state)
    return {
        "contracts": contract_count,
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


def write_notes(
    state: dict, summarised_notices: list[dict], vault: Path = VAULT
) -> tuple[Counter, list[str], list[dict]]:
    """Step 3: write notes for saved notices plus this run's notices, so agency,
    supplier and index totals cover all of them.

    Input:  state - dict from load_state
            summarised_notices - list of notices summarised in this run
            vault - folder to write into
    Output: (counts, errors, written_notices), as returned by write_wiki, with
            errors also listing run notices that could not become a note
    """
    notices_by_id = {notice["id"]: notice for notice in all_notices(state)}
    render_errors = []
    for notice in summarised_notices:
        try:
            render_notice(notice)   # only a check: builds the text, writes nothing
        except (KeyError, ValueError) as error:
            render_errors.append(f"{notice.get('id')}: {error!r}")
            continue                # keep the saved version, if there is one
        notices_by_id[notice["id"]] = notice   # a changed notice replaces the old one
    counts, errors, written_notices = write_wiki(list(notices_by_id.values()), vault)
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


if __name__ == "__main__":
    # python pipeline.py --summarise 2  -> call the model for 2 notices
    # python pipeline.py --write 20     -> summarise, write and save, in batches
    # --fetch may be added to any of these, to download new notices first
    arguments = [argument for argument in sys.argv[1:] if argument != "--fetch"]
    mode = arguments[0] if len(arguments) == 2 else None
    call_model = mode in ("--summarise", "--write")

    if mode == "--write":
        print(f"TRIAL RUN: notes and state are written to {VAULT}")
    elif call_model:
        print("TRIAL RUN: notices are sent to the local model, nothing is written")
    else:
        print("DRY RUN: nothing is sent to the model and nothing is written")

    if "--fetch" in sys.argv:
        fetch_new()

    work_plan = plan()   # dict: see plan() for its keys
    notices_to_summarise = work_plan["new"] + work_plan["changed"]
    minutes = round(len(notices_to_summarise) * SECONDS_PER_NOTICE / 60)

    print(f"construction contracts found : {work_plan['contracts']}")
    print(f"notices parsed               : {len(work_plan['notices'])}")
    print(f"already done (duplicates)    : {len(work_plan['duplicates'])}")
    print(f"new                          : {len(work_plan['new'])}")
    print(f"changed                      : {len(work_plan['changed'])}")
    print(f"would summarise              : {len(notices_to_summarise)} notices, about {minutes} minutes")
    for notice in notices_to_summarise[:5]:
        print(f"  e.g. {notice['id']}  {notice['title'][:60]}")

    if mode == "--summarise":
        # returns (list of summarised notices, list of failed id strings)
        summarised_notices, failed_ids = summarise_batch(notices_to_summarise, int(arguments[1]))
        print(f"summarised: {len(summarised_notices)}  failed: {len(failed_ids)}")
        for notice in summarised_notices:
            print(f"{notice['id']}  {notice['category']}  {notice['tags']}")
            print(f"  {notice['summary']}")

    if mode == "--write":
        # returns (number saved, list of failed id strings, list of error strings)
        saved_count, failed_ids, errors = process_in_batches(
            notices_to_summarise[:int(arguments[1])], work_plan["state"])
        print(f"saved this run: {saved_count}  failed to summarise: {len(failed_ids)}")
        for error in errors:
            print(f"  error: {error}")
