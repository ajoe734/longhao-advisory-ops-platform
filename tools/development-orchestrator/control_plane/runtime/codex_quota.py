"""Read the worker CLI's live limits off the supervisor's heartbeat path."""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import select
import subprocess
import tempfile
import time

from common import command_exists, config_path
from control_plane.domain.lane_health import quota_pool_key
from provider_permissions import _codex_home, _codex_identity


def worker_model(worker: dict) -> str | None:
    """Use the dispatched model, including any per-request override."""
    command = worker.get("command")
    if worker.get("mode") != "codex" or not isinstance(command, list):
        return None
    # CodexAdapter appends the prompt last. Never interpret it as an option
    # or a model, or fill in missing evidence from potentially newer settings.
    args = command[:-1]
    try:
        model = args[args.index("--model") + 1]
    except (ValueError, IndexError):
        return None
    return model if isinstance(model, str) and model.strip() else None


def has_headroom(result: dict, now: float) -> bool:
    """Unknown, stale, ambiguous or exhausted windows are not proof."""
    if result.get("ordinaryUsageAllowed") is False:
        return False
    primary = result.get("rateLimits")
    groups = result.get("rateLimitsByLimitId") or {}
    if not isinstance(primary, dict) or not isinstance(groups, dict):
        return False
    for group in (primary, *groups.values()):
        if not isinstance(group, dict) or (
            group.get("rateLimitReachedType") or group.get("spendControlReached")
            or group.get("individualLimit") is not None or group.get("primary") is None
        ):
            return False
        for window in (group["primary"], group.get("secondary")):
            if window is None:
                continue
            if not isinstance(window, dict):
                return False
            used, reset = window.get("usedPercent"), window.get("resetsAt")
            if not (type(used) in (int, float) and 0 <= used < 100
                    and type(reset) in (int, float) and math.isfinite(reset) and reset > now):
                return False
    return True


def _read_limits(process, model: str) -> bool:
    """Use the CLI's framed stdio API. Do not retain account or error data."""
    deadline = time.monotonic() + 15
    pending = bytearray()

    def request(seq, method, params=None):
        message = {"method": method, "params": params}
        if seq is not None:
            message["id"] = seq
        process.stdin.write((json.dumps(message) + "\n").encode())
        process.stdin.flush()
        if seq is None:
            return
        while (left := deadline - time.monotonic()) > 0:
            if b"\n" not in pending:
                if not select.select([process.stdout], [], [], left)[0]:
                    break
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk or len(pending) > 4 * 1024 * 1024:
                    break
                pending.extend(chunk)
                continue
            line, _, rest = pending.partition(b"\n")
            pending[:] = rest
            message = json.loads(line)
            if message.get("id") == seq and "method" not in message:
                if "error" in message or not isinstance(message.get("result"), dict):
                    raise ValueError(method)
                return message["result"]
        raise TimeoutError(method)

    request(1, "initialize", {"clientInfo": {"name": "supervisor_quota", "version": "1.0"}})
    request(None, "initialized")
    account = request(2, "account/read", {"refreshToken": False}).get("account")
    if not account or account.get("type") != "chatgpt":
        return False
    limits = request(3, "account/rateLimits/read")
    models = request(4, "model/list", {"limit": 100}).get("data") or ()
    return has_headroom(limits, time.time()) and any(
        (item.get("model") or item.get("id")) == model for item in models
    )


@dataclass(frozen=True)
class Probe:
    binary: str
    home: str
    model: str
    fingerprint: str
    lane: str
    paused_at: str

    def run(self) -> bool:
        runtime = {"config_home": self.home, "model": self.model}

        def same_profile():
            return _codex_identity(runtime).get("fingerprint") == self.fingerprint

        if not same_profile():
            return False
        with tempfile.TemporaryDirectory() as cwd, subprocess.Popen(
            [self.binary, "app-server", "--listen", "stdio://"],
            env=dict(os.environ, CODEX_HOME=self.home), cwd=cwd,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ) as child:
            try:
                return _read_limits(child, self.model) and same_profile()
            finally:
                child.stdin.close()
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    child.kill()


# One request per pool, even across a rescan or a failed retry. Only the
# supervisor thread reads this cache or mutates the pause registry.
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="quota")
_checks: dict[str, tuple[Probe, float, Future]] = {}


def _inferred_pool_pause(pause: dict) -> bool:
    return (pause.get("kind") == "quota" and pause.get("scope") == "quota_pool"
            and pause.get("resume_at_source") == "reason_hint" and bool(pause.get("paused_at")))


def held_for_other_model(pause: dict, info: dict) -> bool:
    """Switching models can leave a pool unused until the lane switches back."""
    ident = info.get("identity")
    deadline = pause.get("resume_at")
    return (_inferred_pool_pause(pause)
            and isinstance(deadline, (int, float)) and time.time() < deadline < math.inf
            and info.get("delivery_mode") == "codex" and bool(info.get("selected_model"))
            and info["selected_model"] != pause.get("model")
            and isinstance(ident, dict) and ident.get("provider_family") == "codex"
            and bool(ident.get("fingerprint")) and ident["fingerprint"] == pause.get("identity_fingerprint"))


def recovered(config: dict, pause: dict, info: dict) -> bool:
    """Only a fresh probe for this exact inferred pause can retire it."""
    if (not _inferred_pool_pause(pause)
            or info.get("delivery_mode") != "codex" or info.get("verified") != "verified"
            or info.get("auth_ready") is not True or info.get("installed") is not True):
        return False
    lane = pause.get("lane_id")
    agent = config.get("agents", {}).get(lane, {})
    provider = config.get("providers", {}).get(agent.get("provider"), {})
    settings = provider.get("codex") or {}
    model = settings.get("model")
    quota_scope = settings.get("quota_scope")
    ident = info.get("identity") or {}
    fingerprint = ident.get("fingerprint")
    pool = pause.get("quota_pool")
    if (not fingerprint or not model or ident.get("state") != "auth_ready"
            or ident.get("provider_family") != "codex" or info.get("selected_model") != model
            or fingerprint != pause.get("identity_fingerprint") or ident.get("quota_pool") != pool
            or pool != quota_pool_key("codex", fingerprint, quota_scope or model)):
        return False
    # Only legacy per-model pools can rely on the pool key alone. A fixed
    # scope can even have the same name as the currently selected model.
    if ("model" in pause or quota_scope) and pause.get("model") != model:
        return False
    try:
        interval = float(config.get("supervisor", {}).get("provider_capabilities_refresh_interval_seconds", 900))
        if not math.isfinite(interval) or interval <= 0:
            return False
        root = config_path(config, "status_file").parent
        binary = command_exists(settings.get("cli") or "codex", search_roots=[root])
        home = str(_codex_home(settings))
        paths = info.get("paths") or {}
        if (not binary or binary != paths.get("binary") or home != paths.get("resolved_codex_home")
                or not Path(home).is_absolute()):
            return False
        probe = Probe(binary, home, model, fingerprint, lane, pause["paused_at"])
        now = time.monotonic()
        if pool in _checks:
            previous, started, future = _checks[pool]
            if not future.done():
                return False
            if now - started < interval:
                # A second pass of the same watch tick reloads disk state.
                # Match its generation, never a later failure in the pool.
                return (previous == probe and now - started <= 90
                        and not future.cancelled() and future.exception() is None
                        and future.result() is True)
        _checks[pool] = (probe, now, _executor.submit(probe.run))
    except (KeyError, OSError, RuntimeError, TypeError, ValueError):
        return False
    return False
