"""Send the report to Slack through an incoming webhook."""

from __future__ import annotations

import re

import requests

from review_reporter.config import env

SLACK_LIMIT = 3500  # stay under Slack's per-message text limit


def to_slack_mrkdwn(md: str) -> str:
    """Rough Markdown -> Slack mrkdwn: headings and **bold** become *bold*, and "- " list
    items become "• " (Slack shows Markdown list dashes as plain dashes)."""
    md = re.sub(r"^#+\s*(.+)$", r"*\1*", md, flags=re.M)
    md = re.sub(r"^- ", "• ", md, flags=re.M)
    return re.sub(r"\*\*(.+?)\*\*", r"*\1*", md)


def post_to_slack(markdown: str, webhook: str | None = None, footer: str = "") -> bool:
    """The footer (e.g. the link to the full report) is added after truncation,
    so a long message never cuts it off."""
    webhook = webhook or env("SLACK_WEBHOOK_URL")
    if not webhook:
        return False
    text = to_slack_mrkdwn(markdown)
    if len(text) > SLACK_LIMIT:
        text = text[:SLACK_LIMIT] + "\n…_(truncated)_"
    if footer:
        text += "\n" + footer
    resp = requests.post(webhook, json={"text": text}, timeout=30)
    resp.raise_for_status()
    return True
