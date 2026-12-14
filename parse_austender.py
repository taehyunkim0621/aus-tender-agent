import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fetch_austender import construction_ids

# AusTender timestamps are in UTC; we show dates in Sydney time.
LOCAL_TIME = ZoneInfo("Australia/Sydney")

# Shape of one OCDS "release" (one published snapshot of a contract):
#   release["contracts"][0]  -> the contract (always exactly one per release)
#       ["id"]                 notice ID, e.g. "CN4285896"
#       ["description"]        text used as the title
#       ["value"]              {"currency": "AUD", "amount": "5375691.20"}
#       ["period"]             {"startDate": ..., "endDate": ...} in UTC
#       ["amendments"]         optional list; ids look like "CN4285896-A2"
#   release["parties"]       -> organisations; "roles" says who is who
#                               ("procuringEntity" = agency, "supplier" = winner)


def amendment_number(release: dict) -> int:
    """Version of this release: 0 = original, 1 = first amendment, and so on.

    Amendment ids end in "-A<number>", so split from the right and take it.
    """
    amendments = release["contracts"][0].get("amendments", [])
    amendment_numbers = [int(item["id"].rsplit("-A", 1)[1]) for item in amendments]
    return max(amendment_numbers, default=0)


def latest_releases(releases: list[dict]) -> dict[str, dict]:
    """Keep only the highest amendment of each contract, because an amended
    contract is published again as a new release.

    Input:  releases - list of OCDS releases
    Output: dict of contract ID -> newest release
    """
    newest_release_by_id = {}
    for release in releases:
        try:
            contract_id = release["contracts"][0]["id"]
            version = amendment_number(release)
        except (KeyError, IndexError, TypeError, ValueError) as error:
            print(f"skipped release {release.get('id')}: {error!r}")
            continue
        current_release = newest_release_by_id.get(contract_id)
        if current_release is None or version > amendment_number(current_release):
            newest_release_by_id[contract_id] = release
    return newest_release_by_id


def local_date(utc_timestamp: str) -> str:
    """Convert a UTC timestamp to a Sydney date; the day can shift.

    Example: "2027-01-01T13:00:00Z" -> "2027-01-02"
    """
    utc_time = datetime.fromisoformat(utc_timestamp)
    return utc_time.astimezone(LOCAL_TIME).date().isoformat()


def party_name(release: dict, role: str) -> str:
    """Output: name of the party with this role ("procuringEntity" or "supplier").
    Raises ValueError if there is none.
    """
    for party in release["parties"]:
        if role in party["roles"]:
            return party["name"]
    raise ValueError(f"no party with role {role}")


def to_notice(release: dict) -> dict | None:
    """Flatten one release into the small notice dict the pipeline uses.

    Input:  release - one OCDS release
    Output: parsed notice (id, source, title, agency, supplier, value_aud,
            start_date, end_date), or None if the release is malformed, so one
            bad record never crashes the run
    """
    try:
        contract = release["contracts"][0]
        if contract["value"]["currency"] != "AUD":
            raise ValueError("value is not in AUD")
        agency = party_name(release, "procuringEntity")
        supplier = party_name(release, "supplier")
        # A null or empty name would be refused by the database later.
        if not agency or not supplier:
            raise ValueError("missing agency or supplier name")
        return {
            "id": contract["id"],
            "source": "AusTender",
            # split() with no argument + join collapses newlines and repeated spaces
            "title": " ".join(contract["description"].split()),
            "agency": agency,
            "supplier": supplier,
            # the API sends the amount as a string, so convert it to a number
            "value_aud": float(contract["value"]["amount"]),
            "start_date": local_date(contract["period"]["startDate"]),
            "end_date": local_date(contract["period"]["endDate"]),
        }
    # AttributeError: a null description has no .split()
    except (AttributeError, KeyError, IndexError, TypeError, ValueError) as error:
        print(f"skipped release {release.get('id')}: {error!r}")
        return None


def load_notices(raw_dir: str = "raw") -> tuple[list[dict], int]:
    """Turn the saved raw files into one parsed notice per construction contract.

    Output: (notices, construction_contract_count)
    """
    releases = []
    for raw_path in sorted(Path(raw_dir).glob("*.json")):
        releases += json.loads(raw_path.read_bytes())["releases"]
    construction_contract_ids = construction_ids({"releases": releases})
    newest_release_by_id = latest_releases(releases)
    notices = [to_notice(newest_release_by_id[contract_id]) for contract_id in construction_contract_ids if contract_id in newest_release_by_id]
    notices = [notice for notice in notices if notice is not None]
    notices.sort(key=lambda notice: notice["id"])
    return notices, len(construction_contract_ids)


if __name__ == "__main__":
    releases = []
    for raw_path in sorted(Path("raw").glob("*.json")):
        releases += json.loads(raw_path.read_bytes())["releases"]

    # Two passes: pick construction contracts (UNSPSC 72/30), then pick the
    # newest version of each so amendments don't create duplicates.
    construction_contract_ids = construction_ids({"releases": releases})
    newest_release_by_id = latest_releases(releases)
    construction_releases = {contract_id: newest_release_by_id[contract_id] for contract_id in construction_contract_ids}

    notices = [to_notice(release) for release in construction_releases.values()]
    notices = [notice for notice in notices if notice is not None]
    notices.sort(key=lambda notice: notice["id"])

    print(f"construction contracts: {len(construction_releases)}")
    print(f"notices parsed: {len(notices)}")
    for notice in notices[:10]:
        print(json.dumps(notice, indent=2))
