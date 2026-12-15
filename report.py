"""The email report: turns the numbers from one run into text. Sends nothing."""

from datetime import datetime

from config import LOCAL_TIME

LARGEST_SHOWN = 5       # new contracts listed, biggest first
ERRORS_SHOWN = 10       # error lines listed; the count still covers all of them
LINE_LENGTH = 150       # longer titles and errors are cut off


def one_line(text: str) -> str:
    """Input:  text - a title or error message, which may hold outside data
    Output: the text on a single line, at most LINE_LENGTH characters
    """
    return " ".join(text.split())[:LINE_LENGTH]


def build_report(
    *,
    started: datetime,
    collected: int,
    tenders_collected: int = 0,
    duplicates: int,
    summarised: int,
    created: int,
    updated: int,
    errors: list[str],
    new_notices: list[dict],
    crashed: bool = False,
) -> tuple[str, str]:
    """Write the email for one run. All arguments are passed by name.

    Input:  started - when the run began, with a time zone
            collected - notices found new or changed
            tenders_collected - how many of those are open tenders; the rest
                                are awarded contracts
            duplicates - notices skipped because they were already saved
            summarised - notices summarised, tagged and saved
            created, updated - note files
            errors - one short description per failure
            new_notices - parsed notices that are new in this run
            crashed - True if a critical error stopped the run
    Output: (subject, body), both plain text
    """
    if crashed:
        status = "failure"
    elif errors:
        status = "partial success"
    else:
        status = "success"

    started_local = started.astimezone(LOCAL_TIME)
    subject = f"Tender agent: {status}, {started_local:%Y-%m-%d}"

    lines = [
        f"Run started:        {started_local:%Y-%m-%d %H:%M %Z}",
        f"Status:             {status}",
        f"Notices collected:  {collected}",
        f"  contracts:        {collected - tenders_collected}",
        f"  open tenders:     {tenders_collected}",
        f"Duplicates skipped: {duplicates}",
        f"Summarised:         {summarised}",
        f"Notes created:      {created}",
        f"Notes updated:      {updated}",
        f"Errors:             {len(errors)}",
    ]
    lines += [f"  {one_line(error)}" for error in errors[:ERRORS_SHOWN]]
    if len(errors) > ERRORS_SHOWN:
        lines.append(f"  and {len(errors) - ERRORS_SHOWN} more")

    # Open tenders have no value, so they cannot be ranked.
    valued_notices = [notice for notice in new_notices if notice["value_aud"] is not None]
    largest_notices = sorted(
        valued_notices, key=lambda notice: notice["value_aud"], reverse=True
    )[:LARGEST_SHOWN]
    # "5 largest" is only true when there are more than 5 to choose from.
    if len(valued_notices) > LARGEST_SHOWN:
        heading = f"{LARGEST_SHOWN} largest new contracts:"
    else:
        heading = "New contracts, largest first:"
    lines += ["", heading]
    lines += [
        f"  ${notice['value_aud']:,.2f}  {notice['id']}  {one_line(notice['title'])}"
        for notice in largest_notices
    ]
    if not largest_notices:
        lines.append("  none")

    return subject, "\n".join(lines) + "\n"
