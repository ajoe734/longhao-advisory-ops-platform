from __future__ import annotations

import json
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest import mock

THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from adapters.base import DeliveryRequest, DeliveryResult
from adapters.file_inbox import FileInboxAdapter


def review_request(number: int, agent: str = "reader") -> DeliveryRequest:
    return DeliveryRequest(
        agent_id=agent,
        provider="demo",
        delivery_mode="file_inbox",
        task_id=f"SYN-{number}",
        message=f"請審查合成本文 {number}\n保留完整內容。",
        context_files=[f"context-{number}.md"],
        metadata={"dispatch_candidate_generation": f"generation-{number}"},
    )


class FileInboxTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.inbox_settings = {}
        self.config = {
            "paths": {"status_file": str(self.root / "status.json")},
            "agents": {"reader": {"provider": "demo", "file_inbox_path": "box/reader.md"}},
            "providers": {"demo": {"file_inbox": self.inbox_settings}},
        }
        self.adapter = FileInboxAdapter(config=self.config, provider_capabilities={})

    def test_second_delivery_preserves_first_receipt(self) -> None:
        first = self.adapter.deliver(review_request(1))
        self.assertTrue(first.ok)
        original = Path(first.payload_path).read_bytes()
        second = self.adapter.deliver(review_request(2))
        self.assertTrue(second.ok)
        self.assertNotEqual(first.run_id, second.run_id)
        self.assertEqual(Path(first.payload_path).read_bytes(), original)
        self.assertNotEqual(first.payload_path, second.payload_path)

        self.assert_receipt(first, 1)
        self.assert_receipt(second, 2)
        self.assertFalse((self.root / "box/reader.md").exists())

    def assert_receipt(self, result: DeliveryResult, number: int) -> None:
        self.assertTrue(result.ok, result.error)
        self.assertTrue(result.manual_confirmation_required)
        self.assertFalse(result.auto_delivered)
        path = Path(result.payload_path)
        self.assertEqual(path, self.root / "box" / f"reader.{result.run_id}.md")
        body = path.read_text(encoding="utf-8")
        self.assertIn(result.run_id, body)
        self.assertIn(f"`SYN-{number}`", body)
        self.assertIn(f"`generation-{number}`", body)
        self.assertIn(review_request(number).message, body)
        self.assertTrue(body.endswith(f"## Context Files\n- `context-{number}.md`\n"))

    def test_parallel_deliveries_survive_receipt_and_adapter_reload(self) -> None:
        barrier = Barrier(8, timeout=10)

        def deliver(number: int) -> DeliveryResult:
            barrier.wait()
            return self.adapter.deliver(review_request(number))

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(deliver, range(8)))
        self.assertEqual(len({r.run_id for r in results}), 8)
        self.assertEqual(len({r.payload_path for r in results}), 8)
        receipts = self.root / "receipts.json"
        receipts.write_text(json.dumps([r.as_dict() for r in results]), encoding="utf-8")

        restarted = FileInboxAdapter(config=json.loads(json.dumps(self.config)), provider_capabilities={})
        self.assert_receipt(restarted.deliver(review_request(8)), 8)
        for number, data in enumerate(json.loads(receipts.read_text(encoding="utf-8"))):
            self.assert_receipt(DeliveryResult(**data), number)

    def test_recipient_paths_and_editor_use_only_published_payloads(self) -> None:
        legacy = self.root / "box/reader.md"
        legacy.parent.mkdir()
        legacy.write_text("pre-existing", encoding="utf-8")
        self.config["agents"].update({"other": {"provider": "demo"}, "third": {"provider": "demo"}})
        self.inbox_settings.update(
            agent_paths={"reader": "unused.md", "other": str(self.root / "custom/other.md")},
            path="shared/default.md",
            open_in_vscode=True,
        )
        recipients = (("reader", "box/reader"), ("other", "custom/other"), ("third", "shared/default"))
        with (
            mock.patch("adapters.file_inbox.command_exists", return_value="/usr/bin/code"),
            mock.patch("adapters.file_inbox.subprocess.Popen") as launch,
        ):
            for number, (agent, prefix) in enumerate(recipients):
                result = self.adapter.deliver(review_request(number, agent))
                self.assertTrue(result.ok, result.error)
                path = self.root / f"{prefix}.{result.run_id}.md"
                self.assertEqual(result.payload_path, str(path))
                self.assertIn(str(path), result.notes)
                self.assertIn(f"# Wake-up for {agent}\n", path.read_text(encoding="utf-8"))
                self.assertEqual(result.command, ["code", "-r", str(path)])
                self.assertEqual(launch.call_args.args[0], result.command)
                self.assertEqual(launch.call_args.kwargs["cwd"], str(self.root))
            self.assertEqual(launch.call_count, 3)
        self.assertEqual(legacy.read_text(encoding="utf-8"), "pre-existing")
        self.assertEqual(len(list(self.root.rglob("*.md"))), 4)

    def test_default_path_and_candidate_from_task_snapshot(self) -> None:
        request = review_request(1, "New Reader")
        request.metadata = {"task": {"candidate_generation": "saved-gen", "candidate_sha": "a" * 40}}
        request.message = "  indented\n\n" + "正文" * 8192 + "  \n"
        result = self.adapter.deliver(request)
        path = self.root / ".llm-inbox" / f"new_reader.{result.run_id}.md"
        self.assertEqual(result.payload_path, str(path))
        body = path.read_text(encoding="utf-8")
        self.assertIn(request.message, body)
        self.assertIn("saved-gen", body)
        self.assertIn("a" * 40, body)

    def test_dispatch_identity_takes_precedence_over_task_snapshot(self) -> None:
        request = review_request(2)
        request.metadata.update(
            dispatch_candidate_sha="b" * 40,
            task={"candidate_generation": "older-generation", "candidate_sha": "a" * 40},
        )
        result = self.adapter.deliver(request)
        self.assert_receipt(result, 2)
        body = Path(result.payload_path).read_text(encoding="utf-8")
        self.assertIn("b" * 40, body)
        self.assertNotIn("a" * 40, body)
        self.assertNotIn("older-generation", body)

    def test_partial_write_is_never_published_or_opened(self) -> None:
        self.inbox_settings["open_in_vscode"] = True
        write_text = Path.write_text

        def fail_after_prefix(path: Path, text: str, **kwargs) -> None:
            write_text(path, text[:20], **kwargs)
            self.assertEqual(list(self.root.rglob("*.md")), [])
            raise OSError("simulated full disk")

        with (
            mock.patch.object(Path, "write_text", fail_after_prefix),
            mock.patch("adapters.file_inbox.command_exists", return_value="/usr/bin/code"),
            mock.patch("adapters.file_inbox.subprocess.Popen") as launch,
        ):
            failed = self.adapter.deliver(review_request(1))
        self.assertFalse(failed.ok)
        self.assertIn("simulated full disk", failed.error)
        self.assertIsNone(failed.run_id)
        self.assertIsNone(failed.payload_path)
        self.assertFalse(failed.manual_confirmation_required)
        launch.assert_not_called()
        self.assertEqual(list((self.root / "box").iterdir()), [])
        self.inbox_settings["open_in_vscode"] = False
        self.assert_receipt(self.adapter.deliver(review_request(1)), 1)

    def test_duplicate_run_id_cannot_replace_a_published_body(self) -> None:
        first = self.adapter.deliver(review_request(1))
        self.assertTrue(first.ok, first.error)
        with mock.patch("adapters.file_inbox.new_runtime_id", return_value=first.run_id):
            failed = self.adapter.deliver(review_request(2))
        self.assertFalse(failed.ok)
        self.assertIsNone(failed.run_id)
        self.assertIsNone(failed.payload_path)
        self.assert_receipt(first, 1)
        self.assertEqual(list((self.root / "box").iterdir()), [Path(first.payload_path)])


if __name__ == "__main__":
    unittest.main()
