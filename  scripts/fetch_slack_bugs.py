"""
Fetches candidate bug reports from a Slack channel that this bot hasn't
already picked up. Designed to run inside GitHub Actions on a schedule.

Convention for this starter version: a message counts as a bug report if
it starts with "BUG:". Replace this with a real structured form/template
once you move past the dummy-repo stage.

De-duplication strategy: a message counts as "already claimed" once it
wears the :eyes: reaction. Unlike earlier versions of this script, THIS
script does not add that reaction itself — it only reads it. The reaction
is added later, in claim_slack_bugs.py, right before a bug is actually
handed to Claude in the process-bug job. This narrows the window where a
message could be marked "claimed" but never actually get a Slack reply:
if find-new-bugs fails, or the whole run fails before process-bug starts,
nothing has been marked yet, so the next scheduled run picks it up fresh.
"""

import os
import json
import time

from slack_sdk import WebClient

SLACK_BOT_TOKEN = os.environ["SLACK_BOT_TOKEN"]
CHANNEL_ID = os.environ["SLACK_CHANNEL_ID"]

TRIGGER_PREFIX = "BUG:"
LOOKBACK_HOURS = 24
PICKED_UP_EMOJI = "eyes"

client = WebClient(token=SLACK_BOT_TOKEN)


def find_new_bugs():
    oldest = str(time.time() - LOOKBACK_HOURS * 3600)
    resp = client.conversations_history(channel=CHANNEL_ID, oldest=oldest, limit=200)

    bugs = []
    for msg in resp.get("messages", []):
        text = (msg.get("text") or "").strip()
        if not text.startswith(TRIGGER_PREFIX):
            continue

        reactions = msg.get("reactions", [])
        if any(r["name"] == PICKED_UP_EMOJI for r in reactions):
            continue  # already claimed by a previous run's process-bug job repo

        bugs.append({
            "ts": msg["ts"],
            "text": text[len(TRIGGER_PREFIX):].strip(),
        })

    return bugs


if __name__ == "__main__":
    bugs = find_new_bugs()
    print(f"Found {len(bugs)} new bug report(s).")

    gh_output = os.environ.get("GITHUB_OUTPUT")
    if gh_output:
        with open(gh_output, "a") as f:
            f.write(f"bugs={json.dumps(bugs)}\n")
    else:
        print(json.dumps(bugs, indent=2))