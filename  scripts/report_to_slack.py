"""
Reports the outcome of a bug-fix attempt back into the original Slack
thread, and swaps the :eyes: reaction for either a checkmark (fixed) or a
raised hand (escalated to a human).

NOTE: This reads the "STATUS:" line we asked Claude to emit in the workflow
prompt, from the action's execution log file. The exact output name/shape
(`execution_file` vs. a structured JSON output) has changed across
versions of anthropics/claude-code-action — confirm the current mechanism
and adjust the `extract_status` function accordingly before relying on
this in anything but the dummy repo.
"""

import os
import re

from slack_sdk import WebClient

SLACK_BOT_TOKEN = os.environ["SLACK_BOT_TOKEN"]
CHANNEL_ID = os.environ["SLACK_CHANNEL_ID"]
BUG_TS = os.environ["BUG_TS"]
EXECUTION_FILE = os.environ.get("CLAUDE_RESULT", "")

client = WebClient(token=SLACK_BOT_TOKEN)


def extract_status(execution_file_path):
    if not execution_file_path or not os.path.exists(execution_file_path):
        return None
    with open(execution_file_path, "r", errors="ignore") as f:
        content = f.read()
    match = re.search(r"^STATUS:\s*(.+)$", content, re.MULTILINE)
    return match.group(1).strip() if match else None


def report():
    status = extract_status(EXECUTION_FILE)

    if status and status.upper().startswith("ESCALATE"):
        client.reactions_add(channel=CHANNEL_ID, timestamp=BUG_TS, name="raised_hand")
        client.chat_postMessage(
            channel=CHANNEL_ID,
            thread_ts=BUG_TS,
            text=f"I wasn't able to confidently fix this automatically: {status}",
        )
    elif status and status.startswith("http"):
        client.reactions_add(channel=CHANNEL_ID, timestamp=BUG_TS, name="white_check_mark")
        client.chat_postMessage(
            channel=CHANNEL_ID,
            thread_ts=BUG_TS,
            text=f"I looked into this and opened a draft PR for review: {status}",
        )
    else:
        # Couldn't parse a clear outcome — treat as needing a human rather
        # than staying silent.
        client.reactions_add(channel=CHANNEL_ID, timestamp=BUG_TS, name="raised_hand")
        client.chat_postMessage(
            channel=CHANNEL_ID,
            thread_ts=BUG_TS,
            text="I attempted this but couldn't confirm a clean outcome — flagging for a human to check.",
        )


if __name__ == "__main__":
    report()
