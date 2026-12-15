"""Download the open tenders list from Buying for Victoria into raw/.

Crawling rules followed here: robots.txt is obeyed, there are at least 5 seconds
between requests, at most 10 list pages are read per run, and the User-Agent says
who is asking. Only the public list is read; no log in.
"""
import time
from datetime import datetime
from http.client import HTTPException
from urllib.request import Request, urlopen
from urllib.robotparser import RobotFileParser

from config import LOCAL_TIME, read_env_file
from fetch_austender import save_raw

SITE = "https://www.tenders.vic.gov.au"
LIST_URL = f"{SITE}/tenders/open"
DELAY_SECONDS = 5
MAX_PAGES = 10
ROW_MARKER = 'id="tenderRow'    # each tender in the list is a table row with this id


def build_user_agent(settings_by_name: dict[str, str]) -> str:
    """Input:  settings_by_name - what read_env_file() returned
    Output: the User-Agent text; raises ValueError if .env is not filled in
    """
    contact_name = settings_by_name.get("CRAWLER_CONTACT_NAME", "")
    contact_email = settings_by_name.get("CRAWLER_CONTACT_EMAIL", "")
    if contact_name in ("", "your-name"):
        raise ValueError("set CRAWLER_CONTACT_NAME in .env")
    if "@" not in contact_email or contact_email.endswith("@example.com"):
        raise ValueError("set CRAWLER_CONTACT_EMAIL in .env")
    user_agent = f"aus-tender-agent/1.0 ({contact_name}; {contact_email})"
    if not user_agent.isascii():
        raise ValueError("use plain English letters in the .env contact settings")
    return user_agent


def polite_get(url: str, user_agent: str) -> bytes | None:
    """Wait, then request one address once.

    Input:  url - the address; user_agent - who we say we are
    Output: the raw response, or None if it failed. There is no retry: the next
            daily run tries again.
    """
    time.sleep(DELAY_SECONDS)
    request = Request(url, headers={"User-Agent": user_agent})
    try:
        with urlopen(request, timeout=30) as response:
            # urlopen follows redirects, so check we were not sent somewhere else.
            if response.url != url:
                print(f"not using {url}: redirected to {response.url}")
                return None
            return response.read()
    except (OSError, HTTPException) as error:
        print(f"could not fetch {url}: {error}")
        return None


def load_robots_rules(user_agent: str) -> RobotFileParser | None:
    """Output: the site's robots.txt rules, or None if they could not be read."""
    response_body = polite_get(f"{SITE}/robots.txt", user_agent)
    if response_body is None:
        return None
    robots_rules = RobotFileParser()
    robots_rules.parse(response_body.decode("utf-8", errors="replace").splitlines())
    return robots_rules


def page_url(page_number: int) -> str:
    """Input: 1, 2, ... Output: the address of that page of the list."""
    return LIST_URL if page_number == 1 else f"{LIST_URL}?page={page_number}"


def has_next_page(html_text: str, page_number: int) -> bool:
    """Output: True if this page links to the page after it."""
    # The closing quote stops "page=1" from also matching "page=10".
    return f'/tenders/open?page={page_number + 1}"' in html_text


def fetch_vic() -> bool:
    """Download the list pages and save each one in raw/.

    Output: True only if the last page was reached, so nothing is missing
    """
    try:
        user_agent = build_user_agent(read_env_file())
    except ValueError as error:
        print(f"not fetching: {error}")
        return False
    robots_rules = load_robots_rules(user_agent)
    if robots_rules is None:
        print("not fetching: robots.txt could not be read")
        return False

    run_date = datetime.now(LOCAL_TIME).date().isoformat()     # "2026-12-15"
    for page_number in range(1, MAX_PAGES + 1):
        url = page_url(page_number)
        if not robots_rules.can_fetch(user_agent, url):
            print(f"stopped: robots.txt does not allow {url}")
            return False
        response_body = polite_get(url, user_agent)
        if response_body is None:
            return False
        html_text = response_body.decode("utf-8", errors="replace")
        # Saved only after this check, so raw/ never holds an error page.
        if ROW_MARKER not in html_text:
            print(f"stopped: page {page_number} has no tender rows")
            return False
        save_raw(response_body, f"vic_{run_date}_page_{page_number:03d}.html")
        print(f"page {page_number}: saved {html_text.count(ROW_MARKER)} rows")
        if not has_next_page(html_text, page_number):
            print(f"reached the end after {page_number} pages")
            return True
    print(f"stopped early: read the limit of {MAX_PAGES} pages, more remain")
    return False


if __name__ == "__main__":
    fetch_vic()
