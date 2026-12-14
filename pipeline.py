import sys

from config import STATE_FILE, VAULT
from dedup import classify, load_state
from parse_austender import load_notices
from summarise import summarise

SECONDS_PER_NOTICE = 12   # measured on the 10-notice test: roughly 9-17 s each


def plan(vault=VAULT):
    # Step 1 of the pipeline: work out what needs doing. Changes nothing.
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


def summarise_batch(todo, limit, summarise_one=summarise):
    # Step 2: ask the model about at most `limit` notices. Writes nothing.
    # summarise_one can be swapped for a fake, to test without the model.
    finished, failed_ids = [], []
    for notice in todo[:limit]:
        result = summarise_one(notice)
        if result is None:          # every attempt failed: skip it, keep going
            failed_ids.append(notice["id"])
        else:
            finished.append(result)
    return finished, failed_ids


if __name__ == "__main__":
    result = plan()
    todo = result["new"] + result["changed"]
    minutes = round(len(todo) * SECONDS_PER_NOTICE / 60)

    call_model = len(sys.argv) == 3 and sys.argv[1] == "--summarise"

    if call_model:
        print("TRIAL RUN: notices are sent to the local model, nothing is written")
    else:
        print("DRY RUN: nothing is sent to the model and nothing is written")
    print(f"construction contracts found : {result['contracts']}")
    print(f"notices parsed               : {len(result['notices'])}")
    print(f"already done (duplicates)    : {len(result['duplicates'])}")
    print(f"new                          : {len(result['new'])}")
    print(f"changed                      : {len(result['changed'])}")
    print(f"would summarise              : {len(todo)} notices, about {minutes} minutes")
    for notice in todo[:5]:
        print(f"  e.g. {notice['id']}  {notice['title'][:60]}")

    # python pipeline.py --summarise 2  -> also call the model for 2 notices
    if call_model:
        finished, failed_ids = summarise_batch(todo, int(sys.argv[2]))
        print(f"summarised: {len(finished)}  failed: {len(failed_ids)}")
        for notice in finished:
            print(f"{notice['id']}  {notice['category']}  {notice['tags']}")
            print(f"  {notice['summary']}")
