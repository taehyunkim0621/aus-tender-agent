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

# Local settings that must stay out of Git. Found next to this file, so it works
# no matter which folder the program is started from.
ENV_FILE = Path(__file__).parent / ".env"


def read_env_file(env_path: Path = ENV_FILE) -> dict[str, str]:
    """Input:  env_path - a file of NAME="value" lines
    Output: {name: value}; empty if the file does not exist
    """
    settings_by_name = {}
    if not env_path.exists():
        return settings_by_name
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        # partition splits at the first "=": (before, "=", after)
        name, _, value = line.partition("=")
        settings_by_name[name.strip()] = value.strip().strip("\"'")
    return settings_by_name
