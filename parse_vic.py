"""Turn the saved Buying for Victoria pages into notices.

The page text is untrusted: it is only read as text, never run or followed.
"""
import json
import re
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup, Tag

from fetch_vic import SITE

# Each tender is one table row:
#   <tr id="tenderRow341109" data-tender-code="BGCT-RFT-2026-01">
#       <a class="tenderRowTitle">          title
#       <span class="line-item-detail">     "Issued by: ..." and each "UNSPSC ..."
#       <span class="opening_date">         "Tue, 24 November 2026 1:45 pm"
#       <span class="closing_date">         same format

# "UNSPSC 1: 72101500 - Building maintenance services - 70%"
# group 1 = the 8 digit code, group 2 = its name. The number and % are optional.
UNSPSC_LINE = re.compile(r"UNSPSC(?: \d+)?: (\d{8}) - (.*?)(?: - \d+%)?")


def clean_text(element: Tag) -> str:
    """Output: the element's text with newlines and repeated spaces collapsed."""
    return " ".join(element.get_text().split())


def to_date(page_date: str) -> str:
    """Input:  "Tue, 24 November 2026 1:45 pm" (already Victorian time)
    Output: "2026-11-24"
    """
    return datetime.strptime(page_date, "%a, %d %B %Y %I:%M %p").date().isoformat()


def to_notice(row: Tag) -> dict | None:
    """Flatten one table row into the notice dict the pipeline uses.

    Input:  row - one <tr> of the tender list
    Output: notice (id, source, title, agency, supplier, value_aud, start_date,
            end_date, rfx_number, unspsc_codes, url), or None if the row is
            malformed, so one bad record never crashes the run
    """
    try:
        # The site's own row number: digits only, so it is safe as a file name.
        row_number = row["id"].removeprefix("tenderRow")
        if not row_number.isdigit():
            raise ValueError("row id is not a number")
        title = clean_text(row.select_one("a.tenderRowTitle"))
        rfx_number = row["data-tender-code"].strip()

        agency = ""
        unspsc_codes = {}     # code -> name, e.g. {"72101500": "Building maintenance ..."}
        for detail in row.select("span.line-item-detail"):
            detail_text = clean_text(detail)
            unspsc_match = UNSPSC_LINE.fullmatch(detail_text)
            if detail_text.startswith("Issued by:"):
                agency = detail_text.removeprefix("Issued by:").strip()
            elif unspsc_match:
                code, code_name = unspsc_match.groups()
                unspsc_codes[code] = code_name
        if not (title and rfx_number and agency and unspsc_codes):
            raise ValueError("missing title, RFx number, agency or UNSPSC code")

        return {
            "id": f"VIC-{row_number}",
            "source": "Buying for Victoria",
            "title": title,
            "agency": agency,
            "supplier": None,      # still open, so nobody has been awarded it
            "value_aud": None,     # the list does not give a value
            "start_date": to_date(clean_text(row.select_one("span.opening_date"))),
            "end_date": to_date(clean_text(row.select_one("span.closing_date"))),
            "rfx_number": rfx_number,
            "unspsc_codes": unspsc_codes,
            # For people to click. robots.txt forbids our program from opening it.
            "url": f"{SITE}/tender/view?id={row_number}",
        }
    # AttributeError/TypeError: select_one() found nothing and returned None
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        print(f"skipped row {row.get('id')}: {error!r}")
        return None


def is_construction(notice: dict) -> bool:
    """Output: True if any of the notice's UNSPSC codes starts with 72 or 30."""
    return any(code.startswith(("72", "30")) for code in notice["unspsc_codes"])


def newest_pages(raw_dir: str) -> list[Path]:
    """Input:  raw_dir - folder holding files named vic_YYYY-MM-DD_page_NNN.html
    Output: only the pages from the latest date, in page order
    """
    pages = sorted(Path(raw_dir).glob("vic_*.html"))
    if not pages:
        return []
    # "vic_2026-12-15_page_001.html".split("_")[1] is "2026-12-15", and the
    # last file in sorted order has the latest date.
    newest_date = pages[-1].name.split("_")[1]
    return [page_path for page_path in pages if page_path.name.split("_")[1] == newest_date]


def load_vic_notices(raw_dir: str = "raw") -> tuple[list[dict], int]:
    """Read the latest fetch's pages and keep the construction notices. Older
    pages are ignored; their notices are already in the database.

    Input:  raw_dir - folder holding the vic_*.html files
    Output: (construction notices sorted by id, number of rows that were skipped)
    """
    notices_by_id = {}
    skipped_row_ids = set()     # a set, so a row on two pages counts once
    for raw_path in newest_pages(raw_dir):
        page = BeautifulSoup(raw_path.read_bytes(), "html.parser")
        for row in page.select('tr[id^="tenderRow"]'):     # id starts with tenderRow
            notice = to_notice(row)
            if notice is None:
                skipped_row_ids.add(row["id"])
            else:
                notices_by_id[notice["id"]] = notice
    construction_notices = [notice for _, notice in sorted(notices_by_id.items())
                            if is_construction(notice)]
    return construction_notices, len(skipped_row_ids)


if __name__ == "__main__":
    notices, skipped_count = load_vic_notices()
    print(f"construction notices: {len(notices)}, rows skipped: {skipped_count}")
    for notice in notices[:3]:
        print(json.dumps(notice, indent=2))
