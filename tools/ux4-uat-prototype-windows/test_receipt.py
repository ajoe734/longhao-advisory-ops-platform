"""Offline negative and mock-CDP behavioral tests for tools/ux4-uat-prototype-windows."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_prototype as rp  # noqa: E402

RUNNER_SHA = "b" * 40
RUN_ID = "00000000-0000-4000-8000-000000000123"
PROTO_VERSION = "2026-12-11-v1"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _png_for(tag: str) -> bytes:
    payload = tag.encode("utf-8").ljust(96, b"\x43")[:96]
    return b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0\x05\xa0\0\0\x03\x84" + payload + b"\0\0\0\0IEND\xaeB\x60\x82"


def _graph_frames(item_id: str) -> tuple[str, str, str]:
    meta = rp.PROTOTYPE_ENTRIES[item_id]
    uc = str(meta["uc"])
    nav = str(meta["nav_key"])
    uc_num = int(uc[3:])
    next_uc = f"UC-{uc_num + 1:02}" if uc_num < 21 else "UC-01"
    mapping = {
        "index": ("00 索引", f"{uc} 入口", f"100:{uc_num * 20}"),
        "01": (f"{uc} 入口", f"{uc} 正常", f"100:{uc_num * 20 + 1}"),
        "02": (f"{uc} 入口", f"{uc} 例外", f"100:{uc_num * 20 + 2}"),
        "03": (f"{uc} 例外", f"{uc} 退回", f"100:{uc_num * 20 + 3}"),
        "04": (f"{uc} 退回", f"{uc} 恢復", f"100:{uc_num * 20 + 4}"),
        "05": (f"{uc} 正常", f"{uc} 入口", f"100:{uc_num * 20 + 5}"),
        "06": (f"{uc} 正常", f"{next_uc} 入口" if uc_num < 21 else "00 索引", f"100:{uc_num * 20 + 6}"),
        "07": (f"{uc} 恢復", f"{uc} 入口", f"100:{uc_num * 20 + 7}"),
        "08": (f"{uc} 恢復", f"{next_uc} 入口" if uc_num < 21 else "00 索引", f"100:{uc_num * 20 + 8}"),
        "09": (f"{uc} 正常", f"{uc} 例外", f"100:{uc_num * 20 + 9}"),
        "10": (f"{uc} 例外", f"{uc} 入口", f"100:{uc_num * 20 + 10}"),
    }
    return mapping[nav]


def _make_item(item_id: str, images: dict[str, str], folder: Path | None, *, status: str = "not_run") -> dict[str, object]:
    meta = rp.PROTOTYPE_ENTRIES[item_id]
    item: dict[str, object] = {
        "id": item_id,
        "uc": meta["uc"],
        "action": meta["action"],
        "status": status,
        "ui_interactions": [],
        "assertions": [],
        "operator_session": None,
        "prototype_version": None,
        "node_id": None,
        "observed_source_frame": None,
        "observed_source_node_id": None,
        "observed_destination_frame": None,
        "observed_destination_node_id": None,
        "screenshots": {"before": None, "after": None, "failure": None, "extra": []},
        "not_run_reason": None,
        "missing_prerequisites": [],
        "first_failure_assertion": None,
        "defect_classification": None,
    }
    if status == "not_run":
        item["not_run_reason"] = "no authorized Figma session"
        item["missing_prerequisites"] = ["existing authorized Edge CDP session"]
    elif status == "passed":
        src, dst, node_id = _graph_frames(item_id)
        src_node_id = f"200:{node_id.split(':')[1]}"
        dst_node_id = f"300:{node_id.split(':')[1]}"
        figma_url = f"https://www.figma.com/design/{rp.EXPECTED_PROTOTYPE_FILE_KEY}?node-id={dst_node_id}"
        b_name, a_name = f"{item_id}-b.png", f"{item_id}-a.png"
        b_png, a_png = _png_for(item_id + "B"), _png_for(item_id + "A")
        images[b_name], images[a_name] = _sha(b_png), _sha(a_png)
        if folder is not None:
            (folder / b_name).write_bytes(b_png)
            (folder / a_name).write_bytes(a_png)
        exp_src_role, exp_dst_role = rp.expected_roles_for_nav(str(meta["uc"]), str(meta["nav_key"]))
        assertions = [
            {"check": "file_key_matches", "kind": "dom", "passed": True, "expected": rp.EXPECTED_PROTOTYPE_FILE_KEY, "actual": figma_url},
            {"check": "prototype_version_matches", "kind": "dom", "passed": True, "expected": PROTO_VERSION, "actual": PROTO_VERSION},
            {"check": "no_midrun_security_gate", "kind": "dom", "passed": True, "expected": "none", "actual": "none"},
            {"check": "source_frame_matches_graph", "kind": "dom", "passed": True, "expected": exp_src_role, "actual": src},
            {"check": "destination_frame_matches_graph", "kind": "dom", "passed": True, "expected": exp_dst_role, "actual": dst},
            {
                "check": "frame_transition_occurred",
                "kind": "dom",
                "passed": True,
                "expected": "destination frame and node_id must differ from source",
                "actual": f"{src} ({src_node_id}) -> {dst} ({dst_node_id})",
            },
        ]
        if meta["nav_key"] in ("09", "10"):
            assertions.append({
                "check": "independent_transition_distinct",
                "kind": "dom",
                "passed": True,
                "expected": "distinct from nav-index..08 and sibling 09/10",
                "actual": f"{node_id}|{src}|{dst}",
            })
        item.update(
            ui_interactions=[{"type": "click", "target": f"hotspot-{item_id}"}],
            assertions=assertions,
            operator_session="cdp-target:mock-tab-1",
            prototype_version=PROTO_VERSION,
            node_id=node_id,
            observed_source_frame=src,
            observed_source_node_id=src_node_id,
            observed_destination_frame=dst,
            observed_destination_node_id=dst_node_id,
            screenshots={
                "before": {"file": b_name, "sha256": images[b_name]},
                "after": {"file": a_name, "sha256": images[a_name]},
                "failure": None,
                "extra": [],
            },
        )
    elif status == "failed":
        f_name = f"{item_id}-f.png"
        f_png = _png_for(item_id + "F")
        images[f_name] = _sha(f_png)
        if folder is not None:
            (folder / f_name).write_bytes(f_png)
        item.update(
            first_failure_assertion="broken nav link",
            defect_classification="product",
            screenshots={"before": None, "after": None, "failure": {"file": f_name, "sha256": images[f_name]}, "extra": []},
        )
    return item


def _build_bundle(
    folder: Path,
    *,
    scope: str = "uc01-nav",
    session_mode: str = "unauthenticated_probe",
    status: str = "not_run",
    runner_sha: str = RUNNER_SHA,
    mutator=None,
) -> tuple[dict[str, object], dict[str, object], str]:
    images: dict[str, str] = {}
    ids = rp.SCOPES[scope]
    items = [_make_item(i, images, folder, status=status) for i in ids]
    proto: dict[str, object] = {
        "schema": rp.SCHEMA,
        "run_id": RUN_ID,
        "product_sha": rp.EXPECTED_PRODUCT_SHA,
        "target": rp.EXPECTED_PRODUCT_SHA,
        "tool_sha": rp.EXPECTED_TOOL_SHA,
        "runner_sha": runner_sha,
        "uat_pr": rp.EXPECTED_UAT_PR,
        "scope": scope,
        "prototype_file_key": rp.EXPECTED_PROTOTYPE_FILE_KEY,
        "prototype_version": PROTO_VERSION if status == "passed" else None,
        "operator_session": "cdp-target:mock-tab-1" if session_mode == "existing_authorized_cdp" and status == "passed" else None,
        "session_mode": session_mode,
        "credentials_read": False,
        "paid_action_attempted": False,
        "platform": "win32",
        "channel": "msedge",
        "edge": "159.0.4402.55",
        "viewport": [1440, 900],
        "outcome": "finished",
        "images": images,
        "items": items,
    }
    counts = {
        "total": len(ids),
        "passed": sum(1 for x in items if x["status"] == "passed"),
        "failed": sum(1 for x in items if x["status"] == "failed"),
        "not_run": sum(1 for x in items if x["status"] == "not_run"),
        "remaining_prototype_nav_not_run": 231 - len(ids),
    }
    receipt: dict[str, object] = {
        "schema": rp.SCHEMA,
        "run_id": RUN_ID,
        "uat_pr": rp.EXPECTED_UAT_PR,
        "product_sha": rp.EXPECTED_PRODUCT_SHA,
        "target": rp.EXPECTED_PRODUCT_SHA,
        "tool_sha": rp.EXPECTED_TOOL_SHA,
        "runner_sha": runner_sha,
        "scope": scope,
        "expected_ids": list(ids),
        "coverage_sha256": rp.COVERAGE_SHA256,
        "prototype_file_key": rp.EXPECTED_PROTOTYPE_FILE_KEY,
        "prototype_doc_ref": rp.EXPECTED_PROTOTYPE_DOC_REF,
        "session_mode": session_mode,
        "credentials_read": False,
        "paid_action_attempted": False,
        "prototype_sha256": "",
        "system": "Windows",
        "windows": "10.0.26100",
        "python": "3.12.10",
        "node": "v24.24.0",
        "edge": "159.0.4402.55",
        "started_utc": "2026-12-27T01:00:00+00:00",
        "ended_utc": "2026-12-27T01:02:00+00:00",
        "stage": "closed",
        "commands": {"node": 0, "browser": 1 if counts["failed"] > 0 else 0},
        "summary": counts,
        "item_statuses": {x["id"]: x["status"] for x in items},
        "visual_review_required": True,
        "acceptance": "pending",
    }
    if mutator is not None:
        mutator(proto, receipt, folder)
    proto_raw = json.dumps(proto, ensure_ascii=False, indent=2).encode("utf-8")
    (folder / "prototype.json").write_bytes(proto_raw)
    if not receipt["prototype_sha256"]:
        receipt["prototype_sha256"] = _sha(proto_raw)
    receipt_raw = json.dumps(receipt, ensure_ascii=False, indent=2).encode("utf-8")
    (folder / "prototype-receipt.json").write_bytes(receipt_raw)
    return proto, receipt, _sha(receipt_raw)


def _ws_send_text(conn: socket.socket, text: str) -> None:
    payload = text.encode("utf-8")
    length = len(payload)
    if length < 126:
        header = bytes([0x81, length])
    elif length < 65536:
        header = struct.pack("!BBH", 0x81, 126, length)
    else:
        header = struct.pack("!BBQ", 0x81, 127, length)
    conn.sendall(header + payload)


def _ws_recv_text(conn: socket.socket) -> str | None:
    def read_exact(n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                return b""
            buf += chunk
        return buf

    first = read_exact(2)
    if len(first) < 2:
        return None
    opcode = first[0] & 0x0F
    if opcode == 8:
        return None
    masked = bool(first[1] & 0x80)
    length = first[1] & 0x7F
    if length == 126:
        ext = read_exact(2)
        if len(ext) < 2:
            return None
        length = struct.unpack("!H", ext)[0]
    elif length == 127:
        ext = read_exact(8)
        if len(ext) < 8:
            return None
        length = struct.unpack("!Q", ext)[0]
    mask = read_exact(4) if masked else b""
    data = read_exact(length)
    if len(data) < length:
        return None
    if masked:
        data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    if opcode == 1:
        return data.decode("utf-8")
    return ""


class MockCdpServer:
    """Minimal loopback HTTP + RFC6455 WebSocket mock CDP server for offline tests."""

    def __init__(
        self,
        *,
        tab_url: str,
        version: str = PROTO_VERSION,
        auth_gate: bool = False,
        captcha_gate: bool = False,
        wrong_dest_for: dict[str, str] | None = None,
        source_frame_mismatch_for: dict[str, str] | None = None,
        no_transition_for: set[str] | None = None,
        post_click_gate_for: dict[str, str] | None = None,
    ) -> None:
        self.tab_url = tab_url
        self.version = version
        self.auth_gate = auth_gate
        self.captcha_gate = captcha_gate
        self.wrong_dest_for = wrong_dest_for or {}
        self.source_frame_mismatch_for = source_frame_mismatch_for or {}
        self.no_transition_for = no_transition_for or set()
        self.post_click_gate_for = post_click_gate_for or {}
        self.current_frame = "00 索引"
        self.current_node_id = "200:0"
        self.current_url = tab_url
        self.active_post_gate: str | None = None
        self.clicks: list[tuple[int, int]] = []
        self.shot_counter = 0
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.stop_event = threading.Event()
        self.node_transitions: dict[tuple[int, int], tuple[str, str, str]] = {}
        self.src_node_frames: dict[str, str] = {}
        self.node_map: dict[str, dict[str, object]] = {}
        for idx, item_id in enumerate(rp.SCOPES["uc01-nav"]):
            src, dst, node_id = _graph_frames(item_id)
            src_node_id = f"200:{idx}"
            dst_node_id = f"300:{idx}"
            x, y = 100 + idx * 10, 200 + idx * 10
            self.node_map[item_id] = {
                "label": f"hotspot-{item_id}",
                "node_id": node_id,
                "source_frame": src,
                "source_node_id": src_node_id,
                "x": x,
                "y": y,
                "width": 40,
                "height": 20,
            }
            self.src_node_frames[src_node_id] = self.source_frame_mismatch_for.get(item_id, src)
            self.node_transitions[(x, y)] = (item_id, self.wrong_dest_for.get(item_id, dst), dst_node_id)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self.stop_event.set()
        try:
            self.sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2)

    def _serve(self) -> None:
        self.sock.settimeout(0.2)
        while not self.stop_event.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        try:
            raw = b""
            while b"\r\n\r\n" not in raw:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                raw += chunk
            head = raw.decode("utf-8", "replace").split("\r\n\r\n", 1)[0]
            lines = head.split("\r\n")
            path = lines[0].split(" ")[1]
            headers = {k.lower(): v.strip() for line in lines[1:] if ":" in line for k, v in [line.split(":", 1)]}
            if path == "/json/version":
                body = json.dumps({"Browser": "Edg/159.0.4402.55"}).encode("utf-8")
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
                return
            if path == "/json/list":
                tabs = [{
                    "id": "mock-tab-1",
                    "type": "page",
                    "url": self.tab_url,
                    "webSocketDebuggerUrl": f"ws://127.0.0.1:{self.port}/devtools/page/mock-tab-1",
                }]
                body = json.dumps(tabs).encode("utf-8")
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
                return
            if path.startswith("/devtools/page/") and headers.get("upgrade", "").lower() == "websocket":
                key = headers["sec-websocket-key"]
                accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
                conn.sendall(
                    (
                        "HTTP/1.1 101 Switching Protocols\r\n"
                        "Upgrade: websocket\r\n"
                        "Connection: Upgrade\r\n"
                        f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                    ).encode()
                )
                while not self.stop_event.is_set():
                    msg_text = _ws_recv_text(conn)
                    if msg_text is None:
                        break
                    if not msg_text:
                        continue
                    req = json.loads(msg_text)
                    method = req.get("method")
                    params = req.get("params") or {}
                    result: dict[str, object] = {}
                    if method == "Page.navigate":
                        nav_url = str(params.get("url") or self.tab_url)
                        self.current_url = nav_url
                        if "node-id=" in nav_url:
                            raw_nid = nav_url.split("node-id=", 1)[1].split("&", 1)[0].replace("%3A", ":").replace("%3a", ":")
                            self.current_node_id = raw_nid
                            if raw_nid in self.src_node_frames:
                                self.current_frame = self.src_node_frames[raw_nid]
                    elif method == "Runtime.evaluate":
                        result = {
                            "result": {
                                "type": "object",
                                "value": {
                                    "href": self.current_url,
                                    "title": "UX4 Prototype",
                                    "authGate": self.auth_gate or self.active_post_gate == "auth",
                                    "captchaGate": self.captcha_gate or self.active_post_gate == "captcha",
                                    "paywallGate": self.active_post_gate == "paywall",
                                    "version": self.version,
                                    "currentFrame": self.current_frame,
                                    "currentNodeId": self.current_node_id,
                                },
                            }
                        }
                    elif method == "Input.dispatchMouseEvent":
                        if params.get("type") == "mousePressed":
                            pos = (int(params["x"]), int(params["y"]))
                            self.clicks.append(pos)
                            if pos in self.node_transitions:
                                iid, dst, dst_nid = self.node_transitions[pos]
                                if iid in self.post_click_gate_for:
                                    self.active_post_gate = self.post_click_gate_for[iid]
                                if iid not in self.no_transition_for:
                                    self.current_frame = dst
                                    self.current_node_id = dst_nid
                                    self.current_url = f"{self.tab_url}?node-id={dst_nid}"
                    elif method == "Page.captureScreenshot":
                        self.shot_counter += 1
                        png = _png_for(f"shot-{self.shot_counter}")
                        result = {"data": base64.b64encode(png).decode("ascii")}
                    _ws_send_text(conn, json.dumps({"id": req["id"], "result": result}))
                return
            conn.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass


def _run_prototype_mjs(out_dir: Path, cdp_url: str, node_map_path: Path | None = None, scope: str = "uc01-nav") -> subprocess.CompletedProcess[bytes]:
    args: dict[str, object] = {
        "output": str(out_dir),
        "scope": scope,
        "candidate-sha": rp.EXPECTED_TOOL_SHA,
        "product-sha": rp.EXPECTED_PRODUCT_SHA,
        "runner-sha": RUNNER_SHA,
        "run-id": RUN_ID,
        "uat-pr": str(rp.EXPECTED_UAT_PR),
        "session-mode": "existing_authorized_cdp",
        "cdp-url": cdp_url,
    }
    if node_map_path is not None:
        args["node-map"] = str(node_map_path)
    script = (
        f"import {{ runPrototypeSession }} from {json.dumps((HERE / 'prototype.mjs').as_uri())};"
        f"await runPrototypeSession({json.dumps(args)}, {{ platform: 'win32', detectEdgeVersion: () => '159.0.4402.55' }});"
    )
    return subprocess.run(
        ["node", "--input-type=module", "-e", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
    )


def _wrap_receipt(folder: Path, scope: str, browser_exit: int) -> str:
    proto_raw = (folder / "prototype.json").read_bytes()
    proto = json.loads(proto_raw.decode("utf-8"))
    items = proto["items"]
    counts = {
        "total": len(items),
        "passed": sum(1 for x in items if x["status"] == "passed"),
        "failed": sum(1 for x in items if x["status"] == "failed"),
        "not_run": sum(1 for x in items if x["status"] == "not_run"),
        "remaining_prototype_nav_not_run": 231 - len(items),
    }
    receipt = {
        "schema": rp.SCHEMA,
        "run_id": RUN_ID,
        "uat_pr": rp.EXPECTED_UAT_PR,
        "product_sha": rp.EXPECTED_PRODUCT_SHA,
        "target": rp.EXPECTED_PRODUCT_SHA,
        "tool_sha": rp.EXPECTED_TOOL_SHA,
        "runner_sha": RUNNER_SHA,
        "scope": scope,
        "expected_ids": list(rp.SCOPES[scope]),
        "coverage_sha256": rp.COVERAGE_SHA256,
        "prototype_file_key": rp.EXPECTED_PROTOTYPE_FILE_KEY,
        "prototype_doc_ref": rp.EXPECTED_PROTOTYPE_DOC_REF,
        "session_mode": proto["session_mode"],
        "credentials_read": proto["credentials_read"],
        "paid_action_attempted": proto["paid_action_attempted"],
        "prototype_sha256": _sha(proto_raw),
        "system": "Windows",
        "windows": "10.0.26100",
        "python": "3.12.10",
        "node": "v24.24.0",
        "edge": "159.0.4402.55",
        "started_utc": "2026-12-27T01:00:00+00:00",
        "ended_utc": "2026-12-27T01:02:00+00:00",
        "stage": "closed",
        "commands": {"node": 0, "browser": browser_exit},
        "summary": counts,
        "item_statuses": {x["id"]: x["status"] for x in items},
        "visual_review_required": True,
        "acceptance": "pending",
    }
    raw = json.dumps(receipt, ensure_ascii=False, indent=2).encode("utf-8")
    (folder / "prototype-receipt.json").write_bytes(raw)
    return _sha(raw)


class PrototypeReceiptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ux4-proto-test-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_loads_exact_231_authoritative_ids(self) -> None:
        self.assertEqual(len(rp.SCOPES["prototype-all"]), 231)
        self.assertEqual(len(rp.SCOPES["uc01-nav"]), 11)
        self.assertEqual(rp.SCOPES["prototype-all"][0], "UC-01.nav-index")
        self.assertEqual(rp.SCOPES["prototype-all"][-1], "UC-21.nav-10")

    def test_valid_231_unauthenticated_probe_and_reject_not_run(self) -> None:
        folder = self.tmp / "all231"
        folder.mkdir()
        _, _, digest = _build_bundle(folder, scope="prototype-all", session_mode="unauthenticated_probe", status="not_run")
        for runner in (None, "1" * 40, rp.EXPECTED_TOOL_SHA, rp.EXPECTED_PRODUCT_SHA):
            with self.subTest(runner=runner), self.assertRaisesRegex(ValueError, "runner_sha"):
                rp.verify_bundle(folder, digest, candidate_sha=rp.EXPECTED_TOOL_SHA,
                                 product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="prototype-all",
                                 runner_sha=runner)
        res = rp.verify_bundle(folder, digest, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="prototype-all")
        self.assertEqual(res["total"], 231)
        self.assertEqual(res["not_run"], 231)
        self.assertFalse(res["browser_pass"])
        self.assertEqual(res["acceptance"], "pending")

        with self.assertRaisesRegex(ValueError, "required items cannot be skipped"):
            rp.verify_bundle(folder, digest, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="prototype-all", reject_not_run=True)

    def test_valid_authorized_cdp_passed_bundle(self) -> None:
        folder = self.tmp / "cdp_pass"
        folder.mkdir()
        _, _, digest = _build_bundle(folder, scope="uc01-nav", session_mode="existing_authorized_cdp", status="passed")
        res = rp.verify_bundle(folder, digest, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="uc01-nav")
        self.assertEqual(res["passed"], 11)
        self.assertTrue(res["browser_pass"])

    def test_rejects_graph_action_node_version_and_dom_violations(self) -> None:
        cases = [
            ("wrong_action", lambda p, _r, _f: p["items"][0].__setitem__("action", "fake action"), "action mismatch"),
            ("wrong_uc", lambda p, _r, _f: p["items"][0].__setitem__("uc", "UC-02"), "uc mismatch"),
            ("bad_node_id", lambda p, _r, _f: p["items"][0].__setitem__("node_id", "bogus"), "invalid Figma node_id"),
            ("wrong_source_frame", lambda p, _r, _f: p["items"][0].__setitem__("observed_source_frame", "wrong"), "source frame must be"),
            ("wrong_dest_frame", lambda p, _r, _f: p["items"][1].__setitem__("observed_destination_frame", "UC-01 例外"), "destination frame must be UC-01 正常"),
            ("drift_version", lambda p, _r, _f: p["items"][0].__setitem__("prototype_version", "drift"), "prototype_version mismatch"),
            ("other_tab_session", lambda p, _r, _f: p["items"][-1].__setitem__("operator_session", "other-tab"), "operator_session"),
            ("junk_nav10_src", lambda p, _r, _f: p["items"][-1].__setitem__("observed_source_frame", "UC-01 junk"), "must be valid UC-01 state frame"),
            ("junk_nav10_dst", lambda p, _r, _f: p["items"][-1].__setitem__("observed_destination_frame", "UC-12 junk"), "must be valid prototype frame"),
            ("wrong_actual_assert", lambda p, _r, _f: p["items"][-1]["assertions"][0].__setitem__("actual", "WRONG"), "file_key_matches actual"),
            ("missing_kind", lambda p, _r, _f: p["items"][0]["assertions"][0].pop("kind"), "kind missing or invalid"),
            ("same_src_dst_node", lambda p, _r, _f: p["items"][0].__setitem__("observed_destination_node_id", p["items"][0]["observed_source_node_id"]), "observed_destination_node_id must differ"),
            ("dup_nav09_transition", lambda p, _r, _f: p["items"][9].update(
                node_id=p["items"][1]["node_id"],
                observed_source_frame=p["items"][1]["observed_source_frame"],
                observed_source_node_id=p["items"][1]["observed_source_node_id"],
                observed_destination_frame=p["items"][1]["observed_destination_frame"],
                observed_destination_node_id=p["items"][1]["observed_destination_node_id"],
                assertions=[
                    *(
                        {**a, "expected": "UC-01:ANY"} if a["check"] == "source_frame_matches_graph"
                        else ({**a, "expected": "VALID_FRAME_DIFFERENT_FROM_SOURCE"} if a["check"] == "destination_frame_matches_graph" else dict(a))
                        for a in p["items"][1]["assertions"]
                    ),
                    {
                        "check": "independent_transition_distinct",
                        "kind": "dom",
                        "passed": True,
                        "expected": "distinct from nav-index..08 and sibling 09/10",
                        "actual": f"{p['items'][1]['node_id']}|{p['items'][1]['observed_source_frame']}|{p['items'][1]['observed_destination_frame']}",
                    },
                ],
            ), "duplicates nav-index..08"),
            ("http_only_assertion", lambda p, _r, _f: p["items"][0].__setitem__("assertions", [{"check": "http_status", "kind": "http", "passed": True, "expected": 200, "actual": 200}]), "visible DOM assertion"),
            ("missing_graph_assertions", lambda p, _r, _f: p["items"][0].__setitem__("assertions", [{"check": "generic_dom", "kind": "dom", "passed": True, "expected": "ok", "actual": "ok"}]), "missing required passing DOM assertions"),
            ("dup_contradictory_before", lambda p, _r, _f: p["items"][0]["assertions"].insert(0, dict(p["items"][0]["assertions"][4], actual="WRONG")), "duplicate assertion check name"),
            ("dup_contradictory_after", lambda p, _r, _f: p["items"][0]["assertions"].append(dict(p["items"][0]["assertions"][4], actual="WRONG")), "duplicate assertion check name"),
            ("dup_identical_required", lambda p, _r, _f: p["items"][0]["assertions"].append(dict(p["items"][0]["assertions"][4])), "duplicate assertion check name"),
            ("null_custom_dom_assertion", lambda p, _r, _f: p["items"][0]["assertions"].append({"check": "custom_dom", "kind": "dom", "passed": True, "expected": None, "actual": None}), "must not be null"),
            ("whitespace_custom_dom_assertion", lambda p, _r, _f: p["items"][0]["assertions"].append({"check": "custom_dom", "kind": "dom", "passed": True, "expected": "  ", "actual": "  "}), "must not be empty/whitespace"),
            ("empty_list_custom_assertion", lambda p, _r, _f: p["items"][0]["assertions"].append({"check": "custom_dom", "kind": "dom", "passed": True, "expected": [], "actual": []}), "must not be empty"),
            ("bogus_expected_transition", lambda p, _r, _f: next(a for a in p["items"][0]["assertions"] if a["check"] == "frame_transition_occurred").__setitem__("expected", "0"), "frame_transition_occurred expected mismatch"),
            ("bogus_expected_independent", lambda p, _r, _f: next(a for a in p["items"][-1]["assertions"] if a["check"] == "independent_transition_distinct").__setitem__("expected", "0"), "independent_transition_distinct expected mismatch"),
            ("bogus_expected_node_id_valid", lambda p, _r, _f: p["items"][0]["assertions"].append({"check": "node_id_valid", "kind": "dom", "passed": True, "expected": "0", "actual": p["items"][0]["node_id"]}), "node_id_valid disagrees"),
            ("bogus_expected_src_frame_map", lambda p, _r, _f: p["items"][0]["assertions"].append({"check": "source_frame_matches_map", "kind": "dom", "passed": True, "expected": "0", "actual": p["items"][0]["observed_source_frame"]}), "source_frame_matches_map disagrees"),
            ("bogus_expected_src_node_map", lambda p, _r, _f: p["items"][0]["assertions"].append({"check": "source_node_matches_map", "kind": "dom", "passed": True, "expected": "0", "actual": p["items"][0]["observed_source_node_id"]}), "source_node_matches_map disagrees"),
            ("r5_uc01_nav01_bad_src_expected", lambda p, _r, _f: next(a for a in p["items"][1]["assertions"] if a["check"] == "source_frame_matches_graph").__setitem__("expected", "UC-21:恢復"), "source_frame_matches_graph expected"),
            ("r5_uc01_nav01_bad_dst_expected", lambda p, _r, _f: next(a for a in p["items"][1]["assertions"] if a["check"] == "destination_frame_matches_graph").__setitem__("expected", "UC-21:恢復"), "destination_frame_matches_graph expected"),
            ("r5_uc01_nav09_bad_src_expected", lambda p, _r, _f: next(a for a in p["items"][9]["assertions"] if a["check"] == "source_frame_matches_graph").__setitem__("expected", "UC-02:ANY"), "source_frame_matches_graph expected"),
            ("r5_uc01_nav09_bad_dst_expected", lambda p, _r, _f: next(a for a in p["items"][9]["assertions"] if a["check"] == "destination_frame_matches_graph").__setitem__("expected", "UC-21:恢復"), "destination_frame_matches_graph expected"),
        ]
        for name, mutate, pattern in cases:
            with self.subTest(name=name):
                folder = self.tmp / name
                folder.mkdir()
                _, _, digest = _build_bundle(folder, scope="uc01-nav", session_mode="existing_authorized_cdp", status="passed", mutator=mutate)
                with self.assertRaisesRegex(ValueError, pattern):
                    rp.verify_bundle(folder, digest, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="uc01-nav")

        # Codex2 R2 Finding 1 exact combined probe MUST be rejected
        fp = self.tmp / "f1_r2_probe"
        fp.mkdir()

        def mut_r2(p, _r, _f):
            last = p["items"][-1]
            last["operator_session"] = "other-tab"
            last["observed_source_frame"] = "UC-01 junk"
            last["observed_destination_frame"] = "UC-12 junk"
            for a in last["assertions"]:
                a["actual"] = "WRONG"

        _, _, dp = _build_bundle(fp, scope="uc01-nav", session_mode="existing_authorized_cdp", status="passed", mutator=mut_r2)
        with self.assertRaises(ValueError):
            rp.verify_bundle(fp, dp, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="uc01-nav")

        # R5 Finding 4 (R4-4): UC-21.nav-06 bad destination expected and positive exact-frame/role checks
        imgs21: dict[str, str] = {}
        it21 = _make_item("UC-21.nav-06", imgs21, None, status="passed")
        for a in it21["assertions"]:
            if a["check"] == "destination_frame_matches_graph":
                a["expected"] = "UC-21:正常"
        with self.assertRaisesRegex(ValueError, "destination_frame_matches_graph expected"):
            rp._validate_item(
                it21, {"UC-21.nav-06"}, imgs21, None, {}, "existing_authorized_cdp",
                run_prototype_version=PROTO_VERSION, run_operator_session="cdp-target:mock-tab-1",
            )
        # Positive: exact observed frame strings and role tokens (including UC-01:ANY / VALID_FRAME_DIFFERENT_FROM_SOURCE) both pass
        for item_id in ("UC-01.nav-01", "UC-01.nav-09", "UC-21.nav-06"):
            for use_exact_frame in (False, True):
                imgs_ok: dict[str, str] = {}
                it_ok = _make_item(item_id, imgs_ok, None, status="passed")
                if use_exact_frame:
                    for a in it_ok["assertions"]:
                        if a["check"] == "source_frame_matches_graph":
                            a["expected"] = it_ok["observed_source_frame"]
                        elif a["check"] == "destination_frame_matches_graph":
                            a["expected"] = it_ok["observed_destination_frame"]
                iid_ok, st_ok = rp._validate_item(
                    it_ok, {item_id}, imgs_ok, None, {}, "existing_authorized_cdp",
                    run_prototype_version=PROTO_VERSION, run_operator_session="cdp-target:mock-tab-1",
                )
                self.assertEqual((iid_ok, st_ok), (item_id, "passed"))

    def test_rejects_missing_dup_wrong_target_mixed_run_and_security_violations(self) -> None:
        wrong_sha = "0" * 40
        cases = [
            ("missing_id", "uc01-nav", "unauthenticated_probe", "not_run", lambda p, _r, _f: p["items"].pop(), "missing item ids"),
            ("dup_id", "uc01-nav", "unauthenticated_probe", "not_run", lambda p, _r, _f: p["items"].append(dict(p["items"][0])), "duplicate item id"),
            ("wrong_target", "uc01-nav", "unauthenticated_probe", "not_run", lambda p, r, _f: (p.__setitem__("target", wrong_sha), r.__setitem__("target", wrong_sha)), "target mismatch"),
            ("wrong_file_key", "uc01-nav", "unauthenticated_probe", "not_run", lambda p, r, _f: (p.__setitem__("prototype_file_key", "WRONGKEY"), r.__setitem__("prototype_file_key", "WRONGKEY")), "prototype_file_key mismatch"),
            ("mixed_run_id", "uc01-nav", "unauthenticated_probe", "not_run", lambda p, _r, _f: p["items"] and p.__setitem__("run_id", "00000000-0000-4000-8000-000000000999"), "run_id mismatch"),
            ("cred_read", "uc01-nav", "unauthenticated_probe", "not_run", lambda p, r, _f: (p.__setitem__("credentials_read", True), r.__setitem__("credentials_read", True)), "credentials_read must be false"),
            ("paid_action", "uc01-nav", "unauthenticated_probe", "not_run", lambda p, r, _f: (p.__setitem__("paid_action_attempted", True), r.__setitem__("paid_action_attempted", True)), "paid_action_attempted must be false"),
            ("pass_in_probe", "uc01-nav", "unauthenticated_probe", "passed", None, "forbidden under session_mode"),
            ("no_ui_in_cdp", "uc01-nav", "existing_authorized_cdp", "passed", lambda p, _r, _f: p["items"][0].__setitem__("ui_interactions", []), "real UI interaction"),
            ("reused_shot", "uc01-nav", "existing_authorized_cdp", "passed", lambda p, _r, _f: p["items"][1]["screenshots"].__setitem__("before", p["items"][0]["screenshots"]["before"]), "reused across items"),
            ("skipped_status", "uc01-nav", "unauthenticated_probe", "not_run", lambda p, r, _f: (p["items"][0].__setitem__("status", "skipped"), r["item_statuses"].__setitem__(p["items"][0]["id"], "skipped")), "invalid item status"),
        ]
        for name, scope, mode, status, mutate, pattern in cases:
            with self.subTest(name=name):
                folder = self.tmp / name
                folder.mkdir()
                _, _, digest = _build_bundle(folder, scope=scope, session_mode=mode, status=status, mutator=mutate)
                with self.assertRaisesRegex(ValueError, pattern):
                    rp.verify_bundle(folder, digest, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope=scope)

    def test_mock_cdp_authorized_wrong_dest_wrong_page_and_auth_gate(self) -> None:
        figma_url = f"https://www.figma.com/design/{rp.EXPECTED_PROTOTYPE_FILE_KEY}"

        # 1. Authorized CDP available: all 11 UC-01 nav items pass real clicks + screenshots + graph verification.
        srv_ok = MockCdpServer(tab_url=figma_url)
        try:
            node_map = self.tmp / "node-map.json"
            node_map.write_text(json.dumps(srv_ok.node_map), encoding="utf-8")
            out_ok = self.tmp / "cdp_ok"
            out_ok.mkdir()
            proc = _run_prototype_mjs(out_ok, srv_ok.base_url, node_map)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
            self.assertEqual(len(srv_ok.clicks), 11)
            digest = _wrap_receipt(out_ok, "uc01-nav", proc.returncode)
            res = rp.verify_bundle(
                out_ok, digest,
                candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA,
                uat_pr=120, runner_sha=RUNNER_SHA, scope="uc01-nav", reject_not_run=True,
            )
            self.assertEqual(res["passed"], 11)
            self.assertTrue(res["browser_pass"])
        finally:
            srv_ok.close()

        # 2. Wrong destination frame: fails product assertion, exits non-zero, preserves screenshot.
        srv_bad = MockCdpServer(tab_url=figma_url, wrong_dest_for={"UC-01.nav-02": "UC-01 正常"})
        try:
            node_map = self.tmp / "node-map-bad.json"
            node_map.write_text(json.dumps(srv_bad.node_map), encoding="utf-8")
            out_bad = self.tmp / "cdp_bad_dest"
            out_bad.mkdir()
            proc = _run_prototype_mjs(out_bad, srv_bad.base_url, node_map)
            self.assertEqual(proc.returncode, 1)
            digest = _wrap_receipt(out_bad, "uc01-nav", proc.returncode)
            with self.assertRaisesRegex(ValueError, "1 failed item"):
                rp.verify_bundle(out_bad, digest, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="uc01-nav")
            integ = rp.verify_bundle(out_bad, digest, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="uc01-nav", allow_item_failures=True)
            self.assertEqual(integ["failed"], 1)
            self.assertEqual(integ["passed"], 10)
            self.assertFalse(integ["browser_pass"])
        finally:
            srv_bad.close()

        # 3. Wrong page (different Figma file key): zero clicks, all not_run.
        srv_wrong = MockCdpServer(tab_url="https://www.figma.com/design/OTHERFILEKEY")
        try:
            out_wrong = self.tmp / "cdp_wrong_page"
            out_wrong.mkdir()
            proc = _run_prototype_mjs(out_wrong, srv_wrong.base_url)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
            self.assertEqual(len(srv_wrong.clicks), 0)
            digest = _wrap_receipt(out_wrong, "uc01-nav", proc.returncode)
            res = rp.verify_bundle(out_wrong, digest, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="uc01-nav")
            self.assertEqual(res["not_run"], 11)
            self.assertFalse(res["browser_pass"])
        finally:
            srv_wrong.close()

        # 4. Auth/login gate: zero clicks, all not_run.
        srv_auth = MockCdpServer(tab_url=figma_url, auth_gate=True)
        try:
            out_auth = self.tmp / "cdp_auth_gate"
            out_auth.mkdir()
            proc = _run_prototype_mjs(out_auth, srv_auth.base_url)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
            self.assertEqual(len(srv_auth.clicks), 0)
            digest = _wrap_receipt(out_auth, "uc01-nav", proc.returncode)
            res = rp.verify_bundle(out_auth, digest, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="uc01-nav")
            self.assertEqual(res["not_run"], 11)
            self.assertFalse(res["browser_pass"])
        finally:
            srv_auth.close()

        # 5. Map-vs-live source_frame mismatch: fails BEFORE clicking (zero clicks on mismatched item).
        srv_mm = MockCdpServer(tab_url=figma_url, source_frame_mismatch_for={"UC-01.nav-01": "UC-02 入口"})
        try:
            node_map = self.tmp / "node-map-mm.json"
            node_map.write_text(json.dumps(srv_mm.node_map), encoding="utf-8")
            out_mm = self.tmp / "cdp_src_mismatch"
            out_mm.mkdir()
            proc = _run_prototype_mjs(out_mm, srv_mm.base_url, node_map)
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(len(srv_mm.clicks), 10)  # nav-01 was NOT clicked
            proto_mm = json.loads((out_mm / "prototype.json").read_text(encoding="utf-8"))
            nav01 = next(x for x in proto_mm["items"] if x["id"] == "UC-01.nav-01")
            self.assertEqual(nav01["status"], "failed")
            self.assertEqual(nav01["ui_interactions"], [])
        finally:
            srv_mm.close()

        # 6. Click causes NO transition (same frame/node): fails product check.
        srv_nt = MockCdpServer(tab_url=figma_url, no_transition_for={"UC-01.nav-02"})
        try:
            node_map = self.tmp / "node-map-nt.json"
            node_map.write_text(json.dumps(srv_nt.node_map), encoding="utf-8")
            out_nt = self.tmp / "cdp_no_trans"
            out_nt.mkdir()
            proc = _run_prototype_mjs(out_nt, srv_nt.base_url, node_map)
            self.assertEqual(proc.returncode, 1)
            proto_nt = json.loads((out_nt / "prototype.json").read_text(encoding="utf-8"))
            nav02 = next(x for x in proto_nt["items"] if x["id"] == "UC-01.nav-02")
            self.assertEqual(nav02["status"], "failed")
            self.assertTrue(any(a["check"] == "frame_transition_occurred" and a["passed"] is False for a in nav02["assertions"]))
        finally:
            srv_nt.close()

        # 7. Mid-run post-click CAPTCHA/paywall/auth gate: fails that item and halts remaining clicks as not_run.
        srv_mg = MockCdpServer(tab_url=figma_url, post_click_gate_for={"UC-01.nav-01": "captcha"})
        try:
            node_map = self.tmp / "node-map-mg.json"
            node_map.write_text(json.dumps(srv_mg.node_map), encoding="utf-8")
            out_mg = self.tmp / "cdp_midrun_gate"
            out_mg.mkdir()
            proc = _run_prototype_mjs(out_mg, srv_mg.base_url, node_map)
            self.assertEqual(proc.returncode, 1)
            expected_clicks = list(rp.SCOPES["uc01-nav"]).index("UC-01.nav-01") + 1
            self.assertEqual(len(srv_mg.clicks), expected_clicks)
            proto_mg = json.loads((out_mg / "prototype.json").read_text(encoding="utf-8"))
            by_id = {x["id"]: x for x in proto_mg["items"]}
            self.assertEqual(by_id["UC-01.nav-01"]["status"], "failed")
            self.assertEqual(by_id["UC-01.nav-01"]["defect_classification"], "environment")
            self.assertEqual(by_id["UC-01.nav-02"]["status"], "not_run")
        finally:
            srv_mg.close()

    def test_refuses_forbidden_env_and_non_loopback_cdp(self) -> None:
        with self.assertRaisesRegex(ValueError, "forbidden credential"):
            rp.check_no_forbidden_env({"FIGMA_TOKEN": "nope"})
        with self.assertRaisesRegex(ValueError, "invalid loopback CDP"):
            rp.check_loopback_cdp("http://example.com:9222")

    def test_failed_bundle_and_interrupted_collect(self) -> None:
        f_fail = self.tmp / "fail_bundle"
        f_fail.mkdir()
        _, _, digest = _build_bundle(f_fail, scope="uc01-nav", session_mode="existing_authorized_cdp", status="failed")
        with self.assertRaisesRegex(ValueError, "failed item"):
            rp.verify_bundle(f_fail, digest, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="uc01-nav")
        integ = rp.verify_bundle(f_fail, digest, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="uc01-nav", allow_item_failures=True)
        self.assertTrue(integ["integrity_only"])
        self.assertFalse(integ["browser_pass"])

        # Simulate interrupted collect()
        out_dir = self.tmp / "interrupted"

        class FakeProc:
            pid = 42
            returncode = 130

            def communicate(self, timeout=None):
                (out_dir / "prototype.json").write_text(json.dumps({"edge": "159.0.4402.55", "outcome": "running"}), encoding="utf-8")
                raise KeyboardInterrupt("boom")

            def poll(self):
                return 130

            def wait(self, timeout=None):
                return 130

            def kill(self):
                pass

        with (
            patch.dict("os.environ", {}, clear=True),
            patch.object(rp, "subprocess", spec=subprocess) as commands,
        ):
            commands.run.return_value = subprocess.CompletedProcess(["node", "--version"], 0, b"v24.24.0\n", b"")
            commands.Popen.return_value = FakeProc()
            rc = rp.collect(out_dir, candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, scope="uc01-nav", runner_sha=RUNNER_SHA)
            self.assertEqual(commands.run.call_args.args[0], ["node", "--version"])
            commands.Popen.assert_called_once()
        self.assertEqual(rc, 1)
        self.assertTrue((out_dir / "prototype-receipt.json").is_file())
        self.assertTrue((out_dir / "prototype.json").is_file())
        rbytes = (out_dir / "prototype-receipt.json").read_bytes()
        with self.assertRaises(ValueError):
            rp.verify_bundle(out_dir, _sha(rbytes), candidate_sha=rp.EXPECTED_TOOL_SHA, product_sha=rp.EXPECTED_PRODUCT_SHA, uat_pr=120, runner_sha=RUNNER_SHA, scope="uc01-nav")


if __name__ == "__main__":
    unittest.main()
