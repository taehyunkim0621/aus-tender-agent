"""Copy the notes into the Quartz website folder. Run by hand, not by the pipeline.

The notes are written again from the database, so only notes can reach the site:
never .state/, .env or raw/. Calls no model and sends no email. Publishes
nothing by itself; that takes a git push in the site's own repository.
"""
import json
import os
import re
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path

from config import LOCAL_TIME, STATE_FILE, VAULT
from dedup import all_notices, load_state
from pipeline import added_this_week
from wiki import is_open_tender, notice_path, unify_names, write_wiki

# Set TENDER_SITE_DIR if the Quartz folder is somewhere else.
SITE_DIR = Path(os.environ.get("TENDER_SITE_DIR") or "~/tender-wiki-site").expanduser()
NOTE_FOLDERS = ("Notices", "Agencies", "Suppliers")
INDEX_HEADER = "---\ntitle: Tender Wiki\n---\n"     # the home page's title in Quartz
NEW_SHOWN = 15      # lines kept in "New this week"; the vault's Index.md lists all of them
INTRO = """
Construction notices from two Australian government sources, summarised and
tagged by a local AI model. Every name, date and amount comes from the source,
never from the AI.

- **Awarded contracts** (`Notices/Awarded`) come from AusTender: contracts already
  given to a supplier.
- **Open tenders** (`Notices/Tender`) come from Buying for Victoria: requests for
  bids, so there is no supplier or value yet.

Use the search box, or start from the lists below.
"""
# A name ending in a dot and a few letters, like "BALLIAN TECHNIKI S.A", looks to
# Quartz like a file name ending ".A", so links to it break.
STATUS_LINE = re.compile(r"\*\*Status:\*\* (.*)\n")   # the line wiki.py writes under the title
LOOKS_LIKE_EXTENSION = re.compile(r"\.[^. ]+")


def add_titles(content_dir: Path, notices: list[dict]) -> None:
    """Give each notice a website title and a coloured status box.

    Input:  content_dir - the site's content folder; notices - summarised notices
    The title goes in the header, like "Project management – Department of
    Defence – GHD PTY LTD", so lists, search and the graph show the agency and,
    for an awarded contract, the supplier. The
    "# title" heading is removed, because Quartz prints the header title.
    The "**Status:**" line becomes a green or amber box, the value is written
    as money, like "$135,675.90", and a tender's dates are named opened and closes.
    """
    # The same spellings as in the notes, so a title matches the supplier's page.
    for notice in unify_names(notices):
        note_path = content_dir / notice_path(notice)
        if not note_path.exists():      # this notice's note failed to write
            continue
        # The header ends at the first "\n---\n"; the heading is the body's first line.
        header, _, body = note_path.read_text(encoding="utf-8").partition("\n---\n")
        if not body.startswith("# "):
            raise ValueError(f"unexpected note layout: {note_path.name}")
        body = body.split("\n", 1)[1].lstrip("\n")        # drop the heading line and the blank line after it
        # json.dumps quotes the title, so a quote or colon in it cannot break the header.
        # The kind is shown by the folder and the coloured box, so it is not repeated here.
        parts = [notice["title"], notice["agency"]]
        if notice["supplier"] is not None:      # an open tender has none yet
            parts.append(notice["supplier"])
        # Quartz's search box shows titles as HTML and only removes tags other than
        # <span>, so "<span onmouseover=...>" would run. No < or > means no tags.
        full_title = re.sub(r"[<>]", "", " – ".join(parts))
        title = json.dumps(" ".join(full_title.split()), ensure_ascii=False)
        # "> [!success] text" is an Obsidian callout: a coloured box on the site.
        box_type = "warning" if is_open_tender(notice) else "success"
        body = STATUS_LINE.sub(lambda match: f"> [!{box_type}] {match.group(1)}\n\n", body, count=1)
        if notice["value_aud"] is not None:
            # As text, the website shows it as money and lines it up with the other rows.
            header = re.sub(r"^value_aud: .*$", f'value_aud: "${notice["value_aud"]:,.2f}"',
                            header, count=1, flags=re.MULTILINE)
        if is_open_tender(notice):
            # For a tender these two dates are when it opened and when it closes.
            header = header.replace("\nstart_date: ", "\nopened: ").replace("\nend_date: ", "\ncloses: ")
        note_path.write_text(f"{header}\ntitle: {title}\n---\n\n{body}", encoding="utf-8")


