import os
import re
from collections import Counter
from datetime import datetime
from html import escape
from pathlib import Path

from config import LOCAL_TIME

# The attribution each source needs. The Victorian site reserves copyright and
# gives no open licence, so its line only says where the data came from.
LICENCE_LINES = {
    "AusTender": "Contains AusTender data, Department of Finance (CC BY 3.0 AU)",
    "Buying for Victoria": "Source: Buying for Victoria, © State of Victoria",
}
SOURCE_URL = "https://api.tenders.gov.au/ocds/findById/{id}"

NOTICE_ID = re.compile(r"CN\d+|VIC-\d+")    # AusTender or Buying for Victoria
FORBIDDEN_IN_NAMES = re.compile(r'[\\/:*?"<>|#^\[\]\x00-\x1f]')


def clean_text(text: str) -> str:
    """Make free text (titles, summaries) safe for a note body.

    Input:  text - a title or summary, which may hold outside data
    Output: the text on one line, without [ ] (links) or # (tags), and with
            & < > escaped so that HTML is shown as text, not run
    """
    text = re.sub(r"[\[\]#]", "", str(text))
    text = escape(text, quote=False)       # after removing #, so entities stay whole
    return " ".join(text.split())          # also collapses newlines and extra spaces


def safe_name(text: str) -> str:
    """Make an agency or supplier name safe as a file name and [[link]] text.
    Raises ValueError if nothing is left after cleaning.
    """
    name = FORBIDDEN_IN_NAMES.sub(" ", str(text))
    name = " ".join(name.split()).strip(". ")   # no leading dot = no hidden file
    name = name[:100].strip(". ")
    if not name:
        raise ValueError(f"name is empty after cleaning: {text!r}")
    return name


def is_open_tender(notice: dict) -> bool:
    """Output: True for a Victorian tender, False for an awarded AusTender contract."""
    return notice["source"] == "Buying for Victoria"


def notice_line(notice: dict, detail: str) -> str:
    """Input:  notice - summarised notice; detail - text shown after the agency
    Output: one "- [[id]] title ([[agency]], detail)" line for the index
    """
    return (f"- [[{notice['id']}]] {clean_text(notice['title'])} "
            f"([[{safe_name(notice['agency'])}]], {detail})")


def notice_path(notice: dict) -> str:
    """Output: where the notice's note goes inside the vault, e.g.
    "Notices/Awarded/CN3400100.md" or "Notices/Tender/VIC-341109.md"
    """
    folder = "Tender" if is_open_tender(notice) else "Awarded"
    return f"Notices/{folder}/{notice['id']}.md"


def licence_text(notices: list[dict]) -> str:
    """Output: one attribution line for each source found in these notices."""
    sources = sorted({notice["source"] for notice in notices})
    return "\n".join(LICENCE_LINES[source] for source in sources)


def unify_names(notices: list[dict]) -> list[dict]:
    """AusTender spells some companies with different capitals ("GHD PTY LTD",
    "GHD Pty Ltd"). Give each one a single spelling: the one on its oldest
    notice (lowest ID), so newer notices do not rename existing files.

    Input:  notices - list of summarised notices
    Output: copies in the same order; the originals are not changed
    """
    spellings = {}   # (field, lower-case name) -> chosen spelling
    for notice in sorted(notices, key=lambda notice: str(notice.get("id"))):
        for field in ("agency", "supplier"):
            name = " ".join(str(notice.get(field) or "").split())
            spellings.setdefault((field, name.casefold()), name)

    unified_notices = []
    for notice in notices:
        unified_notice = dict(notice)
        for field in ("agency", "supplier"):
            if notice.get(field) is not None:     # an open tender has no supplier
                name = " ".join(str(notice[field]).split())
                unified_notice[field] = spellings[(field, name.casefold())]
        unified_notices.append(unified_notice)
    return unified_notices


def render_notice(notice: dict) -> str:
    """Input:  notice - summarised notice
    Output: full text of its note. Writes nothing.
    """
    if not NOTICE_ID.fullmatch(notice["id"]):
        raise ValueError(f"unexpected notice id: {notice['id']!r}")

    agency = safe_name(notice["agency"])
    # An open tender has no supplier and no value, so those lines are left out
    # rather than filled with a made-up "None" or 0.
    value_line = ""
    if notice["value_aud"] is not None:
        value_line = f"value_aud: {notice['value_aud']:.2f}\n"
    detail_lines = [f"**Agency:** [[{agency}]]"]
    if notice["supplier"] is not None:
        detail_lines.append(f"**Supplier:** [[{safe_name(notice['supplier'])}]]")
    if notice["source"] == "Buying for Victoria":
        detail_lines += [
            f"**RFx number:** {clean_text(notice['rfx_number'])}",
            f"**UNSPSC:** {clean_text(', '.join(notice['unspsc_codes']))}",
            f"**Opened:** {notice['start_date']}",
            f"**Closes:** {notice['end_date']}",
        ]
        source_url = notice["url"]      # built by parse_vic from the row number
    else:
        source_url = SOURCE_URL.format(id=notice["id"])
    details = "\n".join(detail_lines)
    if is_open_tender(notice):
        kind_tag, status = "tender", f"Open tender, closes {notice['end_date']}"
    else:
        kind_tag, status = "awarded", "Awarded contract"
    # Tags are limited to our fixed lists, so they are safe inside the header.
    tags = ", ".join([kind_tag, *notice["tags"]])

    return f"""---
id: {notice["id"]}
source: {notice["source"]}
{value_line}start_date: {notice["start_date"]}
end_date: {notice["end_date"]}
category: {notice["category"]}
tags: [{tags}]
---
# {clean_text(notice["title"])}

**Status:** {status}
{details}

## Summary
{clean_text(notice["summary"])}

## Source
{source_url}

{licence_text([notice])}
"""


