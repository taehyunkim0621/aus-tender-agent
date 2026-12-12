import re

LICENCE_LINE = "Contains AusTender data, Department of Finance (CC BY 3.0 AU)"
SOURCE_URL = "https://api.tenders.gov.au/ocds/findById/{id}"

NOTICE_ID = re.compile(r"CN\d+")          # AusTender contract notice numbers
FORBIDDEN_IN_NAMES = re.compile(r'[\\/:*?"<>|#^\[\]\x00-\x1f]')


def clean_text(text):
    # Free text (titles, summaries) goes into the note body. Remove characters
    # that Obsidian would treat as markup we did not intend:
    #   [ ]  would create or break links like [[Some Note]]
    #   #    "#word" would create a new tag in the graph
    text = re.sub(r"[\[\]#]", "", str(text))
    return " ".join(text.split())          # also collapses newlines and extra spaces


def safe_name(text):
    # Agency and supplier names become file names and [[link]] text, so they
    # must not contain path separators or link characters.
    name = FORBIDDEN_IN_NAMES.sub(" ", str(text))
    name = " ".join(name.split()).strip(". ")   # no leading dot = no hidden file
    name = name[:100].strip(". ")
    if not name:
        raise ValueError(f"name is empty after cleaning: {text!r}")
    return name


def render_notice(notice):
    # Returns the full text of one notice note. Writes nothing.
    if not NOTICE_ID.fullmatch(notice["id"]):
        raise ValueError(f"unexpected notice id: {notice['id']!r}")

    agency = safe_name(notice["agency"])
    supplier = safe_name(notice["supplier"])
    # Tags are limited to our fixed list, so they are safe inside the header.
    tags = ", ".join(notice["tags"])

    return f"""---
id: {notice["id"]}
source: {notice["source"]}
value_aud: {notice["value_aud"]:.2f}
start_date: {notice["start_date"]}
end_date: {notice["end_date"]}
category: {notice["category"]}
tags: [{tags}]
---
# {clean_text(notice["title"])}

**Agency:** [[{agency}]]
**Supplier:** [[{supplier}]]

## Summary
{clean_text(notice["summary"])}

## Source
{SOURCE_URL.format(id=notice["id"])}

{LICENCE_LINE}
"""


def group_by(notices, field):
    # {clean name: [notices]} for field "agency" or "supplier". Grouping by the
    # cleaned name matches the file name, so each group is exactly one note.
    groups = {}
    for notice in notices:
        try:
            name = safe_name(notice[field])
        except ValueError as error:
            print(f"skipped {notice.get('id')} in {field} notes: {error}")
            continue
        groups.setdefault(name, []).append(notice)
    return groups


def render_entity(name, kind, notices):
    # One agency or supplier note: a hub that links to each of its notices.
    # Totals use value_aud from the source data, never a number from the model.
    ordered = sorted(notices, key=lambda n: (-n["value_aud"], n["id"]))
    total = sum(n["value_aud"] for n in ordered)
    lines = "\n".join(
        f"- [[{n['id']}]] {clean_text(n['title'])} (${n['value_aud']:,.2f})"
        for n in ordered
    )
    return f"""---
type: {kind}
notice_count: {len(ordered)}
total_value_aud: {total:.2f}
---
# {name}

**Notices:** {len(ordered)}
**Total value:** ${total:,.2f}

## Notices
{lines}

{LICENCE_LINE}
"""


NEWEST_COUNT = 20
TOP_AGENCIES_COUNT = 10


def render_index(notices):
    # Front page: the newest notices (by contract start date) and the agencies
    # with the highest total contract value.
    newest = sorted(notices, key=lambda n: (n["start_date"], n["id"]), reverse=True)
    newest_lines = "\n".join(
        f"- [[{n['id']}]] {clean_text(n['title'])} "
        f"([[{safe_name(n['agency'])}]], starts {n['start_date']})"
        for n in newest[:NEWEST_COUNT]
    )

    agencies = group_by(notices, "agency")
    totals = {name: sum(n["value_aud"] for n in group) for name, group in agencies.items()}
    top = sorted(totals, key=lambda name: (-totals[name], name))[:TOP_AGENCIES_COUNT]
    top_lines = "\n".join(
        f"{rank}. [[{name}]] ${totals[name]:,.2f} ({len(agencies[name])} notice{'' if len(agencies[name]) == 1 else 's'})"
        for rank, name in enumerate(top, start=1)
    )

    return f"""# Tender Wiki

## Newest notices
{newest_lines}

## Top agencies by total value
{top_lines}

{LICENCE_LINE}
"""


if __name__ == "__main__":
    # Checkpoint demo: print notes, write nothing.
    import json
    import sys

    path = sys.argv[1] if len(sys.argv) > 1 else "ten_results.json"
    results = json.load(open(path))

    print(f"======== would write TenderWiki/Notices/{results[0]['id']}.md ========")
    print(render_notice(results[0]))

    for field, kind, folder in (("agency", "agency", "Agencies"), ("supplier", "supplier", "Suppliers")):
        groups = group_by(results, field)
        biggest = max(groups, key=lambda name: len(groups[name]))
        print(f"======== {len(groups)} {kind} notes; showing TenderWiki/{folder}/{biggest}.md ========")
        print(render_entity(biggest, kind, groups[biggest]))

    print("======== would write TenderWiki/Index.md ========")
    print(render_index(results))
