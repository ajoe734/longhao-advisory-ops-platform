"""M05 Decision Inbox background work."""
from __future__ import annotations

from modules.decision.service import DecisionInbox


class DecisionSourceNoticeWorker:
    """Closes open cases whose source has issued a dated expiry or withdrawal notice.

    Idempotent: a closed case is skipped, so a repeated or concurrent run records nothing more.
    It never sends anything. Each run asks the source again and keeps no list of its own.
    """

    def __init__(self, inbox: DecisionInbox) -> None:
        self.inbox = inbox

    def run_once(self) -> int:
        return self.inbox.apply_source_notices()