def group_by(notices: list[dict], field: str) -> dict[str, list[dict]]:
    """Input:  field - "agency" or "supplier"
    Output: dict of cleaned name -> its notices. The cleaned name matches the
            file name, so each group is exactly one note.
    """
    notices_by_name = {}
    for notice in notices:
        if notice[field] is None:
            continue                # no supplier yet, so no supplier note
        try:
            name = safe_name(notice[field])
        except ValueError as error:
            print(f"skipped {notice.get('id')} in {field} notes: {error}")
            continue
        notices_by_name.setdefault(name, []).append(notice)
    return notices_by_name


def render_entity(name: str, entity_type: str, notices: list[dict]) -> str:
    """Input:  name - the agency or supplier; entity_type - "agency" or "supplier"
            notices - its notices
    Output: text of one agency or supplier note, linking to each of its notices.
    Totals use value_aud from the source data, never a number from the model.
    """
    # Biggest first; notices with no value go last.
    notices_by_value = sorted(
        notices, key=lambda notice: (-(notice["value_aud"] or 0), notice["id"]))
    known_values = [notice["value_aud"] for notice in notices if notice["value_aud"] is not None]
    total_value = sum(known_values)
    total_line = f"total_value_aud: {total_value:.2f}\n" if known_values else ""
    total_shown = f"${total_value:,.2f}" if known_values else "not published"
    notice_lines = "\n".join(
        f"- [[{notice['id']}]] {clean_text(notice['title'])}"
        + ("" if notice["value_aud"] is None else f" (${notice['value_aud']:,.2f})")
        for notice in notices_by_value
    )
    return f"""---
type: {entity_type}
notice_count: {len(notices_by_value)}
{total_line}---
# {name}

**Notices:** {len(notices_by_value)}
**Total value:** {total_shown}

## Notices
{notice_lines}

{licence_text(notices)}
"""


NEWEST_COUNT = 20
TOP_AGENCIES_COUNT = 10


def render_index(
    notices: list[dict], new_dates: dict[str, str] | None = None, today: str | None = None
) -> str:
    """Input:  notices - list of summarised notices
            new_dates - {notice_id: "YYYY-MM-DD" added} for "New this week"
            today - Australian date "YYYY-MM-DD"; pass one to test
    Output: the front page: notices added this week, newest awarded contracts
            (by start date), open tenders (soonest closing first) and the
            agencies with the highest total contract value.
    """
    new_dates = new_dates or {}
    today = today or datetime.now(LOCAL_TIME).date().isoformat()
    added_notices = sorted(
        (notice for notice in notices if notice["id"] in new_dates),
        key=lambda notice: (new_dates[notice["id"]], notice["id"]), reverse=True)
    added_lines = "\n".join(
        notice_line(notice, ("tender, " if is_open_tender(notice) else "")
                    + f"added {new_dates[notice['id']]}")
        for notice in added_notices
    ) or "Nothing new in the last 7 days."

    awarded_newest_first = sorted(
        (notice for notice in notices if not is_open_tender(notice)),
        key=lambda notice: (notice["start_date"], notice["id"]), reverse=True)
    awarded_lines = "\n".join(
        notice_line(notice, f"starts {notice['start_date']}")
        for notice in awarded_newest_first[:NEWEST_COUNT]
    ) or "No awarded contracts yet."

    # A tender whose closing date has passed drops off this list.
    open_tenders = sorted(
        (notice for notice in notices if is_open_tender(notice) and notice["end_date"] >= today),
        key=lambda notice: (notice["end_date"], notice["id"]))
    tender_lines = "\n".join(
        notice_line(notice, f"closes {notice['end_date']}") for notice in open_tenders
    ) or "No open tenders."

    # Ranked by value, so notices without one are not counted here.
    valued_notices = [notice for notice in notices if notice["value_aud"] is not None]
    notices_by_agency = group_by(valued_notices, "agency")
    total_by_agency = {name: sum(notice["value_aud"] for notice in agency_notices) for name, agency_notices in notices_by_agency.items()}
    top_agency_names = sorted(total_by_agency, key=lambda name: (-total_by_agency[name], name))[:TOP_AGENCIES_COUNT]
    agency_lines = "\n".join(
        f"{rank}. [[{name}]] ${total_by_agency[name]:,.2f} ({len(notices_by_agency[name])} notice{'' if len(notices_by_agency[name]) == 1 else 's'})"
        for rank, name in enumerate(top_agency_names, start=1)
    )

    return f"""# Tender Wiki

## New this week
{added_lines}

## Newest awarded contracts
{awarded_lines}

## Open tenders
{tender_lines}

## Top agencies by total value
{agency_lines}

{licence_text(notices)}
"""


