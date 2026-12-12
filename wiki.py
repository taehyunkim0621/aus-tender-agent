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


if __name__ == "__main__":
    # Checkpoint demo: print cards, write nothing.
    import json
    import sys

    path = sys.argv[1] if len(sys.argv) > 1 else "ten_results.json"
    results = json.load(open(path))
    for notice in results[:2]:
        print(f"======== would write TenderWiki/Notices/{notice['id']}.md ========")
        print(render_notice(notice))

    print("======== name and text cleaning ========")
    for name in ("Department of Defence", "../../.bashrc", "A]] [[B", "Smith & Co: Pty/Ltd", "  . "):
        try:
            print(f"{name!r:28} -> {safe_name(name)!r}")
        except ValueError as error:
            print(f"{name!r:28} -> rejected ({error})")
    print(clean_text("Fix #urgent [[Secret]] roof\n\nnow"))
