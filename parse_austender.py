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


def amendment_number(release):
    # Version of this release: 0 = original, 1 = first amendment, and so on.
    # Amendment ids end in "-A<number>", so split from the right and take it.
    amendments = release["contracts"][0].get("amendments", [])
    numbers = [int(item["id"].rsplit("-A", 1)[1]) for item in amendments]
    return max(numbers, default=0)


def latest_releases(releases):
    # An amended contract is published again as a new release, so one contract
    # can appear several times. Keep only the highest amendment per contract id.
    latest = {}
    for release in releases:
        try:
            contract_id = release["contracts"][0]["id"]
            number = amendment_number(release)
        except (KeyError, IndexError, TypeError, ValueError) as error:
            print(f"skipped release {release.get('id')}: {error!r}")
            continue
        current = latest.get(contract_id)
        if current is None or number > amendment_number(current):
            latest[contract_id] = release
    return latest


def local_date(text):
    # "2027-01-01T13:00:00Z" (UTC) -> "2027-01-02" (Sydney); the day can shift.
    moment = datetime.fromisoformat(text)
    return moment.astimezone(LOCAL_TIME).date().isoformat()


def party_name(release, role):
    # Agency and supplier share one "parties" list; find the one with this role.
    for party in release["parties"]:
        if role in party["roles"]:
            return party["name"]
    raise ValueError(f"no party with role {role}")


def to_notice(release):
    # Flatten one release into the small notice dict the rest of the pipeline uses.
    # Returns None (and prints why) if the release is malformed, so one bad
    # record never crashes the run.
    try:
        contract = release["contracts"][0]
        if contract["value"]["currency"] != "AUD":
            raise ValueError("value is not in AUD")
        return {
            "id": contract["id"],
            "source": "AusTender",
            # split() with no argument + join collapses newlines and repeated spaces
            "title": " ".join(contract["description"].split()),
            "agency": party_name(release, "procuringEntity"),
            "supplier": party_name(release, "supplier"),
            # the API sends the amount as a string, so convert it to a number
            "value_aud": float(contract["value"]["amount"]),
            "start_date": local_date(contract["period"]["startDate"]),
            "end_date": local_date(contract["period"]["endDate"]),
        }
    except (KeyError, IndexError, TypeError, ValueError) as error:
        print(f"skipped release {release.get('id')}: {error!r}")
        return None


if __name__ == "__main__":
    releases = []
    for path in sorted(Path("raw").glob("*.json")):
        releases += json.loads(path.read_bytes())["releases"]

    # Two passes: pick construction contracts (UNSPSC 72/30), then pick the
    # newest version of each so amendments don't create duplicates.
    wanted = construction_ids({"releases": releases})
    latest = latest_releases(releases)
    construction = {key: latest[key] for key in wanted}

    notices = [to_notice(release) for release in construction.values()]
    notices = [notice for notice in notices if notice is not None]
    notices.sort(key=lambda notice: notice["id"])

    print(f"construction contracts: {len(construction)}")
    print(f"notices parsed: {len(notices)}")
    for notice in notices[:10]:
        print(json.dumps(notice, indent=2))