def rename_dotted_names(content_dir: Path) -> int:
    """Remove dots from names Quartz would mistake for file extensions, in the
    file names and in every [[link]] to them.

    Output: how many names were renamed
    """
    renames = {}      # old name -> new name, e.g. {"BALLIAN TECHNIKI S.A": "BALLIAN TECHNIKI SA"}
    for folder in ("Agencies", "Suppliers"):
        for note_path in (content_dir / folder).glob("*.md"):
            if LOOKS_LIKE_EXTENSION.fullmatch(Path(note_path.stem).suffix):
                renames[note_path.stem] = note_path.stem.replace(".", "")
                note_path.rename(note_path.with_name(renames[note_path.stem] + ".md"))
    for note_path in content_dir.rglob("*.md"):
        text = note_path.read_text(encoding="utf-8")
        new_text = text
        for old_name, new_name in renames.items():
            new_text = new_text.replace(f"[[{old_name}]]", f"[[{new_name}]]")
        if new_text != text:
            note_path.write_text(new_text, encoding="utf-8")
    return len(renames)


def shorten_new_this_week(index_text: str) -> str:
    """Input:  index_text - the home page text
    Output: the same text with "New this week" cut to NEW_SHOWN lines and a
            line saying how many more there are
    """
    heading = "## New this week\n"
    start = index_text.index(heading) + len(heading)
    end = index_text.index("\n## ", start)         # where the next section begins
    lines = index_text[start:end].strip("\n").splitlines()
    if len(lines) <= NEW_SHOWN:
        return index_text
    kept_lines = lines[:NEW_SHOWN] + ["", f"…and {len(lines) - NEW_SHOWN} more added in the last 7 days."]
    return index_text[:start] + "\n".join(kept_lines) + "\n" + index_text[end:]


def export_site(site_dir: Path, state_path: Path) -> tuple[Counter, list[str]]:
    """Replace the site's notes with the ones in the database.

    Input:  site_dir - the Quartz folder; state_path - the database file
    Output: (counts, errors) as returned by write_wiki
    Raises ValueError, before deleting anything, if either input looks wrong.
    """
    # This function deletes folders, so make sure we are where we think we are.
    if not (site_dir / "quartz.config.yaml").is_file():
        raise ValueError(f"not a Quartz folder: {site_dir}")
    state = load_state(state_path)
    if not state["notices"]:
        raise ValueError(f"no saved notices in {state_path}")

    content_dir = site_dir / "content"
    # Start clean, so a note that no longer exists does not stay on the website.
    for folder in NOTE_FOLDERS:
        if (content_dir / folder).exists():
            shutil.rmtree(content_dir / folder)

    new_dates = added_this_week(state["added_dates"], datetime.now(LOCAL_TIME).date())
    notices = all_notices(state)
    counts, errors, _ = write_wiki(notices, content_dir, new_dates, index_name="index.md")
    add_titles(content_dir, notices)
    rename_dotted_names(content_dir)
    index_path = content_dir / "index.md"
    index_text = index_path.read_text(encoding="utf-8").removeprefix("# Tender Wiki\n")
    index_path.write_text(INDEX_HEADER + INTRO + shorten_new_this_week(index_text), encoding="utf-8")
    return counts, errors


if __name__ == "__main__":
    counts, errors = export_site(SITE_DIR, VAULT / STATE_FILE)
    print(f"written to {SITE_DIR / 'content'}: {sum(counts.values())} notes, errors: {len(errors)}")
    for error in errors[:10]:
        print("  error:", error)
