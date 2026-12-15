#!/usr/bin/env bash
# Publish the latest notes to the website: export them, commit, push.
#
# Run by the systemd service after a successful pipeline run. It only ever stages
# files under content/ of the site repository, so nothing else can be published.
# Pushing to GitHub makes GitHub Actions rebuild and deploy the site.
set -euo pipefail

AGENT_DIR="$(cd "$(dirname "$0")" && pwd)"
# TENDER_SITE_DIR is the same setting publish_site.py reads.
export TENDER_SITE_DIR="${TENDER_SITE_DIR:-$HOME/tender-wiki-site}"
# Never wait for a password or a question: a background run has nobody to answer.
export GIT_TERMINAL_PROMPT=0
export GIT_SSH_COMMAND="ssh -o BatchMode=yes"

# 1. Rewrite the site's content/ folder from the database. The database path is
#    relative to the agent folder, so run from there.
cd "$AGENT_DIR"
.venv/bin/python publish_site.py

cd "$TENDER_SITE_DIR"
if [ "$(git branch --show-current)" != "main" ]; then
    echo "stop: the site repository is not on the main branch" >&2
    exit 1
fi

# 2. Stage only content/. Stop if anything else is staged.
git add content
if git diff --cached --quiet; then
    echo "no changes to publish"
    exit 0
fi
if git diff --cached --name-only | grep -v '^content/' | grep -q .; then
    echo "stop: something outside content/ is staged" >&2
    exit 1
fi

# 3. Describe the change. "git diff --name-status" prints one line per file:
#    "A<tab>path" (added), "M<tab>path" (modified) or "D<tab>path" (deleted).
count_status() {    # $1 = A, M or D; counts the files under content/Notices/
    git diff --cached --name-status -- content/Notices | grep -c "^$1" || true
}
new_count=$(count_status A)
changed_count=$(count_status M)
removed_count=$(count_status D)
other_count=$(git diff --cached --name-only -- content | grep -vc '^content/Notices/' || true)
message="Update notes $(date +%F): $new_count new, $changed_count changed"
[ "$removed_count" -gt 0 ] && message="$message, $removed_count removed"
message="$message ($other_count other pages)"

# 4. Commit as the robot, not as a person, then push.
git -c user.name="tender-agent (automated)" \
    -c user.email="tender-agent@users.noreply.github.com" \
    commit -q -m "$message"
git push -q origin main
echo "published: $message"
