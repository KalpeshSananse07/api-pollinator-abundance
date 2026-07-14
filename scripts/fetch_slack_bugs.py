"""
Fetches candidate bug reports from a Slack channel that this bot hasn't
already picked up. Designed to run inside GitHub Actions on a schedule.

Convention for this starter version: a message counts as a bug report if
it starts with "BUG:". Replace this with a real structured form/template
once you move past the dummy-repo stage (see the PRD's bug report template).

De-duplication strategy: as soon as a message is picked up, we react to it
with :eyes:. Any run that sees a message already wearing that reaction
skips it. This means Slack itself is the state store — no external
database needed for the prototype.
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
            continue  # already picked up by a previous run

        # Mark it immediately, before doing anything else, so an overlapping
        # or retried run can't grab the same bug report twice.
        try:
            client.reactions_add(channel=CHANNEL_ID, timestamp=msg["ts"], name=PICKED_UP_EMOJI)
        except Exception as e:
            # If we couldn't react (e.g. race with another run), skip it
            # rather than risk double-processing.
            print(f"Skipping {msg['ts']}: could not claim it ({e})")
            continue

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
