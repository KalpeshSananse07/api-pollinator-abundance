"""
Marks a single bug report as "claimed" by adding the :eyes: reaction,
right before it's handed to Claude for triage/fixing.

This runs as its own step inside the process-bug matrix job, one
invocation per bug (BUG_TS identifies which Slack message). Doing the
claim here — rather than in fetch_slack_bugs.py — means a message is only
ever marked claimed once a job has actually started working on it. If the
Claude step or the report-back step fails afterward, the report step's
`if: always()` still runs and posts an outcome, so the claim always gets
followed by a Slack reply of some kind.

If two overlapping runs somehow both grab the same bug (rare, since
find-new-bugs already filters out :eyes:-reacted messages, but possible
under a race), Slack's API returns an "already_reacted" error on the
second attempt — that's treated as a harmless no-op here, not a failure.
"""

import os

from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

SLACK_BOT_TOKEN = os.environ["SLACK_BOT_TOKEN"]
CHANNEL_ID = os.environ["SLACK_CHANNEL_ID"]
BUG_TS = os.environ["BUG_TS"]
PICKED_UP_EMOJI = "eyes"

client = WebClient(token=SLACK_BOT_TOKEN)


def claim():
    try:
        client.reactions_add(channel=CHANNEL_ID, timestamp=BUG_TS, name=PICKED_UP_EMOJI)
        print(f"Claimed {BUG_TS}")
    except SlackApiError as e:
        error = e.response.get("error")
        if error == "already_reacted":
            print(f"{BUG_TS} was already claimed (likely a concurrent run) — continuing anyway.")
        else:
            # Don't block the actual bug-fix attempt just because the
            # reaction failed for some other reason (e.g. a transient
            # Slack API hiccup) — the report-back step will still leave
            # a trace of what happened either way.
            print(f"Could not claim {BUG_TS}: {error} — continuing anyway.")


if __name__ == "__main__":
    claim()
