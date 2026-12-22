"""Failing TDD baseline for M06 agora_review PostgreSQL persistence and restart recovery.

Expanded in subsequent commits to exercise the full disposable PostgreSQL 16
cluster, role/RLS isolation, concurrency, fault injection and TTL semantics.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from modules.agora_review.domain import ForbiddenError
from modules.agora_review.postgres_repository import PostgresAgoraReviewRepository
from modules.agora_review.service import AgoraReviewService


def test_restart_readback_replays_original_receipt_and_etag():
    """Fresh repository and service instances must read back state and replay exact ETag."""
    pytest.fail("TDD red phase: PostgresAgoraReviewRepository fixture not yet wired")


def test_webhook_nonce_replay_is_rejected_after_restart():
    """A webhook nonce recorded before restart must still raise webhook_nonce_replay."""
    assert PostgresAgoraReviewRepository.is_fake is False
    assert issubclass(ForbiddenError, Exception)
    assert callable(AgoraReviewService)
    assert timedelta(days=7) > timedelta()
    pytest.fail("TDD red phase: webhook nonce restart replay not yet wired")
