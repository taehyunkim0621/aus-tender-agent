"""Settings shared by more than one module. No secrets belong in this file."""

import os
from pathlib import Path
from zoneinfo import ZoneInfo

# Dates shown in the notes are Australian dates.
LOCAL_TIME = ZoneInfo("Australia/Sydney")

# Where the notes are written. Set the TENDER_WIKI_DIR environment variable to
# use a folder outside the project; without it, ./TenderWiki is used.
# expanduser() turns "~" into your home folder.
VAULT = Path(os.environ.get("TENDER_WIKI_DIR") or "TenderWiki").expanduser()

# The state database, relative to the vault.
STATE_FILE = Path(".state") / "state.db"

# One line per run, also relative to the vault.
LOG_FILE = Path(".state") / "run.log"
