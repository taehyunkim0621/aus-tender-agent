"""The run log: one line of numbers for each pipeline run."""

from datetime import datetime, timezone
from pathlib import Path


def append_run_log(
    log_path: str | Path, started: datetime, fetched: int, created: int, updated: int, errors: int
) -> str:
    """Add one line to the end of the run log. Earlier lines are kept.

    Input:  log_path - the log file; created if it does not exist
            started - when the run began, with a time zone
            fetched - notices found new or changed
            created, updated - note files, each counted once
            errors - notices or notes that failed
    Output: the line that was written
    """
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started_utc = started.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    # Only times and numbers go in the log: no notice text, no secrets.
    line = (f"started={started_utc} fetched={fetched} created={created} "
            f"updated={updated} errors={errors}")
    with open(log_path, "a", encoding="utf-8") as log_file:   # "a" = append
        log_file.write(line + "\n")
    return line
