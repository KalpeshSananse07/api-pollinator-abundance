# Setup Walkthrough — Bug Watch and Auto-Fix (Dummy Repo Pilot)

## 1. Create a Slack app and bot token
1. Go to https://api.slack.com/apps → "Create New App" → From scratch.
2. Under **OAuth & Permissions**, add these Bot Token Scopes:
   - `channels:history` (read messages in the bug channel)
   - `chat:write` (post replies)
   - `reactions:read`
   - `reactions:write`
3. Install the app to your workspace. Copy the **Bot User OAuth Token**
   (starts with `xoxb-`).
4. Create (or pick) a channel for bug reports, e.g. `#bug-reports`, and
   invite the bot: `/invite @your-bot-name`.
5. Get the channel ID (right-click the channel → View channel details →
   copy the ID at the bottom, looks like `C0123456789`).

## 2. Add repo secrets
In the dummy repo → Settings → Secrets and variables → Actions, add:
- `SLACK_BOT_TOKEN` — the `xoxb-...` token from step 1
- `SLACK_BUG_CHANNEL_ID` — the channel ID from step 1
- `ANTHROPIC_API_KEY` — your Anthropic API key

## 3. Add the files from this starter kit
Copy into the repo:
- `.github/workflows/bug-watch.yml`
- `scripts/fetch_slack_bugs.py`
- `scripts/report_to_slack.py`
- `CLAUDE.md` (edit the off-limits paths to match this repo's real
  structure — the placeholders are generic)

Add `slack_sdk` isn't needed in a requirements file since the workflow
installs it inline, but if this repo already has a Python dependency
file, feel free to move it there instead.

## 4. Test manually before trusting the schedule
1. Post a message in the bug channel starting with `BUG:`, e.g.:
   `BUG: clicking "Save" on an empty form throws an error instead of showing a validation message. Expected: a red inline error. Actual: unhandled exception in the console.`
2. Go to the repo's Actions tab → "Bug Watch and Auto-Fix" → **Run workflow**
   (this uses the `workflow_dispatch` trigger so you don't have to wait for
   the cron schedule).
3. Watch the run. Check:
   - Did `find-new-bugs` pick up your message? (It should react with 👀.)
   - Did `process-bug` run Claude against it?
   - Did it open a draft PR, or post an escalation reply in the thread?
4. Only once this works reliably on a few test bugs should you rely on the
   cron schedule to run unattended.

## 5. Before pointing this at a real (non-dummy) repo
This starter version folds triage, reproduction, fixing, and verification
into a single Claude Code action call guided by `CLAUDE.md` and the
prompt — that's a reasonable way to get a first version working fast, but
it leans more on the model following instructions than on hard code-level
gates. Before using this on anything real, add:
- A `PreToolUse` hook enforcing the off-limits path list in code, not just
  in `CLAUDE.md` text (see the Engineering Guide, Section 5).
- An independent test-verification step that doesn't rely on the model's
  own claim that tests passed.
- A scoped GitHub App / machine identity instead of a personal token, with
  write access limited to this repo only.
- Sandbox network/filesystem restrictions beyond the default GitHub-hosted
  runner isolation.

## Known things to double-check as you build
- The exact `anthropics/claude-code-action` input names (`prompt`,
  `claude_args`, output fields) have changed across versions — confirm
  against the action's current README before your first real run.
- `execution_file` parsing in `report_to_slack.py` is a starting point,
  not guaranteed to match the action's current output shape exactly —
  print/inspect the actual output in a test run and adjust.
