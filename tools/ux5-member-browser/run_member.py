"""Capture a synthetic assembled member journey on an ephemeral hosted runner."""
import hashlib
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
from threading import Thread

import uvicorn


STATES = ("S09.1", "S09.2", "S10.1", "S10.2", "denied", "recovered")


def verify(folder, binding):
    receipt = json.loads((folder / "receipt.json").read_text())
    assert receipt["binding"] == binding
    assert receipt["writes"] == ["POST"]
    assert set(receipt["images"]) == set(STATES)
    for name in STATES:
        data = (folder / f"{name}.png").read_bytes()
        assert data.startswith(b"\x89PNG\r\n\x1a\n")
        assert struct.unpack(">II", data[16:24]) == (1440, 900)
        assert hashlib.sha256(data).hexdigest() == receipt["images"][name]


def capture(app, binding):
    assert os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    folder = Path(os.environ["RUNNER_TEMP"]) / "member-journey"
    folder.mkdir()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, lifespan="off"))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            subprocess.run(["node", Path(__file__).with_name("member.mjs"),
                            f"http://127.0.0.1:{sock.getsockname()[1]}", folder],
                           input=json.dumps(binding), text=True, check=True, timeout=180)
        finally:
            server.should_exit = True
            thread.join(10)
            assert not thread.is_alive()
    verify(folder, binding)
