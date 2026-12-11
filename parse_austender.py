import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fetch_austender import construction_ids

LOCAL_TIME = ZoneInfo("Australia/Sydney")


def amendment_number(release):
    amendments = release["contracts"][0].get("amendments", [])
    numbers = [int(item["id"].rsplit("-A", 1)[1]) for item in amendments]
    return max(numbers, default=0)


def latest_releases(releases):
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
    moment = datetime.fromisoformat(text)
    return moment.astimezone(LOCAL_TIME).date().isoformat()


def party_name(release, role):
    for party in release["parties"]:
        if role in party["roles"]:
            return party["name"]
    raise ValueError(f"no party with role {role}")


def to_notice(release):
    try:
        contract = release["contracts"][0]
        if contract["value"]["currency"] != "AUD":
            raise ValueError("value is not in AUD")
        return {
            "id": contract["id"],
            "source": "AusTender",
            "title": " ".join(contract["description"].split()),
            "agency": party_name(release, "procuringEntity"),
            "supplier": party_name(release, "supplier"),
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