def write_note(vault: str | Path, relative_path: str, text: str) -> str:
    """Write one note inside the vault. Raises ValueError for a path outside it.

    Output: "created", "updated" or "unchanged"
    """
    vault = Path(vault).resolve()
    target_path = (vault / relative_path).resolve()   # resolve() follows .. and symlinks
    if target_path == vault or not target_path.is_relative_to(vault):
        raise ValueError(f"path escapes the vault: {relative_path!r}")

    already_existed = target_path.exists()
    if already_existed and target_path.read_text(encoding="utf-8") == text:
        return "unchanged"                       # nothing to do, file keeps its timestamp

    target_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = target_path.with_name(target_path.name + ".tmp")
    temp_path.write_text(text, encoding="utf-8")
    os.replace(temp_path, target_path)                     # atomic: never a half-written note
    return "updated" if already_existed else "created"


def write_wiki(
    notices: list[dict], vault: str | Path, new_dates: dict[str, str] | None = None,
    index_name: str = "Index.md",
) -> tuple[Counter, list[str], list[dict]]:
    """Write the notice, agency, supplier and index notes.

    One bad notice is logged and skipped; it never stops the others or leaves a
    broken file.

    Input:  notices - list of summarised notices
            vault - folder to write into
            new_dates - {notice_id: date added}, passed on to render_index
            index_name - file name of the front page (the website needs index.md)
    Output: (counts, errors, written_notices)
              counts - files "created", "updated" and "unchanged"
              errors - one string per failure
              written_notices - notices whose notice note was written
    """
    counts, errors, written_notices = Counter(), [], []
    # Notes use the unified spelling. written_notices keeps the originals, so
    # the saved fingerprints still match the source data.
    unified_written = []

    for notice, unified_notice in zip(notices, unify_names(notices)):
        try:
            note_text = render_notice(unified_notice)
            write_status = write_note(vault, notice_path(notice), note_text)
        except (KeyError, ValueError, OSError) as error:
            errors.append(f"{notice.get('id')}: {error!r}")
            continue
        counts[write_status] += 1
        written_notices.append(notice)
        unified_written.append(unified_notice)

    # Agency, supplier and index notes are built only from notices that succeeded.
    for field, folder in (("agency", "Agencies"), ("supplier", "Suppliers")):
        for name, entity_notices in group_by(unified_written, field).items():
            try:
                note_text = render_entity(name, field, entity_notices)
                counts[write_note(vault, f"{folder}/{name}.md", note_text)] += 1
            except (ValueError, OSError) as error:
                errors.append(f"{folder}/{name}: {error!r}")
    try:
        counts[write_note(vault, index_name, render_index(unified_written, new_dates))] += 1
    except (ValueError, OSError) as error:
        errors.append(f"Index.md: {error!r}")

    return counts, errors, written_notices


if __name__ == "__main__":
    # Checkpoint demo: print notes, write nothing.
    import json
    import sys

    results_path = sys.argv[1] if len(sys.argv) > 1 else "ten_results.json"
    summarised_notices = json.load(open(results_path))

    if len(sys.argv) > 2:
        # python wiki.py results.json VAULT_DIR  -> really write the notes
        counts, errors, _ = write_wiki(summarised_notices, sys.argv[2])
        print(f"created: {counts['created']}  updated: {counts['updated']}  "
              f"unchanged: {counts['unchanged']}  errors: {len(errors)}")
        for error in errors:
            print("  error:", error)
        sys.exit(0)

    print(f"======== would write TenderWiki/{notice_path(summarised_notices[0])} ========")
    print(render_notice(summarised_notices[0]))

    for field, entity_type, folder in (("agency", "agency", "Agencies"), ("supplier", "supplier", "Suppliers")):
        notices_by_name = group_by(summarised_notices, field)
        biggest = max(notices_by_name, key=lambda name: len(notices_by_name[name]))
        print(f"======== {len(notices_by_name)} {entity_type} notes; showing TenderWiki/{folder}/{biggest}.md ========")
        print(render_entity(biggest, entity_type, notices_by_name[biggest]))

    print("======== would write TenderWiki/Index.md ========")
    print(render_index(summarised_notices))
