from urllib.request import urlopen
import json
from pathlib import Path
import time
from http.client import HTTPException
from urllib.error import HTTPError

BASE_URL = "https://api.tenders.gov.au/ocds/findByDates/contractLastModified"
NO_RECORDS_CODE = 100   # the API's errorCode for "No Records found for Date Range"

def build_url(start_date: str, end_date: str) -> str:
    """Input: two dates as "YYYY-MM-DD". Output: the API address for that range."""
    return f"{BASE_URL}/{start_date}T00:00:00Z/{end_date}T00:00:00Z"

def is_no_records(response_body: bytes) -> bool:
    """Input:  response_body - what the API sent
    Output: True if it says the date range holds no records
    """
    try:
        reply = json.loads(response_body)
    except ValueError:
        return False
    return isinstance(reply, dict) and reply.get("errorCode") == NO_RECORDS_CODE

def fetch_page(url: str, attempts: int = 3) -> bytes | None:
    """Download one page. Output: the raw response, or None if every attempt fails."""
    for attempt in range(1, attempts + 1):
        try:
            with urlopen(url, timeout=30) as response:
                return response.read()
        except (OSError, HTTPException) as error:
            # The API answers an empty date range with "400 Bad Request".
            if isinstance(error, HTTPError) and error.code == 400:
                error_body = error.read()
                if is_no_records(error_body):
                    return error_body
            print(f"attempt {attempt} failed: {error}")
            if attempt < attempts:
                time.sleep(5)
    return None

def save_raw(response_body: bytes, filename: str) -> None:
    """Save one untouched API response in the raw/ folder."""
    folder = Path("raw")
    folder.mkdir(exist_ok=True)
    (folder / filename).write_bytes(response_body)

def construction_ids(release_package: dict) -> set[str]:
    """Input:  release_package - dict with a "releases" list, as the API returns it
    Output: IDs of contracts with a UNSPSC code starting 72 or 30
    """
    contract_ids = set()
    for release in release_package["releases"]:
        for contract in release.get("contracts", []):
            for item in contract.get("items", []):
                code = item.get("classification", {}).get("id", "")
                if code.startswith(("72", "30")):
                    contract_ids.add(contract["id"])
    return contract_ids

def parse_page(response_body: bytes) -> dict | None:
    """Output: the parsed release package, or None if the response is not usable."""
    try:
        release_package = json.loads(response_body)
    except ValueError as error:
        print(f"invalid JSON: {error}")
        return None
    if not isinstance(release_package, dict) or "releases" not in release_package:
        print("unexpected response: no releases")
        return None
    return release_package

def fetch_all(start_date: str, end_date: str, max_pages: int) -> bool:
    """Download every page for the date range and save each one in raw/.

    Input:  start_date, end_date - "YYYY-MM-DD"
            max_pages - stop after this many pages
    Output: True only if the last page was reached, so nothing is missing
    """
    url = build_url(start_date,end_date)
    contract_ids_found = set()
    page_number = 1
    while url and page_number <= max_pages:
        response_body = fetch_page(url)
        if response_body is None:
            print(f"stopped at page {page_number}: could not fetch it")
            break
        if page_number == 1 and is_no_records(response_body):
            print("no records in this date range")
            return True     # nothing to save: raw/ holds only real data
        release_package = parse_page(response_body)
        if release_package is None:
            print(f"stopped at page {page_number}: bad response")
            break
        # Saved only after the check: one bad file in raw/ would crash every later run.
        save_raw(response_body, f"{start_date}_{end_date}_page_{page_number:03d}.json")
        contract_ids_found |= construction_ids(release_package)
        print(f"page {page_number}: {len(contract_ids_found)} construction contracts so far")
        url = release_package.get("links", {}).get("next")
        page_number += 1
        time.sleep(1)
    if url:
        # url still holds a page we did not get: a failure, or max_pages reached
        print(f"stopped early: {page_number - 1} pages saved, more remain")
        return False
    print(f"reached the end after {page_number - 1} pages")
    return True

if __name__ == "__main__":
    fetch_all("2026-10-01", "2026-11-01", max_pages=400)