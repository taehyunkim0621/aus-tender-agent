from urllib.request import urlopen
import json
from pathlib import Path
import time
from http.client import HTTPException

URL = (
    "https://api.tenders.gov.au/ocds/findByDates/contractLastModified/"
    "2026-12-01T00:00:00Z/2026-12-02T00:00:00Z"
)

def fetch_page(url, attempts=3):
    for attempt in range(1, attempts + 1):
        try:
            with urlopen(url, timeout=30) as response:
                return response.read()
        except (OSError, HTTPException) as error:
            print(f"attempt {attempt} failed: {error}")
            if attempt < attempts:
                time.sleep(5)
    return None

def save_raw(body, filename):
    folder = Path("raw")
    folder.mkdir(exist_ok=True)
    (folder / filename).write_bytes(body)

def construction_ids(data):
    ids = set()
    for release in data["releases"]:
        for contract in release.get("contracts", []):
            for item in contract.get("items", []):
                code = item.get("classification", {}).get("id", "")
                if code.startswith(("72", "30")):
                    ids.add(contract["id"])
    return ids

def parse_page(body):
    try:
        data = json.loads(body)
    except ValueError as error:
        print(f"invalid JSON: {error}")
        return None
    if not isinstance(data, dict) or "releases" not in data:
        print("unexpected response: no releases")
        return None
    return data

def fetch_all(url, max_pages):
    found = set()
    page = 1
    while url and page <= max_pages:
        body = fetch_page(url)
        if body is None:
            print(f"stopped at page {page}: could not fetch it")
            break
        save_raw(body, f"page_{page:03d}.json")
        data = parse_page(body)
        if data is None:
            print(f"stopped at page {page}: bad response")
            break
        found |= construction_ids(data)
        print(f"page {page}: {len(found)} construction contracts so far")
        url = data.get("links", {}).get("next")
        page += 1
        time.sleep(1)


if __name__ == "__main__":
    fetch_all(URL, max_pages=3)