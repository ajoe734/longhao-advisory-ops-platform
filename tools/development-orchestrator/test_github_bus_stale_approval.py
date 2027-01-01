#!/usr/bin/env python3
"""A review says something about the handoff it was read for, and nothing about one that came after it."""
from __future__ import annotations

import os
import time
import unittest
from unittest import mock

import github_bus
import test_github_bus
from test_github_bus import FULL


class StaleApprovalTests(test_github_bus.OneCardNeverStopsTheRoundTests):
    """Whole bus rounds and real board transactions, as in the class whose cards and GitHub these tests use."""

    # Its own tests run where they are written.
    locals().update(dict.fromkeys(
        unittest.defaultTestLoader.getTestCaseNames(test_github_bus.OneCardNeverStopsTheRoundTests)))

    def setUp(self):
        super().setUp()
        self.moment = None
        for name in ("update_card", "reopened_card"):
            self.enterContext(mock.patch.object(github_bus, name, side_effect=self.watched(name)))

    def watched(self, name):
        """The real function; the owner hands MIDDLE off again, once, at the moment the test chose."""
        real = getattr(github_bus, name)

        def call(config, *args, **options):
            command = args[2] if name == "update_card" else name
            self.reach(f"before {command}")
            answer = real(config, *args, **options)
            self.reach(f"after {command}")
            return answer

        return call

    def reach(self, moment):
        if moment == self.moment:
            self.moment = None
            self.handoff("MIDDLE")
            self.again = self.kept()

    def returned_then(self, *later, moment=None):
        """MIDDLE in review with a green full check, and one batch of reviews that starts by returning it."""
        self.build()
        self.again, self.moment = None, moment
        self.hand_off_all(middle_status="review")
        self.original = self.card("MIDDLE")
        self.hubs["MIDDLE"].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
        for number, state in enumerate(("CHANGES_REQUESTED", *later), 70):
            self.review("MIDDLE", number, state)

    def assert_only_the_new_handoff_counts(self, *, returned=True):
        """Three rounds leave it in review; then its own approval merges it, once."""
        for _ in range(3):
            self.assertIsNone(self.round())
            self.assertIsNotNone(self.again, "the card was never handed off again")
            card = self.card("MIDDLE")
            self.assertEqual(card["candidate_sha"], self.original["candidate_sha"])
            self.assertNotEqual(card["candidate_generation"], self.original["candidate_generation"])
            self.assertEqual(self.kept(), self.again)
            self.assertEqual(card["status"], "review")
            self.assertNotIn("reviewed_sha", card)
            # Only a return completed before the new handoff may have been written.
            self.assertEqual([row["type"] for row in self.events("reopen", "note", "candidate_approved")
                              if row["task_id"] == "MIDDLE"], ["reopen"] if returned else [])
            for receipt in self.bus_state()["tasks"]["MIDDLE"].get("board_refusals", {}).values():
                self.assertEqual(receipt["candidate_generation"], self.original["candidate_generation"])
            self.assertEqual(self.hubs["MIDDLE"].count("pr", "merge", "6"), 0)
            self.assert_other_cards_were_served()
        self.assertEqual(sorted(self.bus_state()["processed_review_ids"]),
                         [f"review:{row['id']}" for row in self.hubs["MIDDLE"].reviews])
        self.review("MIDDLE", 90, "APPROVED")
        for _ in range(3):
            self.assertIsNone(self.round())
        self.assertEqual(self.card("MIDDLE")["reviewed_sha"], self.hubs["MIDDLE"].pr["headRefOid"])
        self.assertEqual(self.merged(), ["FIRST", "MIDDLE"])
        self.assertEqual(self.hubs["MIDDLE"].count("pr", "merge", "6"), 1)
        self.assertEqual(self.dispatched(), ["LAST"])

    def test_an_approval_after_a_return_is_not_kept_for_the_next_handoff(self):
        for moment in ("after reopen", "after reopened_card", "before approve"):
            with self.subTest(moment):
                self.returned_then("APPROVED", moment=moment)
                self.assert_only_the_new_handoff_counts()

    def test_no_later_review_of_the_batch_changes_the_next_handoff(self):
        for state, moments in (("CHANGES_REQUESTED", ("after reopen", "after reopened_card")),
                               ("COMMENTED", ("after reopen", "after reopened_card", "before note"))):
            for moment in moments:
                with self.subTest(state=state, moment=moment):
                    self.returned_then(state, "APPROVED", moment=moment)
                    self.assert_only_the_new_handoff_counts()

    def test_a_return_refused_at_write_does_not_leave_the_rest_of_the_batch_for_a_new_handoff(self):
        self.returned_then("COMMENTED", "APPROVED", moment="before reopen")
        self.assert_only_the_new_handoff_counts(returned=False)

    def test_a_handoff_by_another_process_waits_until_the_review_was_written(self):
        """Workers hand off in processes of their own, also between the look at the card and the write."""
        self.returned_then("APPROVED")
        gateway, children = self.board_gateway, []

        def handed_off_meanwhile(config, command, args, **options):
            if command == "approve" and args[0] == "MIDDLE" and not children:
                children.append(os.fork())
                if not children[0]:
                    try:
                        self.handoff("MIDDLE")
                        os._exit(0)
                    finally:
                        os._exit(1)
                # Time enough for a handoff that nothing holds back.
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline and not os.waitid(
                        os.P_PID, children[0], os.WEXITED | os.WNOHANG | os.WNOWAIT):
                    time.sleep(0.02)
            return gateway(config, command, args, **options)

        with mock.patch.object(github_bus, "run_task_board_command", side_effect=handed_off_meanwhile):
            self.assertIsNone(self.round())
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(children[0], 0)[1]), 0)
        self.again = self.kept()
        self.assert_only_the_new_handoff_counts()

    def test_without_a_new_handoff_the_batch_ends_as_before(self):
        self.returned_then("APPROVED")
        for _ in range(3):
            self.assertIsNone(self.round())
            self.assertEqual(self.card("MIDDLE")["status"], "in_progress")
            self.assertNotIn("reviewed_sha", self.card("MIDDLE"))
            self.assertEqual(self.bus_state()["processed_review_ids"], ["review:70"])
            self.assert_refused_once("review:71")
            self.assertIn("must be in review", self.events("github_board_update_refused")[0]["message"])
            self.assert_other_cards_were_served()
        # Handed off after the round: the refused approval is not carried over either.
        self.handoff("MIDDLE")
        self.again = self.kept()
        self.assert_only_the_new_handoff_counts()


if __name__ == "__main__":
    unittest.main()
