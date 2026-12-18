from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from adapters.base import DeliveryRequest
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
        self.config = {
            "paths": {"status_file": str(self.root / "status.json")},
            "agents": {"reader": {"provider": "demo", "file_inbox_path": "box/reader.md"}},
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

        for number, result in enumerate((first, second), start=1):
            path = Path(result.payload_path)
            self.assertIn(result.run_id, path.name)
            self.assertEqual(path.parent, self.root / "box")
            body = path.read_text(encoding="utf-8")
            self.assertIn(f"SYN-{number}", body)
            self.assertIn(f"generation-{number}", body)
            self.assertIn(review_request(number).message, body)
            self.assertIn(f"- `context-{number}.md`", body)
        self.assertFalse((self.root / "box/reader.md").exists())
