"""Offline only. These records exercise the verifier, never the product."""
import ast
import contextlib
import copy
import functools
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import textwrap
import unittest
from collections import Counter
from unittest.mock import Mock, patch
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import run_delivery as d

GREEN = dict(setup="passed", call="passed", teardown="passed")
RED = dict(setup="passed", call="failed", teardown="passed")


PINNED = dict(d.FIXED)


@functools.cache
def pinned(name):
    """A file of the pinned product, from the git objects."""
    repo = d.HERE.parents[2] / "product"
    path = d.COPIED.get(name, d.M09 + "/ux5-delivery-subflow-behavior.md")
    source = subprocess.check_output(["git", "show", f"{d.PIN}:{path}"], cwd=repo if (repo / ".git").exists() else d.HERE)
    return source if name in d.COPIED else source.split(b"```python\n")[1].split(b"```")[0]


@functools.cache
def functions(name):
    return {n.name: n for n in ast.parse(pinned(name)).body if isinstance(n, ast.FunctionDef)}


def uid(n):
    return f"00000000-0000-4000-8000-{n:012d}"


REQUEST = re.compile(r"(\S+) (\S+) (\S+)(?: key=(\S+))?(?: if=(\d+))? (\d{3})(?: replayed=(\w+))?"
                     r"(?: ([A-Za-z][\w-]*))?(?: ([^\s[]+)@(\d+)(?:/([^/\s]+)/([^/\s]+))?)?(?: \[(.*)\])?")


def full(text):
    """The IDs behind the numbers of STEPS."""
    return re.sub(r":(\d+)", lambda m: uid(int(m[1])), text)


# The lines that run 52540138858 recorded of each watched test, as it stands in its originals. A probe that was red ends
# at its assertion.
LINES = {
    "A-N01": "307-309,311-319,314,321-323,325-329,332,334-339,342-350,352-357,360,363-372",
    "A-E01": "377-379,381-382,381,383-386,385,389-394,392,395,391,396-397,399-404,407-410,409,412,415-416,415,418",
    "A-E02[consent_withdrawn]": ("424-427,430-438,433,440-445,442,447,450-458,453,460-462,461,463,465,464-466,465-466,465,464,468,471-475,473,"
     "481-483,482,484,487,486-488,487-488,487,486,490-491,494-497,500"),
    "A-E02[profile_changed]": ("424-427,430-438,433,440-445,442,447,450-458,453,460-462,461,463,465,464-466,465-466,465,464,468,471,477-479,"
     "481-483,482,484,487,486-488,487-488,487,486,490-491,494-497,500"),
    "B-N01": ("510-514,516-517,516,518,520-526,528-530,527,533-537,539-542,540-542,540-542,540-542,540-542,540,544,548,552-558,"
     "555,560-563,560,565,568-572,571,573,571,574,571-574,571,575,571,575,571,575,571,577-581,576,583-584,583,585,583,"
     "586,583-586,583,587,583,587,583,587,583,590-596,590,598-600,602-609,603,611-614,617-619,618,620-621,618,623-625,"
     "624,627-628,627,623,630-632,634-639,636,642-649,646-649,646-649,646,651,653,651,655,657,655"),
    "B-E01": ("663-664,666-667,666,668-675,677-680,678-680,678-680,678-680,678-680,678,681-682,685-689,691-695,690,697-698,686,"
     "700-702,704,702,708-717"),
    "B-E02": "722-723,725-729,731-735,737-741,743-747,742,749-750,738,752-754,756,754",
    "C-N01": ("767-769,772-773,772,774-778,780-782,784-785,787-790,786,792-793,792,795,792-795,792,796,792,796,792,796,792,"
     "798-800,799,801-802,799,804-809,811-812,815,813,815-816,814-816,814-816,814-815,813,818-824,827-830,832-834,831,"
     "836-837,836,839,836-839,836,840,836,840,836,840,836,841-843,845-846,848-852,851-852,851,854-859"),
    "C-E01": ("864-865,867-870,873-877,874,879-882,884-889,883,891,879,893,895-898,900-902,899,904-905,895,907-909,911-916,"
     "918-920,917,922,913,924-927"),
    "C-E02": ("932-933,935-938,940-944,946-949,945,951,941,953,955,940,957-962,964-967,963,969-970,959,971,959,971,959,971,959,"
     "973-979,981-983,980,985-986,976,987,976,987,976,987,976,989-995,994,997-998"),
    "C-E03": ("1003-1005,1007-1009,1011-1017,1019-1021,1018,1023,1014,1025,1027-1028,1027,1029,1027,1030,1032-1033,1035,"
     "1034-1036,1035-1036,1035-1036,1035,1034,1038-1039,1042-1043,1045,1044-1046,1045-1046,1045-1046,1045,1044,1048"),
    "D-N01": "1058-1060,1062-1067,1069-1073,1072,1074-1076,1071,1078-1081",
    "D-E01": "1086-1087,1089-1092,1094-1095,1097-1098,1100-1104,1106-1109",
    "D-E02": "1114-1116,1119,1121-1129,1124,1131-1132,1135,1138-1141,1138,1143-1144,1147,1150-1155,1158-1161",
    "g1": "31-38,36,40-43",
    "g2": "47-51,50,53",
    "g3": "58-62",
    "g4a": "67-70,69,71-73,72,74,72,75-78",
    "g4b": "82-85,84,86-91,90-91,90,93-96,94-96,94-96,94-96,94-96,94,97-99,98,101-102,101,104",
    "g4c": "108-111,110,112-117,116-117,116,119-122,120-122,120-122,120-122,120-122,120,123-127,129-131,128,133,126,125,135",
    "g5": "139-147,145,148,145,149-151",
    "g6": "155-160",
    "g7": "164-174,172,175,172,176-179",
    "g8": "183-190,189,191-193,192,194,192,195-199,197,200,197,201-202",
    "g9": ("206-212,214,212,214,212,214,212,214,212,214,212,214,212,214,212,214,212,214,212,214,212,214,212,214,212,214,212,"
     "214,212,214,212,214,212,214,212,214,212,214,212,214,213,212,214,212"),
    "g18[original]": "39-46,48-52,54,56,61-65,73-76",
    "g18[unknown]": "39-46,48-55,61-76",
    "g18[wrong_key]": "39-46,48-54,56-59,57,61-76",
    "g18[wrong_reference]": "39-46,48-54,56-59,57,61-76",
}
RED_PROBES = ["g1", "g2", "g3", "g4a", "g8", "g9"]
# Beyond the fields in STEPS, what the assertions of the pinned tests ask of an answer: by case and line, for the answer
# itself or for each row of its list. Written from the assertions, not from the tool.
KEPT = {
    "A-N01": {325: dict(audience=dict(kind="model"), recipient_count=1), 334: dict(accepted_at="t", delivered_at=None, read_at=None),
              345: dict(receipt_id="r"), 346: dict(receipt_id="r"),
              352: dict(accepted_at="t", delivered_at="t", read_at="t", receipts=[dict(state="delivered"), dict(state="read")])},
    "A-E01": {399: {":17": dict(accepted_at=None, last_error_code="entitlement_revoked"), ":19": dict(accepted_at="t")}},
    "A-E02[consent_withdrawn]": {465: {":38": dict(audience=dict(kind="member"))}, 487: {":41": dict(last_error_code="entitlement_revoked")}},
    "A-E02[profile_changed]": {465: {":38": dict(audience=dict(kind="member"))}, 487: {":41": dict(last_error_code="entitlement_revoked")}},
    "B-N01": {603: dict(provider_message_ref="provider-ref-b-orig"), 642: dict(content_sha256="c" * 64)},
    "B-E01": {710: {":25": dict(attempt_count=5, last_error_code="provider_rejected")}},
    "B-E02": {732: dict(delivered_at="t", read_at=None, allowed_actions=[])},
    "C-N01": {815: {":20": dict(last_error_code="publication_withdrawn", accepted_at=None)}, 841: dict(correction_publication_id=":38"),
              848: {":43": dict(replaces_delivery_id=":42"), ":45": dict(replaces_delivery_id=":44")},
              854: {":29": dict(correction_publication_id=":38")}},
    "C-E01": {869: dict(published_at="t"), 924: dict(published_at="t")},
    "C-E02": {990: dict(withdrawal_reason_code="recalled_then_reassessed", recipient_count=1)},
    "C-E03": {1032: dict(recipient_count=1), 1042: dict(recipient_count=2)},
    "D-E01": {1090: dict(entitlement_id="e", content_sha256="c" * 64),
              1100: dict(entitlement_id="e", content_sha256="c" * 64, receipts=[dict(state="delivered")]),
              1106: dict(audience=dict(kind="service", snapshot_sha256="a" * 64))},
    "g4a": {76: dict(allowed_actions=[])},
}
# What a test holds itself, by its name for it: a version, a publication with its version, a member, or the messages by member.
HELD = {
    "A-N01": dict(version=":23"), "A-E01": dict(research=":18=:12", messages_before={":1": ":17", ":5": ":19"}),
    "A-E02[consent_withdrawn]": dict(common_version=":24", private_version=":34"),
    "A-E02[profile_changed]": dict(common_version=":24", private_version=":34"),
    "B-N01": dict(member_a=":9", member_b=":13", member_c=":17", research=":1=:24", messages={":9": ":3", ":13": ":5", ":17": ":7"}),
    "B-E01": dict(research=":13=:8", message=":25"),
    "C-N01": dict(recalled=":17=:12", orig=":29=:25", repl=":38=:34", messages={":1": ":19", ":5": ":20"}),
    "C-E01": dict(orig=":13=:8", repl=":23=:19", orig_version=":8", repl_version=":19"), "C-E02": dict(orig=":13=:8", reissued=":23=:19"),
    "C-E03": dict(orig=":17=:12", repl=":27=:23"), "D-N01": dict(v1=":17=:12", v2=":26=:22", v1_ver=":12", v2_ver=":22"),
    "D-E01": dict(research=":13=:8"), "D-E02": dict(private_version=":17"),
    "g1": dict(version=":23"), "g5": dict(pub_info=":13=:8"), "g6": dict(v1=":13=:8"), "g7": dict(pub_info=":13=:8"),
    "g8": dict(pub_info=":17=:12"), "g9": dict(pub_info=":13=:8"),
}
# The version of each publication of a test that holds only the version.
VERSION_OF = {"A-N01": {":28": ":23"}, "A-E02[consent_withdrawn]": {":29": ":24", ":38": ":34"}, "A-E02[profile_changed]": {":29": ":24", ":38": ":34"},
              "D-E02": {":22": ":17"}}


def content(version):
    """A digest for each version."""
    return hashlib.sha256(version.encode()).hexdigest()


def held(case, name):
    value = HELD.get(case, {}).get(name, {"member_a": ":1", "member_b": ":5"}.get(name))

    def message(n):
        if case in ("A-E01", "B-E01"):
            recipient = uid(14 if case == "B-E01" else 21 if n == ":19" else 20)
            publication = uid(13 if case == "B-E01" else 18)
            return dict(id=full(n), recipient_id=recipient, provider_idempotency_key=f"{publication}:{recipient}:legendflow", rendered_sha256="c" * 64)
        if case == "B-N01":
            recipient = uid(int(n[1:]) - 1)
            return dict(id=full(n), recipient_id=recipient, provider_idempotency_key=f"{uid(1)}:{recipient}:legendflow", rendered_sha256="c" * 64)
        return dict(id=full(n), provider_idempotency_key=full(f":1:{n}:legendflow"), rendered_sha256="c" * 64)
    if name in d.SIGNED:
        return dict(id=full(value), report_content_sha256=content(full(value)), signed_at=f"2026-01-01T00:00:{int(value[1:]):02}+00:00")
    if name in d.PUBLISHED:
        publication, version = map(full, value.split("="))
        return dict(stage="published", publication_id=publication, report_version_id=version)
    if name in d.MEMBERS:
        return dict(customer_id=full(value))
    return message(value) if name == "message" else {full(k): message(v) for k, v in value.items()} if name in d.MESSAGES else ["reconcile_delivery"]


# Requests of the test itself that STEPS leaves out, because they only prepare the case.
PREPARED = {"A-N01": [(313, "GET", "analyst")], "C-E01": [(874, "POST", "analyst"), (879, "POST", "analyst")], "D-E02": [(1123, "GET", "analyst")],
            "A-E02[consent_withdrawn]": [(432, "GET", "analyst"), (452, "GET", "analyst"), (472, "GET", "member-b")],
            "A-E02[profile_changed]": [(432, "GET", "analyst"), (452, "GET", "analyst"), (478, "GET", "cms-operator")],
            "g1": [(35, "GET", "analyst")]}
# What an answer must be for the assertion of a red probe to hold: 200 in lines 43, 53, 62 and 212, a field about the
# adoption in line 54, an action in line 78, and three codes in line 202. The pinned product gives none of these.
FIXED_ANSWERS = {
    "g1": {42: dict(status=200, response=dict(report_version_id=":23", content_sha256=content(uid(23)), audit_access_id=":900"))},
    "g2": {50: dict(status=200, response=dict(items=[dict(id=":15", state="accepted", version=2, customer_id=":1", publication_id=":13",
                                                          adoption_state=True)]))},
    "g3": {61: dict(status=200, response=dict(items=[]))},
    "g4a": {76: dict(response=dict(items=[dict(id=":15", state="suppressed", version=2, customer_id=":1", publication_id=":16",
                                               allowed_actions=["resume_delivery"])]))},
    "g8": {190: dict(response=dict(code="report_not_readable", status=403)), 195: dict(response=dict(code="entitlement_suspended", status=403)),
           201: dict(response=dict(code="publication_withdrawn", status=403))},
    "g9": {211: dict(status=200, response=dict(report_version_id=":8", content_sha256=content(uid(8)), audit_access_id=":900"))},
}


def traced(case):
    """The recorded lines of a case. Of a red probe up to its assertion."""
    return [n for part in LINES[case].split(",") for first, _, last in [part.partition("-")] for n in range(int(first), int(last or first) + 1)]


def exchanges(case, fixed=False):
    """The requests, effects and facts of a case as the observer records them. A red probe has the answers of the pinned product.

    With fixed it has those that its assertion asks for."""
    kind = case.partition("[")[0]
    text = re.sub(r"\n +(?=:)", " ", d.STEPS.get(case) or d.STEPS[kind])
    requests, effects, facts = [], [], {}

    waiting = list(PREPARED.get(case, []))
    versions = {full(k): full(v) for k, v in VERSION_OF.get(case, {}).items()}
    versions |= dict(map(full, v.split("=")) for v in HELD.get(case, {}).values() if isinstance(v, str) and "=" in v)

    def add(target, **entry):
        while waiting and waiting[0][0] < entry["line"]:
            at, method, actor = waiting.pop(0)
            requests.append(dict(actor=actor, method=method, path="/api/v1/prepared", query={}, status=200, version=None, response={}, line=at,
                                 **(dict(key=None, replay=None) if method == "GET" else dict(key="prepared", replay="false")), seq=len(requests + effects)))
        target.append(dict(entry, seq=len(requests + effects)))

    def fields(**found):
        return {k: int(v) if k == "version" else full(v) for k, v in found.items() if v not in (None, "-")}
    # Seeding introduces every record first, so each keeps the number it has in STEPS.
    for n in range(1, 1 if kind == "g18" else 1 + max(map(int, re.findall(r":(\d+)", text)), default=1)):
        add(requests, actor="cms-operator", method="GET", path="/api/v1/seed/" + uid(n), query={}, status=200,
            key=None, version=None, replay=None, response={}, line=traced(case if case in LINES else kind)[0])
    for line in text.strip().splitlines():
        at, rest = line.split(None, 1)
        if at in d.FACTS.get(kind, []):
            facts[at] = list(map(full, rest.split()))
            continue
        if re.match(r"(send|lookup)", rest):
            ops, key = rest.split()
            for op, other, count in re.findall(r"(\w+)(~?)(?:\*(\d+))?(?:,|$)", ops):
                for _ in range(int(count or 1)):
                    add(effects, op=op, key=full(key), line=int(at), thread="other" if other else "test")
            continue
        actor, method, target, key, match, status, replay, result, record, version, customer, publication, items = REQUEST.fullmatch(rest).groups()
        path, _, query = full(target).partition("?")
        response = fields(**{"code" if int(status) >= 400 else "status" if "/webhooks/" in target else "state": result}, id=record, version=version,
                             customer_id=customer, publication_id=publication)
        if int(status) >= 400:
            response["status"] = int(status)
        if items is not None:
            response["items"] = [fields(**re.fullmatch(
                r"(?P<id>\S+)=(?P<state>\S+)@(?P<version>\S+)/(?P<customer_id>\S+)/(?P<publication_id>\S+)", i).groupdict())
                for i in items.split()]
            # The service lists a notice before the original of the same member.
            response["items"].sort(key=lambda i: at == "815" and i["id"] != uid(22))
        add(requests, actor=None if actor == "-" else actor, method=method, path="/api/v1" + path,
            query=dict(q.split("=") for q in query.split("&")) if query else {}, status=int(status), key=key and full(key),
            version=match and f'"{match}"', replay=replay, response=response, line=int(at))
        name = full(target).removeprefix("/")
        for part in (response["items"] if items is not None else [response]):
            kept, own = KEPT.get(case, {}).get(int(at), {}), part.get("publication_id" if name == "member/feed" else "id")
            if any(k.startswith(":") for k in kept):
                kept = next((v for k, v in kept.items() if full(k) == own), {})
            part.update({k: full(v) if isinstance(v, str) else v for k, v in kept.items()})
            if int(status) < 400 and name.startswith(("publications", "member/feed")):
                version = versions[part.get("publication_id" if name == "member/feed" else "id")]
                part.update(dict(report_version_ids=[version]) if name == "member/feed" else dict(report_version_id=version))
        if int(status) < 400 and name.endswith("/access"):
            version = name.split("/")[2]
            response.update(report_version_id=version, content_sha256=content(version), audit_access_id=uid(900 + len(requests)))
        if fixed and int(at) in FIXED_ANSWERS[case]:
            answer = json.loads(full(json.dumps(FIXED_ANSWERS[case][int(at)])))
            requests[-1].update(answer)
    found = {asked[1]: content(asked[1]) for r in requests if r["status"] == 200 for asked in [d.ACCESS.fullmatch(r["path"])] if asked}
    return dict(requests=requests, effects=effects, **({"facts": facts} if facts else {}), **({"contents": found} if found else {}))


STAGE = re.compile(r"(?:(setup|teardown) )?(\S+) (\w+)(~?)(?:#(\d+))?=(.*?)(?: \*(\d+))?")


def follow(row):
    """The traffic that TRAFFIC describes for this test, as the observer records it. For a watched case, that of its effects."""
    known, calls = d.expected_traffic().get(row["node"]), []
    test = row["node"].partition("::")[2].partition("[")[0]
    for line in known.either[0] if known else []:
        port, key, steps = line.split(" ", 2)
        for step in steps.split(", "):
            phase, at, op, other, process, answer, times = STAGE.fullmatch(step).groups()
            calls += [dict(port=port, op=op, key=full(key), answer=None if answer == "-" else answer, phase=phase or "call",
                           at=at if ":" in at else f"{test}:{at}", process=int(process or 0), thread="other" if other else "test")
                      for _ in range(int(times or 1))]
    if row["effects"]:
        # TRAFFIC has one line for each original, the effects have them as they came. Each line belongs to the key that
        # went out in the same way at the same lines of the test. The probes have no lines there, but the same calls.
        ways, lines = {}, {}
        for call in calls:
            lines.setdefault(call["key"], []).append(call)
        for effect in row["effects"]:
            ways.setdefault(effect["key"], []).append((effect["op"], effect["thread"], f"{test}:{effect['line']}"))
        free = list(lines.values())
        for key, way in ways.items():
            # A line that names a helper of the test does not say from where the test called it.
            fits = [line for line in free if len(line) == len(way) and all(
                (c["op"], c["thread"]) == one[:2] and (c["at"] == one[2] or not c["at"].startswith(test + ":")) for c, one in zip(line, way))]
            mine = next(iter(fits), None)
            if mine:
                free.remove(mine)
            ways[key] = iter(mine or [dict(port="M09", op=op, answer="rejected" if op == "send" else "unknown", phase="call", at=None, process=0,
                                           thread=thread) for op, thread, _ in way])
        calls = [dict(next(ways[e["key"]]), key=e["key"]) for e in row["effects"]]
    children = known.children if known else 0
    row.update(traffic=calls, children=dict(spawned=children, watched=children))
    return row


def changed(good, change, renumber=True):
    """A copy with one change. Counted anew, so that only what is recorded can object and not its number."""
    row = copy.deepcopy(good)
    change(row)
    if renumber:
        for n, event in enumerate(sorted((row["requests"] or []) + (row["effects"] or []), key=lambda e: e["seq"])):
            event["seq"] = n
    return row


def case_row(source, name, meta, variant="", prefix="::", fixed=False):
    """A finished case of the pinned tests, or one of the six probes that stop at their assertion."""
    node = f"{prefix}{name}{variant}"
    case, lines = d.case_of(node), traced(d.case_of(node))
    row = dict(node=node, identity=meta, phases=GREEN, errors=[], pg=False, duration=0.1, lines=lines)
    names = set().union(*map(d.stored, ast.walk(functions(source)[name]))) & d.LOCALS
    if names:
        row["locals"] = {n: held(case, n) for n in sorted(names)}
    if fixed:
        # The lines behind the assertion that stopped the recorded run. Those of its message came only because it failed.
        row["lines"] = lines + [54] if case == "g2" else lines[:lines.index(212) + 1] if case == "g9" else lines
    elif case in RED_PROBES:
        row.update(broken(*MESSAGES[case]))
    row = follow(dict(row, **exchanges(case, fixed)))
    if case.startswith("g18"):
        key = "50000000-0000-0000-0000-000000000001:30000000-0000-0000-0000-000000000001:legendflow"
        ref = "synthetic-" + key
        row["facts"]["original"][0] = key
        row["recovery"] = {k: [uid(3), key, ref] for k in ("original", "restored")}
        replies = {"[wrong_key]": ["unrelated", ref], "[wrong_reference]": [key, "unrelated"], "[unknown]": [None, None]}
        for e, call in zip(row["effects"], row["traffic"]):
            e["key"] = call["key"] = key
            call["reply"] = {45: [None, ref], 62: replies.get(variant, [key, ref]), 71: [key, ref]}[e["line"]]
    received = {}
    for r in row["requests"]:
        line, answer = r["line"], r["response"]
        if r["path"] == "/api/v1/webhooks/message-receipts":
            target = uid({"A-N01": 30, "B-N01": 3, "C-N01": 19}.get(case, 15))
            event = uid(2000 + (345 if line == 346 else line))
            state = "read" if line == 349 else "delivered"
            receipt = uid(4000 + (345 if line == 346 else line))
            r["receipt"] = dict(delivery_id=target, event_id=event, provider_status=state)
            answer.update(receipt_id=receipt, event_id=event)
            received.setdefault(target, {})[event] = dict(id=receipt, event_id=event, state=state)
        if r["path"] == "/api/v1/deliveries":
            for item in answer.get("items", []):
                if case in ("A-E01", "B-E01"):
                    item.update(content_sha256="c" * 64)
                    if item.get("state") == "accepted":
                        item.update(provider_message_ref="synthetic-" + row["effects"][-1]["key"])
                item["receipts"] = list(received.get(item["id"], {}).values())
        if case.startswith("B-") and r["path"].endswith("/redrive"):
            delivery = {"B-N01": 7, "B-E01": 25, "B-E02": 15}[case]
            row["dispatch"] = dict(id=r["path"].split("/")[-2], message_id=uid(delivery), version=1,
                                   dead_letter_event_id=None if case == "B-E02" else uid(3010))
            r["expected_event_id"] = uid(3010)
            if r["status"] == 202:
                answer.pop("state", None)
                answer.update(status="accepted", event_id=uid(3010), receipt_id=uid(3011))
        if case == "B-N01" and line in (552, 554, 590, 603, 642):
            for item in answer.get("items", [answer]):
                count = {uid(3): 1, uid(5): {552: 5, 554: 5, 590: 6, 603: 7, 642: 7}[line], uid(7): 6 if line == 642 else 5}
                if item["id"] == uid(3) or item["id"] == uid(7) and line == 642:
                    item["provider_message_ref"] = "synthetic-" + row["facts"]["delivered" if item["id"] == uid(3) else "failed"][0]
                if item["id"] == uid(5) and line >= 603:
                    item["provider_message_ref"] = "provider-ref-b-orig"
                item.update(attempt_count=count[item["id"]], content_sha256="c" * 64,
                            allowed_actions=[] if item["state"] == "delivered" else ["reconcile_delivery"])
    return row


def uc_rows(meta):
    prefix = d.COPIED["test_uc08.py"] + "::"
    return [case_row("test_uc08.py", n, meta, v, prefix) for n in functions("test_uc08.py") if n.startswith("test_uc08_")
            for v in (["[consent_withdrawn]", "[profile_changed]"] if "_a_e02_" in n else [""])]


def gap_rows(meta, fixed=None):
    """The probes as the pinned product leaves them, six of them red. Those in fixed have what their assertions ask for."""
    fixed = [] if fixed is None else fixed
    return [case_row("test_gaps.py", n, meta, fixed=d.case_of("::" + n) in fixed) for n in functions("test_gaps.py") if n.startswith("test_g")]


def restore_rows(meta):
    name, = (n for n in functions("test_g18.py") if n.startswith("test_g18_"))
    return [case_row("test_g18.py", name, meta, f"[{v}]", d.COPIED["test_g18.py"] + "::")
            for v in ["original", "unknown", "wrong_key", "wrong_reference"]]


def broken(line, message, status=403, kind="AssertionError", raised=None, phase="call", own=True):
    """The recorded shape of one red probe. The exchanges stay those of the row."""
    return dict(phases=RED if phase == "call" else dict(setup="failed", teardown="passed"),
                errors=[dict(phase=phase, type=kind, line=line, stop=line if phase == "call" else None,
                             raised=raised or f"test_gaps.py:{line}", message=message, own=own)])


# The message of each red probe in run 52540138858, up to the first line of what pytest adds.
FORBIDDEN = ("{'type': 'https://problems.example.invalid/m09/forbidden', 'title': 'Forbidden', 'status': 403, "
             "'detail': 'actor is not authorized for this operation', ...}\nassert 403 == 200")
DENIED = "report_access_not_entitled"
MESSAGES = {"g1": (43, f"(403, '{DENIED}')\nassert 403 == 200"), "g2": (53, FORBIDDEN), "g3": (62, FORBIDDEN),
            "g4a": (78, "[]\nassert [] != []"), "g8": (202, f"('{DENIED}', '{DENIED}', '{DENIED}')\nassert 1 == 3"),
            "g9": (212, f"(403, '{DENIED}')\nassert (403 == 200 or '{DENIED}' != '{DENIED}')")}


def stop(file, line, message, kind="TimeoutError"):
    """What node prints above and below the row of a test that stopped there. A script that crashed says it above."""
    if kind == "AssertionError":
        return (f"# AssertionError [ERR_ASSERTION]: {message}\n#     at wait (C:\\{file}.mjs:43:10)\n"
                f"#     at async <anonymous> (C:\\{file}.mjs:{line}:1) {{\n", "  ---\n  error: 'test failed'\n  ...\n")
    return "", (f"  ---\n  location: 'C:\\\\{file}.mjs:1:1'\n  error: '{message}'\n  name: '{kind}'\n  stack: |-\n"
                f"    T (C:\\{file}.mjs:{line}:16)\n  ...\n")


def tap(names, red=(), aside=(), plain=True):
    """A whole TAP stream as node prints it, with diagnostics below the green rows too unless plain."""
    rows = []
    for i, name in enumerate(names, 1):
        above, below = red[name] if name in red else ("", "" if plain else "  ---\n  duration_ms: 1\n  type: 'test'\n  ...\n")
        rows.append(f"{above}# Subtest: {name}\n{'not ' if name in red else ''}ok {i} - {name}{' # SKIP later' if name in aside else ''}\n{below}")
    return "TAP version 13\n" + "".join(rows) + (
        f"1..{len(names)}\n# tests {len(names)}\n# pass {len(names) - len(red) - len(aside)}\n# fail {len(red)}\n"
        f"# cancelled 0\n# skipped {len(aside)}\n# todo 0\n")


DOM = [f"dom case {i}" for i in range(59)]
TAPS = dict(delivery=[r"tests\\delivery.mjs"],
            layout=[f"Edge 1440×900 {n} keeps labels readable, scroll local and restores row focus" for n in d.SAMPLES[:3]])
STOPS = dict(delivery=[stop("delivery", 64, "page text", "AssertionError")],
             layout=[stop("delivery-monitor-layout", line, call + ": Timeout 30000ms exceeded.") for line, call in
                     [(124, "page.waitForFunction"), (124, "page.waitForFunction"), (161, "locator.waitFor")]])
# The tests that ask outside are listed in TRAFFIC. The names of the other M08, M09 and DOM cases are not in this
# repository's tools. The rounds below use made-up names for those, so their digests replace the pinned ones.
UC = [r["node"] for r in uc_rows({})]


def names_of(module, count, pg):
    listed = {node: known.pg for node, known in d.expected_traffic().items() if node.startswith(module + "/") and node not in UC}
    free = count - len(listed)
    return {f"{module}/test_a.py::test_{i}": i < pg - sum(listed.values()) for i in range(free)} | listed


OTHER = dict(M08=names_of(d.M08, 240, 55), M09=names_of(d.M09, 419 - len(UC), 162))
for group, nodes in [("M08", [*OTHER["M08"]]), ("M08:pg", [n for n, pg in OTHER["M08"].items() if pg]), ("M09", UC + [*OTHER["M09"]]),
                     ("M09:pg", [n for n, pg in OTHER["M09"].items() if pg]), ("dom", DOM)]:
    d.FIXED[group] = (len(nodes), d.digest_of(nodes))
PINNED_NAMES = dict(d.NAMES)
for group in ("M08", "M09"):
    d.NAMES[group] = [d.short_digest("pg:" * pg + node) for node, pg in [*OTHER[group].items(), *((n, False) for n in UC if group == "M09")]]
d.NAMES["dom"] = [d.short_digest(name) for name in DOM]


# A case of each group as the record names it, when it is red.
PLAIN = {name + ":pg" * pg: f"{name}:{'pg:' * pg}" + next(n for n, mark in OTHER[name].items() if mark == pg and "/test_a.py::" in n)
         for name in ("M08", "M09") for pg in (False, True)}


def linux_round(directory, meta, fixed=tuple(RED_PROBES)):
    """A complete synthetic Linux round. Every row is green, as after a product that gives the probes what they ask for.

    With fixed=() it has the red rows of the pinned product."""
    def plain(name):
        return [follow(dict(node=node, identity=meta, phases=GREEN, errors=[], requests=None, effects=None, lines=[],
                            pg=pg, duration=0.1)) for node, pg in OTHER[name].items()]
    groups = dict(M08=plain("M08"), M09=uc_rows(meta) + plain("M09"), gaps=gap_rows(meta, fixed), restore=restore_rows(meta))
    d.write(directory / "preflight.json", meta)
    steps_before(directory, meta)
    for name in d.SOURCES:
        (directory / name).write_bytes(pinned(name))
    jobs = {g: dict(exit=0, command=[g]) for g in d.GROUPS["linux"]}
    for name, rows in groups.items():
        save(directory, meta, jobs, name, rows)
    log(directory, meta, "pg16", "postgres (PostgreSQL) 16.9\n")
    log(directory, meta, "dom", tap(DOM))
    seal(directory, meta, jobs)
    return jobs


def steps_before(directory, meta):
    """The logs of the workflow itself."""
    for step in d.STEPS_BEFORE[meta["lane"]]:
        (directory / (step + ".log")).write_text(json.dumps(dict(identity=meta, step=step)) + f"\nadded 67 packages\n{step} ended\n",
                                                 encoding="utf8", newline="\n")

        d.finish_step(directory, meta, step, 0)


def log(directory, meta, group, body):
    (directory / (group + ".log")).write_text(json.dumps(dict(identity=meta, group=group, command=[group])) + "\n" + body,
                                              encoding="utf8", newline="\n")


def printed(rows):
    """What pytest prints of these rows with -v -ra --tb=short."""
    lines, red, words = [], [], []
    if witness := d.observation(rows):
        lines.append(witness)
    for r in rows:
        phases, node = r["phases"], r["node"]
        word = ("ERROR" if phases.get("setup") == "failed" else "SKIPPED (x)" if "skipped" in phases.values()
                else "FAILED" if phases.get("call") == "failed" else "PASSED")
        lines.append(f"{node} {word} [ 50%]")
        words.append(word.split()[0])
        if phases.get("setup") != "failed" and phases.get("teardown") == "failed":
            lines.append(f"{node} ERROR [ 50%]")
            words.append("ERROR")
        red += [(node, e) for e in r["errors"]]
    for title, call in [("ERRORS", False), ("FAILURES", True)]:
        mine = [(node, e) for node, e in red if (e["phase"] == "call") == call]
        lines += [f"=== {title} ==="] * bool(mine)
        for node, e in mine:
            file = node.partition("::")[0] or "../evidence/test_gaps.py"
            lines += [f"___ {node} ___", f"{file}:{e['line']}: in test", f"E   {e['type']}: {e['message']}"]
    if red:
        lines.append("=== short test summary info ===")
        lines += [f"{'FAILED' if e['phase'] == 'call' else 'ERROR'} {node} - {e['type']}: {e['message']}" for node, e in red]
    names = {"FAILED": "failed", "PASSED": "passed", "SKIPPED": "skipped", "ERROR": "error"}
    ends = [f"{words.count(word)} {name}{'s' * (name == 'error' and words.count(word) > 1)}" for word, name in names.items() if word in words]
    return "\n".join(lines) + f"\n=== {', '.join(ends)}, 1 warning in 1.23s (0:00:01) ===\n"


# What pytest prints when a file of tests cannot be loaded, and then ends with 2.
INTERRUPTED = "=== ERRORS ===\n!!! Interrupted: 1 error during collection !!!\n=== 1 error in 0.50s ===\n"


def save(directory, meta, jobs, name, rows):
    """One pytest group with the results its log prints."""
    red = any("failed" in r["phases"].values() for r in rows)
    jobs[name]["exit"] = int(red)
    for r in rows:
        if "call" not in r["phases"]:
            r.pop("duration", None)
            r["lines"] = []
    d.write(directory / (name + ".json"), dict(identity=meta, exit=int(red), collection=[], samples=rows))
    log(directory, meta, name, printed(rows))


def sealed_jobs(directory, meta, jobs):
    return {name: dict(job, digest=d.log_digest(directory, meta, name, job["exit"])) for name, job in jobs.items()}


def seal(directory, meta, jobs):
    d.write(directory / "receipt.json", dict(identity=meta, before=meta, after=meta, **d.CLAIMS, jobs=sealed_jobs(directory, meta, jobs),
            report=d.linux_report(directory, meta, jobs), files=d.inventory(directory)))


class Integrity(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.meta = d.identity("a" * 40, "99", "2", "linux")

    def test_second_round_header_under_current_dom_header(self):
        linux_round(self.dir, self.meta)
        self.assertEqual(self.judge()[0], 0)
        path = self.dir / "dom.log"
        current = path.read_bytes().splitlines(keepends=True)[0]
        log(self.dir, dict(self.meta, run="98"), "dom", tap(DOM))
        path.write_bytes(current + path.read_bytes())
        receipt = d.read(self.dir / "receipt.json")
        d.write(self.dir / "receipt.json", dict(receipt, files=d.inventory(self.dir)))
        self.assertEqual(self.judge()[0], 2)

    def test_log_bytes_exit_and_identity_are_independent_of_inventory(self):
        linux_round(self.dir, self.meta)
        original = d.read(self.dir / "receipt.json")
        for name in (*d.GROUPS["linux"], *d.STEPS_BEFORE["linux"]):
            path = self.dir / (name + ".log")
            raw = path.read_bytes()
            first, body = raw.split(b"\n", 1)
            for changed in (raw.replace(b"\n", b"\r\n", 1), first + b"\n" + first + b"\n" + body):
                path.write_bytes(changed)
                d.write(self.dir / "receipt.json", dict(original, files=d.inventory(self.dir)))
                self.assertEqual(self.judge()[0], 2, name)
            path.write_bytes(raw)
        for key, value in (("run", "98"), ("lane", "chrome"), ("attempt", "1")):
            self.assertNotEqual(d.log_digest(self.dir, dict(self.meta, **{key: value}), "dom", 0), original["jobs"]["dom"]["digest"])
        self.assertNotEqual(d.log_digest(self.dir, self.meta, "dom", 1), original["jobs"]["dom"]["digest"])

    def test_tap_bailout_and_false_green(self):
        jobs = linux_round(self.dir, self.meta)
        good = tap(DOM)
        for text in (good.replace("ok 2 -", "Bail out!\nok 2 -"), good + "TAP version 13\nBail out!\n",
                     good + "TAP version 13\n", good.replace("ok 2 -", "# TimeoutError: stop\nok 2 -")):
            log(self.dir, self.meta, "dom", text)
            seal(self.dir, self.meta, jobs)
            self.assertEqual(self.judge()[0], 2)
        names = TAPS["layout"]
        failed = tap(names, dict(zip(names, STOPS["layout"])))
        flipped = failed.replace("not ok 2", "ok 2").replace("# pass 0", "# pass 1").replace("# fail 3", "# fail 2")
        with self.assertRaises(ValueError):
            d.check_tap("layout", flipped, 1)

    def test_edge_diagnostics_follow_each_completed_wait(self):
        names = TAPS["layout"]
        edge = '# {"edge":"159.0.4402.55","pageOverflow":0}\n'
        red = tap(names, dict(zip(names, STOPS["layout"]))).replace("  ...\n", "  ...\n" + edge)
        green = tap(names, plain=False).replace("  ...\n", "  ...\n" + edge)
        for text, code in ((red, 1), (green, 0)):
            d.check_tap("layout", text, code, "159.0.4402.55")
            for bad in (text.replace(edge, "", 1), text.replace(edge, edge * 2, 1),
                        text.replace("159.0.4402.55", "159.0.8154.59")):
                with self.assertRaisesRegex(ValueError, "Edge diagnostic"):
                    d.check_tap("layout", bad, code, "159.0.4402.55")
        for field in ("failureType: 'testCodeFailure'", "code: 'ERR_TEST_FAILURE'", "name: 'TimeoutError'", "error: 'failed'"):
            with self.assertRaisesRegex(ValueError, "failure diagnostic"):
                d.check_tap("layout", green.replace("  ---", "  ---\n  " + field, 1), 0, "159.0.4402.55")

    def test_checkout_and_raw_files(self):
        meta = self.meta
        d.write(self.dir / "preflight.json", meta)
        receipt = dict(identity=meta, before=meta, after=meta, **d.CLAIMS, jobs={})
        for group in d.GROUPS["linux"]:
            receipt["jobs"][group] = dict(exit=0, command=[group])
            log(self.dir, meta, group, "")
        receipt["files"] = d.inventory(self.dir)
        for key, value in [("product", "b" * 40), ("tool", "b" * 40), ("run", "98"), ("attempt", "1"), ("lane", "chrome")]:
            d.write(self.dir / "receipt.json", {**receipt, "after": {**meta, key: value}})
            with self.assertRaisesRegex(ValueError, "checkout/run"):
                d.verify(self.dir, meta)
        d.write(self.dir / "receipt.json", receipt)
        (self.dir / "dom.log").write_text("other")
        with self.assertRaisesRegex(ValueError, "artifact digest"):
            d.verify(self.dir, meta)
        with self.assertRaises(ValueError):
            d.identity(d.PIN, "1", "1", "linux")
        with self.assertRaises(ValueError):
            d.identity("abcd", "1", "1", "linux")

    def test_missing_duplicate_failure_skip_and_empty(self):
        rows = uc_rows(self.meta) + gap_rows(self.meta, RED_PROBES) + restore_rows(self.meta)
        self.assertEqual(len(d.matrix(rows)), 25)
        self.assertEqual({r["status"] for r in d.matrix(rows)}, {"passed"})
        for bad in [[], rows[1:], rows + rows[:1], rows[:-1], rows[:3] + rows[4:]]:
            self.assertIn("not_run", [r["status"] for r in d.matrix(bad)])
        for state in ["failed", "skipped"]:
            rows[0].update(phases={**GREEN, "call": state}, errors=broken(1, "x")["errors"])
            self.assertEqual(d.matrix(rows)[0]["status"], state)
        d.write(self.dir / "M09.json", dict(identity=self.meta, samples=rows + rows[:1], exit=0, collection=[]))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            d.linux_report(self.dir, self.meta, {})
        with self.assertRaisesRegex(ValueError, "M09"):
            d.linux_report(self.dir, {**self.meta, "attempt": "3"}, {})

    def test_tap_needs_every_pinned_row_once(self):
        for group, names in TAPS.items():
            good, red = tap(names), tap(names, {names[-1]: stop("x", 1, "x")})
            d.check_tap(group, good, 0)
            d.check_tap(group, red, 1)
            last = f"ok {len(names)} - {names[-1]}\n"
            for text, code in [("", 0), (good * 2, 0), (good, 1), (red, 0), (good.replace(last, ""), 0),
                               (good.replace(last, last * 2), 0), (good.replace(names[-1], "other"), 0),
                               (good.replace(last, last.replace("\n", " # SKIP later\n")), 0),
                               (good[:good.index("1..")], 0), (red.replace("# cancelled 0", "# cancelled 1"), 1),
                               (good.replace("# skipped 0\n", ""), 0), (good.replace("# fail 0", "# fail 1"), 0),
                               (good.replace(f"1..{len(names)}", f"1..{len(names) + 1}"), 0), (good.replace("# pass", "# passed"), 0)]:
                with self.assertRaises(ValueError, msg=text):
                    d.check_tap(group, text, code)

    def test_a_row_that_did_not_run_is_never_green(self):
        """First, middle and last, with diagnostics below every row, below none, or below some."""
        for group, names in dict(TAPS, dom=DOM).items():
            whole = tap(names, plain=False)
            below = "  ---\n  duration_ms: 1\n  type: 'test'\n  ...\n"
            for form in (whole, tap(names), whole.replace(below, "", 1), whole.replace(below, "", max(1, len(names) // 2))):
                self.assertEqual([i["result"] for i in d.tap_items(group, form)], ["passed"] * len(names))
                for at in {0, len(names) // 2, len(names) - 1}:
                    row = f"\nok {at + 1} - {names[at]}\n"
                    for word, field in [("SKIP", "skipped"), ("TODO", "todo"), ("skip later", "skipped")]:
                        aside = (form.replace(row, f"{row[:-1]} # {word}\n").replace(f"# {field} 0", f"# {field} 1")
                                 .replace(f"# pass {len(names)}", f"# pass {len(names) - 1}"))
                        d.check_tap(group, aside, 0)
                        self.assertEqual([i["result"] for i in d.tap_items(group, aside)],
                                         ["skipped" if n == at else "passed" for n in range(len(names))])
                        log(self.dir, self.meta, group, aside)
                        n = d.tally(self.dir, group, {})
                        self.assertEqual([n.get(k, 0) for k in d.COUNTS], [len(names)] + [len(names) - 1] * 2 + [0, 0, 1, 0])

    def test_a_skipped_row_keeps_the_round_from_passing(self):
        jobs = linux_round(self.dir, self.meta)
        for aside in (DOM[:1], DOM[1:2], DOM[30:31], DOM[-1:], DOM):
            for plain in (True, False):
                log(self.dir, self.meta, "dom", tap(DOM, aside=aside, plain=plain))
                seal(self.dir, self.meta, jobs)
                code, out, err = self.judge()
                self.assertEqual((code, out.count("| skipped |")), (1, len(aside)), err)
                self.assertIn(f"| dom:{aside[0]} | skipped |", out)
        for lane, group in [("chrome", "delivery"), ("msedge", "layout")]:
            meta = {**self.meta, "lane": lane}
            log(self.dir, meta, group, tap(TAPS[group], aside=TAPS[group][:1]))
            self.assertEqual(d.windows_report(self.dir, meta, {})["items"][-len(TAPS[group])]["result"], "skipped")

    def watch(self, function, port, client=None):
        """Run one function under the observer, as the pinned tests are."""
        class Client:
            def send(self, request):
                return SimpleNamespace(request=request, status_code=200, headers={}, content=b'{"state": "x", "secret": "s"}')

        row = dict(node="::test_g5_x", lines=[])
        modules = {"httpx": SimpleNamespace(), "httpx._client": SimpleNamespace(Client=Client)}
        with patch.dict(sys.modules, modules), d.observe(row, function.__code__, port, {"token": SimpleNamespace(key="sales")}):
            row["result"] = function(Client())
        function(Client())  # Afterwards nothing may be recorded any more.
        return row

    def test_sends_on_every_thread_are_counted(self):
        class Port:
            def send(self, channel, destination, idempotency_key, digest):
                return "sent"

            def lookup(self, channel, idempotency_key):
                return "found"

        def example(client):
            plain, wrapped = Port(), Port()
            wrapped.send, wrapped.lookup = Mock(wraps=wrapped.send), Mock(wraps=wrapped.lookup)
            plain.send("ch", "to", "direct", "x")
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(plain.send, "ch", "to", "worker", "x").result()
                pool.submit(wrapped.send, "ch", "to", "mock", "x").result()
                pool.submit(wrapped.lookup, "ch", idempotency_key="mock").result()
            # A Mock that answers by itself never reaches the port, and a reset forgets its calls.
            wrapped.lookup.return_value = "unknown"
            wrapped.lookup.reset_mock()
            wrapped.lookup("ch", "again")
            return wrapped.send.call_count, wrapped.lookup.call_count

        row = self.watch(example, Port)
        self.assertEqual(row["result"], (1, 1))
        self.assertEqual([(e["op"], e["key"], e["thread"]) for e in row["effects"]],
                         [("send", "direct", "test"), ("send", "worker", "other"), ("send", "mock", "other"),
                          ("lookup", "mock", "other"), ("lookup", "again", "test")])
        self.assertTrue(all(e["line"] in row["lines"] for e in row["effects"]))

        # Zero is a result of watching. A case nobody watched has none.
        self.assertEqual(self.watch(lambda client: None, Port)["effects"], [])
        report = d.linux_report(self.dir, self.meta, {})
        self.assertEqual(report["effects"], [])
        rows = gap_rows(self.meta, RED_PROBES)
        rows[0]["effects"] = None
        d.write(self.dir / "gaps.json", dict(identity=self.meta, samples=rows, exit=0, collection=[]))
        report = d.linux_report(self.dir, self.meta, {})
        counts = {e["case"]: e["counts"] for e in report["effects"]}
        self.assertEqual((counts["g1"], counts["g4a"]), (None, dict(send=0, lookup=0)))
        self.assertEqual(report["matrix"][13]["status"], "error")

    def test_what_the_product_asks_is_seen_in_every_process(self):
        """The observer itself, on small stand-ins that call the outside with the expressions of the pinned product."""
        files = {"workers/tasks/publication/tasks.py": """
                class OutboxPublisher:
                    def __init__(self, publisher):
                        self.publisher = publisher

                    def _deliver(self, event):
                        try:
                            self.publisher.publish(event)
                        except TimeoutError:
                            pass
                        lookup_fn = getattr(self.publisher, "lookup", None)
                        if lookup_fn(event["event_id"]) == "confirmed_not_sent":
                            self.publisher.publish(event)
                """, "workers/tasks/legendflow_delivery/tasks.py": """
                class OutboxPublisher:
                    def __init__(self, publisher):
                        self.publisher = publisher

                    def _deliver(self, event):
                        if self.publisher.publish(event) != "accepted":
                            self.publisher.lookup(event["event_id"])
                """, "modules/legendflow_delivery/service.py": """
                class LegendflowDeliveryService:
                    def __init__(self, channel_send):
                        self.channel_send = channel_send

                    def _lookup(self, key):
                        return self.channel_send.lookup("legendflow", key)

                    def process_job(self, key):
                        self.channel_send.send("legendflow", "to", key, "digest")
                        return self._lookup(key)
                """, "tests/test_x.py": """
                import json, multiprocessing, os, sys
                from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
                from pathlib import Path
                from types import SimpleNamespace
                from unittest.mock import Mock
                import run_delivery as d
                from modules.legendflow_delivery.service import LegendflowDeliveryService as Delivery
                from workers.tasks.legendflow_delivery.tasks import OutboxPublisher as Status
                from workers.tasks.publication.tasks import OutboxPublisher as Publication

                class Port:
                    def send(self, channel, destination, idempotency_key, digest):
                        return SimpleNamespace(outcome="accepted", idempotency_key="other")

                    def lookup(self, channel, idempotency_key):
                        return SimpleNamespace(outcome="unknown", idempotency_key=idempotency_key)

                class Bus:
                    def publish(self, envelope):
                        raise TimeoutError

                    def lookup(self, event_id):
                        return "confirmed_not_sent"

                def in_a_child():
                    Delivery(Port()).process_job("child")

                def test_x():
                    Publication(Bus()).__class__  # nothing is asked yet
                    try:
                        Publication(Bus())._deliver({"event_id": "raises"})
                    except TimeoutError:
                        pass
                    Publication(Mock(**{"publish.return_value": "accepted", "lookup.return_value": "x"}))._deliver({"event_id": "mock"})
                    wrapped = Port()
                    wrapped.send, wrapped.lookup = Mock(wraps=wrapped.send), lambda *args: Port.lookup(wrapped, *args)
                    with ThreadPoolExecutor(1) as pool:
                        pool.submit(Delivery(wrapped).process_job, "thread").result()
                    Status(SimpleNamespace(publish=lambda envelope: "no", lookup=print))._deliver({"event_id": "status"})
                    # What a test does to its own fake is not what the product asks.
                    Port().send("legendflow", "to", "own", "digest")
                    wrapped.lookup("legendflow", "own")
                    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
                        pool.submit(in_a_child).result()

                if __name__ == "__main__":
                    sys.modules["test_x"] = sys.modules["__main__"]
                    directory = Path(os.environ["TRAFFIC"])
                    os.environ.pop("PYTEST_CURRENT_TEST", None)
                    d.watch_child()
                    os.environ["PYTEST_CURRENT_TEST"] = "tests/test_x.py::test_x (call)"
                    test_x()
                    rows = {f"tests/test_x.py::{name}": {} for name in ("test_x", "test_y")}
                    d.merge_traffic(directory, rows)
                    print("ROWS" + json.dumps(rows))
                """}
        for name, text in files.items():
            path = self.dir / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(text), encoding="utf8")
            # Whole packages, or an installed product would come first.
            for parent in list(path.relative_to(self.dir).parents)[:-1]:
                (self.dir / parent / "__init__.py").touch()
        for name in ("child", "traffic"):
            (self.dir / name).mkdir()
        (self.dir / "child/sitecustomize.py").write_text(d.CHILD, encoding="utf8")
        paths = os.pathsep.join(map(str, [d.HERE, self.dir, self.dir / "tests", self.dir / "child"]))
        done = subprocess.run([sys.executable, "-B", self.dir / "tests/test_x.py"], capture_output=True, text=True,
                              env=dict(os.environ, PYTHONPATH=paths, TRAFFIC=str(self.dir / "traffic")))
        self.assertEqual(done.returncode, 0, done.stderr)
        rows = json.loads(done.stdout.partition("ROWS")[2])
        seen, silent = rows.values()
        self.assertEqual(silent, dict(traffic=[], children=dict(spawned=0, watched=0)))
        calls = [(c["port"], c["op"], c["key"], c["answer"], c["thread"], c["process"]) for c in seen["traffic"]]
        self.assertEqual(calls, [
            ("M08", "publish", "raises", None, "test", 0), ("M08", "lookup", "raises", "confirmed_not_sent", "test", 0),
            ("M08", "republish", "raises", None, "test", 0), ("M08", "publish", "mock", "accepted", "test", 0),
            ("M08", "lookup", "mock", "x", "test", 0), ("M09", "send", "thread", "accepted for another key", "other", 0),
            ("M09", "lookup", "thread", "unknown", "other", 0), ("M09-status", "publish", "status", "no", "test", 0),
            # A question to something without Python code is still counted, though neither its key nor its answer is known.
            ("M09-status", "lookup", None, None, "test", 0),
            ("M09", "send", "child", "accepted for another key", "test", 1), ("M09", "lookup", "child", "unknown", "test", 1)])
        self.assertEqual({c["at"].partition(":")[0] for c in seen["traffic"]}, {"test_x", "in_a_child"})
        self.assertEqual({c["phase"] for c in seen["traffic"]}, {"call"})
        self.assertEqual(seen["children"], dict(spawned=1, watched=1))

    def test_recovery_traffic_of_every_test_is_needed(self):
        """Missing, additional, misdirected and blind sends in the PostgreSQL and recovery tests, not only in B-N01 and G18."""
        jobs = linux_round(self.dir, self.meta)
        rows = {name: d.read(self.dir / (name + ".json"))["samples"] for name in ("M08", "M09")}
        recovery = "test_ux5_postgres_recovery.py::"
        takeover = recovery + "test_pg16_outbox_takeover_and_timeout_lookup_first_and_confirmed_resend"
        restart = "test_ux5_persistent_composition.py::test_http_lookup_timeout_allows_same_command_after_restart"
        crash = "test_ux5_persistent_composition.py::test_send_raises_timeout_preserves_lookup_only_recovery"
        process = recovery + "test_unknown_outcome_after_restart_looks_up_the_original_record_before_resending"

        def first(row, op):
            return next(i for i, c in enumerate(row["traffic"]) if c["op"] == op)

        def again(op, like, answer="accepted"):
            return lambda r: r["traffic"].append(dict(r["traffic"][first(r, like)], op=op, answer=answer))
        cases = [("M08", takeover, change, reason) for change, reason in [
            (lambda r: r.update(traffic=None), "not observed"), (lambda r: r.update(traffic=[]), "expected"),
            (lambda r: r["traffic"].pop(first(r, "publish")), "expected"), (lambda r: r["traffic"].pop(), "expected"),
            (again("publish", "publish"), "published twice"), (again("republish", "publish"), "without a confirmation"),
            (lambda r: r["traffic"].insert(first(r, "republish"), r["traffic"].pop(first(r, "republish") - 1)), "without a confirmation"),
            (lambda r: r["traffic"][first(r, "republish") - 1].update(answer="not_found"), "without a confirmation"),
            (lambda r: r["traffic"][first(r, "republish")].update(key=r["traffic"][0]["key"]), "without a confirmation"),
            (lambda r: r["traffic"][first(r, "lookup")].update(key=uid(99)), "expected"), (again("lookup", "lookup"), "expected"),
            (lambda r: r["traffic"][0].update(port="M09-status"), "expected"), (lambda r: r["traffic"][0].update(key=None), "traffic"),
            (lambda r: r["traffic"][0].update(op="send"), "traffic"), (lambda r: r["traffic"][0].update(thread="other"), "expected"),
            (lambda r: r.update(pg=False), "another test")]]
        for node in (restart, crash, process):
            cases += [("M09", node, change, reason) for change, reason in [
                (lambda r: r.update(traffic=None), "not observed"), (again("send", "send"), "sent again without a refusal"),
                (lambda r: r["traffic"].pop(), "expected"), (again("lookup", "lookup"), "expected"),
                (lambda r: r["traffic"][-1].update(key=r["traffic"][-1]["key"].replace("legendflow", "email")), "expected"),
                (lambda r: r["traffic"][-1].update(answer="unknown"), "expected")]]
        # Two processes, of which one was never watched.
        cases += [("M09", process, change, reason) for change, reason in [
            (lambda r: r["children"].update(watched=r["children"]["spawned"] - 1), "process not observed"),
            (lambda r: r.update(children=dict(spawned=0, watched=0)), "traffic"), (lambda r: r.update(children=None), "not observed")]]
        # A test that asks nothing is a recorded zero, and not the same as one that nobody watched.
        silent = recovery + "test_pg16_restored_attempt_without_phase_cannot_send[retry-1]"
        silent = silent if any(silent in r["node"] for r in rows["M08"]) else "test_a.py::test_3"
        cases += [("M08", silent, lambda r: r.update(traffic=None), "not observed"),
                  ("M08", silent, lambda r: r["traffic"].append(dict(port="M08", op="publish", key=uid(1), answer="accepted", phase="call",
                                                                     at="x:1", process=0, thread="test")), "expected")]
        for name, node, change, reason in cases:
            good = next(r for r in rows[name] if r["node"].endswith(node))
            self.assertIsNone(d.step_problem(good), node)
            self.assertIn(reason, d.step_problem(changed(good, change)))
        # All the way: the row, the exit code and the report, in which None and 0 stay apart.
        node = next(r["node"] for r in rows["M08"] if r["node"].endswith(takeover))
        for change, unobserved in [(lambda r: r.update(traffic=None), 1), (again("publish", "publish"), 0)]:
            save(self.dir, self.meta, jobs, "M08", [changed(r, change) if r["node"] == node else r for r in rows["M08"]])
            seal(self.dir, self.meta, jobs)
            code, out, err = self.judge()
            self.assertEqual(code, 1, err)
            self.assertIn(f"| M08:pg:{node} | error |", out)
            report = d.read(self.dir / "receipt.json")["report"]["traffic"]
            self.assertEqual([report["groups"][g]["unobserved"] for g in ("M08", "M08:pg", "M09")], [unobserved] * 2 + [0])
            shown = next(r for r in report["rows"] if r["node"] == node)
            self.assertEqual((shown["counts"] is None, shown["stages"] is None), (unobserved == 1,) * 2)

    def test_the_table_of_traffic_names_each_test_once(self):
        known = d.expected_traffic()
        watched = {r["node"] for r in gap_rows({}) + restore_rows({})}
        self.assertTrue(all(node.startswith((d.M08 + "/", d.M09 + "/")) or node in watched for node in known))
        # G4A alone sends nothing.
        self.assertEqual({d.case_of(node) for node in watched - known.keys()}, {"g4a"})
        # Only where workers compete, or a random ID picks the message, can there be more than one outcome.
        picked = {"test_job_taken_over_before_processing_does_not_stop_the_batch", "test_only_failed_notice_redriven_for_former_recipient",
                  "test_job_taken_over_during_the_send_keeps_the_new_holders_result"}
        self.assertEqual({re.split("::|\\[", node)[1] for node, t in known.items() if len(t.either) > 1} - d.RACES, picked)
        for name in ("M08", "M08:pg", "M09", "M09:pg"):
            asked = d.expected_sums(name)
            self.assertTrue(all(least <= most for least, most in asked))
        self.assertEqual(d.expected_sums("M08")[4:8], [(0, 0)] * 4)
        self.assertEqual(d.expected_sums("M09")[1:4], [(0, 0)] * 3)

    def test_requests_keep_only_named_fields(self):
        def example(client):
            url = SimpleNamespace(path="/api/v1/deliveries", query=b"state=failed&token=secret")
            client.send(SimpleNamespace(method="GET", url=url, headers={"authorization": "token", "if-match": '"4"'}))

        port = SimpleNamespace(send=lambda idempotency_key: None, lookup=lambda idempotency_key: None)
        request, = self.watch(example, port)["requests"]
        self.assertEqual((request["actor"], request["query"], request["version"]), ("sales", {"state": "failed"}, '"4"'))
        self.assertEqual({k: v for k, v in request["response"].items() if k != "digest"}, {"state": "x"})
        self.assertNotIn("secret", json.dumps(request))

    def test_what_the_assertions_read_is_kept(self):
        def brief(**body):
            return {k: v for k, v in d.brief(SimpleNamespace(content=json.dumps(body).encode())).items() if k != "digest"}
        row = dict(id="i", state="suppressed", version=2, allowed_actions=[], accepted_at=None, last_error_code="x", rendered_body="private",
                   receipts=[dict(state="read", raw="private")], adoption_note="private", audience=dict(kind="model", members=["private"]))
        kept = dict(id="i", state="suppressed", version=2, allowed_actions=[], accepted_at=None, last_error_code="x",
                    receipts=[dict(state="read")], adoption_note=True, audience=dict(kind="model"))
        self.assertEqual((brief(**row), brief(items=[row])), (kept, dict(items=[kept])))
        self.assertEqual(brief(download_url="signed", content_sha256="c", token="private", audience=None), dict(content_sha256="c"))

        def example(client):
            actions = ("one", "two")
            return actions
        port = SimpleNamespace(send=lambda idempotency_key: None, lookup=lambda idempotency_key: None)
        self.assertEqual(self.watch(example, port)["locals"], dict(actions=["one", "two"]))
        self.assertNotIn("locals", self.watch(lambda client: None, port))

    def test_every_step_of_every_case_is_needed(self):
        for good in uc_rows(self.meta) + gap_rows(self.meta) + restore_rows(self.meta):
            case = d.case_of(good["node"])
            self.assertIsNone(d.step_problem(good), case)
            steps = [r for r in good["requests"] if not r["path"].startswith(("/api/v1/seed/", "/api/v1/prepared"))]
            named = {"id", "version", "state", "code", "customer_id", "publication_id", "items"}
            changes = [lambda r: r.update(effects=None), lambda r: r.update(requests=None), lambda r: r.pop("node"),
                       lambda r: r["effects"].append(dict(op="send", key="z", line=1, seq=999, thread="other"))]
            if steps:
                changes.append(lambda r: r.update(requests=[]))
            for i in range(len(good["effects"])):
                changes += [lambda r, n=i: r["effects"].pop(n), lambda r, n=i: r["effects"].append(dict(r["effects"][n], seq=999))]
                changes += [lambda r, n=i, c=c: r["effects"][n].update(c) for c in (dict(key=""), dict(key="z"), dict(line=1))]
                changes += [lambda r, n=i, k=k, flip=flip: r["effects"][n].update({k: flip[r["effects"][n][k]]}) for k, flip in
                            [("op", dict(send="lookup", lookup="send")), ("thread", dict(test="other", other="test"))]]
            for request in steps:
                at = good["requests"].index(request)
                changes += [lambda r, at=at: r["requests"].pop(at)]
                changes += [lambda r, at=at, c=c: r["requests"][at].update(c) for c in
                            [dict(status=599), dict(actor="platform-admin"), dict(line=1), dict(path="/api/v1/deliveries/x")]]
                if request["query"]:
                    changes.append(lambda r, at=at: r["requests"][at].update(query={}))
                # Every command has its key. Those on a version name it, and each answer says whether it was a replay.
                changes += [lambda r, at=at, f=f: r["requests"][at].update({f: None}) for f in ("key", "version", "replay") if request[f]]
                if request["replay"]:
                    changes.append(lambda r, at=at: r["requests"][at].update(replay=dict(true="false", false="true")[r["requests"][at]["replay"]]))
                changes += [lambda r, at=at, f=f: r["requests"][at]["response"].pop(f) for f in named & request["response"].keys()]
                for n in range(len(request["response"].get("items", []))):
                    changes += [lambda r, at=at, n=n, f=f: r["requests"][at]["response"]["items"][n].update({f: "x"})
                                for f in named & request["response"]["items"][n].keys()]
            for change in changes:
                self.assertIsNotNone(d.step_problem(changed(good, change)), case)
            # The numbers themselves: a count of its own for everything, in the order in which it was written.
            events = good["requests"] + good["effects"]
            for one, other in zip(events, events[1:]):
                if one.get("path", "").startswith(("/api/v1/seed/", "/api/v1/prepared")) or other.get("path") == "/api/v1/prepared":
                    continue

                def swap(r, a=one["seq"], b=other["seq"]):
                    for e in r["requests"] + r["effects"]:
                        e["seq"] = {a: b, b: a}.get(e["seq"], e["seq"])
                self.assertIsNotNone(d.step_problem(changed(good, swap, renumber=False)), case)
            self.assertIsNotNone(d.step_problem(changed(good, lambda r: r["effects" if r["effects"] else "requests"][-1].update(seq=0), False)))
        # The filter itself: G2 asks for the seeded customer, G6 gets nothing but its publication.
        rows = {d.case_of(r["node"]): r for r in gap_rows(self.meta)}
        rows["g2"]["requests"][-1]["query"]["customer_id"] = uid(2)
        rows["g6"]["requests"][-1]["response"]["items"][0]["publication_id"] = uid(3)
        for case in ("g2", "g6"):
            self.assertIsNotNone(d.step_problem(rows[case]))

    def test_no_case_can_lose_all_its_keys_versions_or_replays(self):
        for good in uc_rows(self.meta) + gap_rows(self.meta):
            for field in ("key", "version", "replay"):
                if any(r[field] for r in good["requests"]):
                    self.assertIsNotNone(d.step_problem(changed(good, lambda r: [x.update({field: None}) for x in r["requests"]])),
                                         d.case_of(good["node"]) + " " + field)

    def run_of(self, row, source):
        """The reading of one watched row on its own. None when nothing in it contradicts the rest."""
        try:
            d.check_run(row, pinned(source))
        except (ValueError, KeyError) as exc:
            return str(exc)
        return None

    def watched(self, fixed=()):
        return [(r, source) for source, rows in [("test_uc08.py", uc_rows(self.meta)), ("test_gaps.py", gap_rows(self.meta, fixed)),
                                                 ("test_g18.py", restore_rows(self.meta))] for r in rows]

    def test_the_recorded_lines_are_those_of_one_run(self):
        """LINES comes from a hosted round, the reader derives the same from the source. No line can go, move or come from another branch."""
        for good, source in self.watched() + self.watched(RED_PROBES)[14:25]:
            case, lines = d.case_of(good["node"]), good["lines"]
            self.assertIsNone(self.run_of(good, source), case)
            for n in set(lines):
                # The lines of a message are those of a failure, however few of them came.
                if (case, n) not in [("g9", 213), ("g9", 214)]:
                    self.assertIsNotNone(self.run_of(dict(good, lines=[k for k in lines if k != n]), source), (case, n))
            for bad in [[], lines[:1], lines[1:], lines[::-1], lines * 2, lines + [lines[0]], lines + [5000]]:
                self.assertIsNotNone(self.run_of(dict(good, lines=bad), source), case)
            # Two neighbours in another order. Within one assertion, which pytest rewrites, any order may come.
            spans = [(n.lineno, n.end_lineno) for n in ast.walk(functions(source)[good["node"].rpartition("::")[2].partition("[")[0]])
                     if isinstance(n, ast.stmt) and not hasattr(n, "body")]
            for i, (one, two) in enumerate(zip(lines, lines[1:])):
                if not any(first <= one <= last and first <= two <= last for first, last in spans):
                    self.assertIsNotNone(self.run_of(dict(good, lines=lines[:i] + [two, one] + lines[i + 2:]), source), (case, one, two))

    def test_the_branch_belongs_to_the_variant(self):
        rows = {d.case_of(r["node"]): r for r in uc_rows(self.meta) + restore_rows(self.meta)}
        ae02 = [rows[f"A-E02[{v}]"] for v in ("consent_withdrawn", "profile_changed")]
        for one, other in [ae02, ae02[::-1]]:
            self.assertIn("missing steps", self.run_of(dict(one, lines=other["lines"]), "test_uc08.py"))
        variants = {v: rows[f"g18[{v}]"] for v in ("original", "unknown", "wrong_key", "wrong_reference")}
        for v, row in variants.items():
            for w, other in variants.items():
                # The two wrong answers take the same lines. What tells them apart is the answer itself, in TRAFFIC.
                same = v == w or {v, w} == {"wrong_key", "wrong_reference"}
                self.assertEqual(self.run_of(dict(row, lines=other["lines"]), "test_g18.py") is None, same, (v, w))
                if v != w:
                    self.assertIsNotNone(d.step_problem(dict(row, traffic=other["traffic"], effects=other["effects"], facts=other["facts"])))
        wrong = variants["wrong_reference"]
        for gone in ([67], range(66, 73), [71]):
            self.assertIn("missing steps", self.run_of(dict(wrong, lines=[n for n in wrong["lines"] if n not in gone]), "test_g18.py"))
        # An exchange is where its line is, and nowhere else.
        for row, source in [(ae02[1], "test_uc08.py"), (wrong, "test_g18.py")]:
            for change in [lambda r: r["requests" if r["requests"] else "effects"][-1].update(line=r["lines"][0]),
                           lambda r: r["effects"][0].update(line=5000)]:
                bad = changed(row, change)
                with patch.object(d, "step_problem", return_value=None):
                    self.assertIn("not in its place", self.run_of(bad, source))

    def test_a_probe_is_green_only_where_its_assertion_holds(self):
        """The fourth review: what explains a red probe is no reason for a green one."""
        red = {d.case_of(r["node"]): r for r in gap_rows(self.meta)}
        green = {d.case_of(r["node"]): r for r in gap_rows(self.meta, RED_PROBES)}
        for case in RED_PROBES:
            self.assertEqual((self.run_of(red[case], "test_gaps.py"), self.run_of(green[case], "test_gaps.py")), (None, None), case)
            self.assertEqual(([d.outcome(rows[case]) for rows in (red, green)], d.step_problem(green[case])), (["failed", "passed"], None))
            for lines in (red[case]["lines"], green[case]["lines"]):
                # The answers of the pinned product, called green. And the answers that would do, called red.
                forged = dict(red[case], phases=GREEN, errors=[], lines=lines)
                self.assertRegex(self.run_of(forged, "test_gaps.py"), "contradicts the assertion|missing steps|end of the test|order of the lines")
            forged = dict(green[case], phases=RED, errors=red[case]["errors"], lines=red[case]["lines"])
            self.assertRegex(self.run_of(forged, "test_gaps.py"), "bears the assertion|the known stop")

        def answer(case, line, **change):
            row = copy.deepcopy(green[case])
            next(r for r in row["requests"] if r["line"] == line).update(change)
            return self.run_of(row, "test_gaps.py")
        item = green["g2"]["requests"][-1]["response"]["items"][0]
        plain = {k: v for k, v in item.items() if "adoption" not in k}
        still = green["g4a"]["requests"][-1]["response"]["items"][0]
        for case, line, change in [
                ("g1", 42, dict(status=403, response=dict(code=DENIED))), ("g1", 42, dict(status=500, response=dict(code="x"))),
                ("g2", 50, dict(status=403, response=dict(code="forbidden"))), ("g2", 50, dict(response=dict(items=[plain]))),
                ("g2", 50, dict(response=dict(items=[]))), ("g2", 50, dict(response={})), ("g3", 61, dict(status=403, response=dict(code="forbidden"))),
                ("g4a", 76, dict(response=dict(items=[dict(still, allowed_actions=[])]))),
                ("g4a", 76, dict(response=dict(items=[{k: v for k, v in still.items() if k != "allowed_actions"}]))),
                ("g4a", 76, dict(response=dict(items=[dict(still, state="queued")]))), ("g4a", 76, dict(response=dict(items=[still, still]))),
                ("g8", 195, dict(response=dict(code="report_not_readable"))), ("g8", 195, dict(response={})),
                ("g9", 211, dict(status=403, response=dict(code=DENIED))), ("g9", 211, dict(status=403, response={}))]:
            self.assertIsNotNone(answer(case, line, **change), (case, change))
        # Another refusal than the one without a policy is an answer that G9 takes.
        self.assertIsNone(answer("g9", 211, status=403, response=dict(code="historical_policy", status=403)))
        self.assertIsNotNone(self.run_of({k: v for k, v in green["g4b"].items() if k != "locals"}, "test_gaps.py"))
        self.assertIsNotNone(self.run_of(dict(green["g4b"], locals=dict(actions=["redrive_delivery_event"])), "test_gaps.py"))

    def test_the_answers_bear_the_assertions_of_every_case(self):
        """Every field in KEPT is there because a pinned assertion asks for it."""
        for row in uc_rows(self.meta):
            case = d.case_of(row["node"])
            for line, fields in KEPT.get(case, {}).items():
                for own, field in [(k, f) for k, v in fields.items() for f in v] if any(k.startswith(":") for k in fields) else [(None, f) for f in fields]:
                    def lose(r, line=line, own=own, field=field):
                        answer = next(q["response"] for q in r["requests"] if q["line"] == line)
                        [part.pop(field) for part in answer.get("items", [answer]) if own is None or full(own) in part.values()]
                    # The times of the two readings of C-E01 are compared with each other, so either one is enough to notice.
                    found = self.run_of(changed(row, lose), "test_uc08.py")
                    self.assertIsNotNone(found, (case, line, own, field))
        row = next(r for r in uc_rows(self.meta) if "_b_e02_" in r["node"])
        for change in (dict(read_at="t"), dict(allowed_actions=["redrive_delivery_event"]), dict(delivered_at=None)):
            bad = changed(row, lambda r: next(q for q in r["requests"] if q["line"] == 732)["response"]["items"][0].update(change))
            self.assertIn("contradicts the assertion", self.run_of(bad, "test_uc08.py"))

    def red_row(self, part, line, message="x", inner=None):
        """A finished UC-08 row turned into one that stopped at an assertion of its own."""
        row = copy.deepcopy(next(r for r in uc_rows(self.meta) if part in r["node"]))
        file = d.COPIED["test_uc08.py"].rpartition("/")[2]
        row.update(broken(line, message, raised=f"{file}:{line}"), lines=row["lines"][:row["lines"].index(line) + 1])
        if inner:
            # The assertion lies in a helper of the test file, which the test called at its own line.
            row["errors"][0].update(line=inner, raised=f"{file}:{inner}")
        if "job" in row.get("facts", {}) and line < 570:
            del row["facts"]["job"]
        row["requests"] = [r for r in row["requests"] if r["line"] <= line]
        row["effects"] = [e for e in row["effects"] if e["line"] <= line]
        for n, event in enumerate(sorted(row["requests"] + row["effects"], key=lambda e: e["seq"])):
            event["seq"] = n
        row["traffic"] = row["traffic"][:len(row["effects"])]
        return row

    def test_a_stopped_test_has_done_what_lies_before(self):
        """Not observed, observed as nothing, and not reached are three things. Only the last one is no contradiction."""
        g1 = next(r for r in gap_rows(self.meta) if "_g1_" in r["node"])
        early = self.red_row("_b_n01_", 555)
        for row, source in [(g1, "test_gaps.py"), (early, "test_uc08.py")]:
            self.assertIsNone(self.run_of(row, source))
            self.assertIsNone(d.check_asked_before(row))
            for change in [dict(requests=[]), dict(requests=None), dict(effects=None), dict(requests=[], effects=[], traffic=[])]:
                self.assertIsNotNone(self.run_of({**row, **change}, source), change)
            silent = dict(row, effects=[], requests=[dict(r, seq=n) for n, r in enumerate(row["requests"])])
            self.assertRegex(self.run_of(silent, source), "before line .*step .*send")
            for change in (dict(traffic=[]), dict(traffic=None), dict(children=None)):
                with self.assertRaises(ValueError):
                    d.check_asked_before({**row, **change})
        # Nothing behind the stop is asked for, and nothing may have come from there.
        self.assertLess(max(e["line"] for e in early["requests"] + early["effects"]), 555)
        late = copy.deepcopy(next(r for r in uc_rows(self.meta) if "_b_n01_" in r["node"]))
        self.assertIsNotNone(self.run_of(dict(early, requests=late["requests"], effects=late["effects"]), "test_uc08.py"))
        for role in early["facts"]:
            self.assertIsNotNone(self.run_of(changed(early, lambda r: r["facts"].pop(role)), "test_uc08.py"))
        # A helper that gives up stops the test at the line that called it.
        self.assertIsNone(self.run_of(self.red_row("_a_n01_", 360, inner=225), "test_uc08.py"))
        # M08 and M09 keep no lines, but what they ask outside has its line too.
        node = next(n for n, t in d.expected_traffic().items() if n.endswith("test_outbox_worker_uses_lease_bounded_retry_and_no_duplicate_publish"))
        base = follow(dict(node=node, identity=self.meta, requests=None, effects=None, lines=[], pg=False, duration=0.1, phases=GREEN, errors=[]))
        for line, asked, known in [(200, 0, True), (223, 1, True), (223, 0, False), (230, 2, True), (230, 1, False)]:
            row = dict(base, **broken(line, "x"), traffic=base["traffic"][:asked])
            if known:
                self.assertIsNone(d.check_asked_before(row))
            else:
                with self.assertRaisesRegex(ValueError, "something was not asked"):
                    d.check_asked_before(row)

    def test_an_answer_is_about_the_version_that_was_asked_for(self):
        """The fifth review: a report of another version or round, a second content of one version, and a refusal that tells it."""
        rows = {d.case_of(r["node"]): r for r in uc_rows(self.meta)}
        at = lambda r, line: next(q for q in r["requests"] if q["line"] == line)["response"]
        guarded = dict(content_sha256=content("x"), report_version_id=uid(12), report_version_ids=[uid(12)], audit_access_id=uid(990), items=[], state="published")

        def refused(case, change, reason):
            row = changed(rows[case], change)
            self.assertRegex(self.run_of(row, "test_uc08.py") or d.step_problem(row) or "", reason, case)
        for given in ({}, dict(allowed_actions=[]), at(rows["A-N01"], 366)):
            refused("D-N01", lambda r: (at(r, 1075).clear(), at(r, 1075).update(given)), "asked for .* got")
        # Both readings with one other content agree with each other, but not with what M07 signed.
        refused("D-N01", lambda r: [at(r, n).update(content_sha256=content("x")) for n in (1074, 1075)], "elsewhere")
        refused("D-N01", lambda r: (r["contents"].update({uid(12): content("x")}), [at(r, n).update(content_sha256=content("x")) for n in (1074, 1075)]), "elsewhere")
        refused("A-N01", lambda r: r.pop("contents"), "content of the version not observed")
        refused("D-E02", lambda r: at(r, 1135).update(report_version_id=at(r, 1150)["report_version_id"]), "refused, but with")
        refused("D-E02", lambda r: at(r, 1143).update(content_sha256=at(r, 1150)["content_sha256"]), "refused, but with")
        for found in ([], None, [uid(99)], [uid(17), uid(18)]):
            refused("D-E02", lambda r: at(r, 1154)["items"][0].update(report_version_ids=found), "feed without its version|not of this test")
        seen = Counter()
        for case, row in rows.items():
            for n, q in enumerate(row["requests"]):
                answer = lambda r, n=n: r["requests"][n]["response"]
                if q["status"] >= 400:
                    seen["refusals"] += 1
                    for field, value in guarded.items():
                        refused(case, lambda r: answer(r).update({field: value}), "refused, but with|steps?|before line")
                    refused(case, lambda r: answer(r).update(status=200), "but its answer says|step ")
                elif d.ACCESS.fullmatch(q["path"]):
                    seen["accesses"] += 1
                    for change in (dict(report_version_id=uid(99)), dict(report_version_id=None), dict(content_sha256=content("x")), dict(content_sha256="c"),
                                   dict(content_sha256=None), dict(audit_access_id=None)):
                        refused(case, lambda r: answer(r).update(change), "got|elsewhere|without content or audit")
                elif q["path"].startswith("/api/v1/publications"):
                    for i in range(len(q["response"].get("items", [0]))):
                        seen["publications"] += 1
                        part = lambda r: answer(r)["items"][i] if "items" in answer(r) else answer(r)
                        refused(case, lambda r: part(r).update(report_version_id=uid(99)), "not of this test|elsewhere|replay")
                        refused(case, lambda r: part(r).pop("report_version_id"), "without its version|replay")
        self.assertEqual((seen["accesses"], min(seen.values()) > 10), (14, True), seen)
        # One audit entry is one access.
        refused("A-N01", lambda r: at(r, 366).update(audit_access_id=at(r, 365)["audit_access_id"]), "audited as another access")
        # What the test compares with is part of the record, and an answer that does not fit it is noticed.
        for case, line, change in [("A-E01", 399, dict(last_error_code="other")), ("A-E01", 399, dict(accepted_at="t")), ("B-N01", 642, dict(content_sha256="d" * 64)),
                                   ("B-E01", 710, dict(attempt_count=4)), ("C-N01", 848, dict(replaces_delivery_id=uid(1)))]:
            refused(case, lambda r: [i.update(change) for i in at(r, line)["items"]], "contradicts the assertion")
        for case, row in rows.items():
            for name in row.get("locals", {}):
                refused(case, lambda r: r["locals"].pop(name), name + " not observed|not of this test")
        # An assertion failure cannot excuse returning protected data in a refusal.
        denied = self.red_row("_d_e02_", 1135, inner=227)
        denied["requests"][-1]["response"].update(report_version_id=uid(17))
        self.assertIn("refused, but with", self.run_of(denied, "test_uc08.py"))

    def test_a_stopped_case_keeps_what_it_sent_before(self):
        """The fifth review: whole keys and originals, how often and in which order each was asked, the refusals and the replays."""
        early = self.red_row("_b_n01_", 555)
        self.assertEqual([sum(e["op"] == op for e in early["effects"]) for op in ("send", "lookup")], [7, 5])
        reading = lambda row: self.run_of(row, "test_uc08.py")

        def cut(row, keep):
            """Both tables keep the same questions, counted anew."""
            effects = [e for n, e in enumerate(row["effects"]) if keep(n, e)]
            row["traffic"] = [c for n, c in enumerate(row["traffic"]) if keep(n, row["effects"][n])]
            row["effects"] = effects
        self.assertIsNone(reading(early))
        first = {op: next(n for n, e in enumerate(early["effects"]) if e["op"] == op) for op in ("send", "lookup")}
        gone = {role: early["facts"][role][0] for role in early["facts"]}
        for change in [lambda r: cut(r, lambda n, e: e["key"] != gone["delivered"]), lambda r: cut(r, lambda n, e: n in first.values()),
                       lambda r: r["facts"].update({role: [] for role in r["facts"]}), lambda r: r["facts"].update(delivered=r["facts"]["unknown"]),
                       lambda r: r["facts"]["delivered"].pop(0), lambda r: r["facts"]["failed"].__setitem__(1, uid(99)), lambda r: cut(r, lambda n, e: n),
                       *[lambda r, n=n: cut(r, lambda k, e: k != n) for n in range(12)],
                       lambda r: [e.update(key=gone["failed"]) for e in r["effects"] if e["key"] == gone["delivered"]],
                       lambda r: r["effects"][first["send"]].update(key=gone["delivered"].replace("legendflow", "email")),
                       lambda r: r["effects"].append(dict(r["effects"][0], seq=r["effects"][-1]["seq"] + 0.5))]:
            self.assertRegex(reading(changed(early, change)) or "", "before line 555|originals of the test")
        # Later on: the refusals, the versions, the replay and what was sent again.
        late = self.red_row("_b_n01_", 643)
        self.assertIsNone(reading(late))
        for line, change in [(570, dict(status=200)), (571, dict(key="x")), (571, dict(version='"5"')), (583, dict(status=500)), (590, dict(version='"7"')),
                             (603, dict(actor="delivery-supervisor")), (627, dict(replay="false")), (627, dict(key="other"))]:
            self.assertIsNotNone(reading(changed(late, lambda r: next(q for q in r["requests"] if q["line"] == line).update(change))), (line, change))
        for n in range(len(late["effects"])):
            self.assertRegex(reading(changed(late, lambda r: cut(r, lambda k, e: k != n))) or "", "before line 643")
        self.assertIsNone(d.check_asked_before(late))
        # What the stop judges may differ, because that can be why it stopped: the list it compares, or the number of sends.
        other = changed(early, lambda r: next(q for q in r["requests"] if q["line"] == 554)["response"]["items"][0].update(state="accepted"))
        self.assertIsNone(reading(other))
        self.assertIsNotNone(reading(changed(early, lambda r: next(q for q in r["requests"] if q["line"] == 552)["response"]["items"][0].update(state="queued"))))
        counts = self.red_row("_b_n01_", 560)
        again = changed(counts, lambda r: (r["effects"].insert(1, dict(r["effects"][0], seq=r["effects"][0]["seq"] + 0.5)), r["traffic"].insert(1, dict(r["traffic"][0]))))
        self.assertIsNone(reading(again))
        self.assertIsNone(d.check_asked_before(again))
        self.assertRegex(reading(changed(counts, lambda r: r.update(effects=[]))), "nothing sent or looked up")
        # Within the loop that sends, each finished turn has asked for each original that was still open.
        row = copy.deepcopy(next(r for r in uc_rows(self.meta) if "_b_n01_" in r["node"]))
        at = [n for n, line in enumerate(row["lines"]) if line == 542][2]
        file = d.COPIED["test_uc08.py"].rpartition("/")[2]
        row.update(broken(542, "x", kind="OverflowError", raised=f"{file}:542"), lines=row["lines"][:at + 1])
        row["facts"].pop("job")
        turns, count = [], Counter()
        for e in row["effects"]:
            count[e["key"], e["op"]] += 1
            if e["line"] == 541 and count[e["key"], e["op"]] <= 3:
                turns.append(e)
        prefix = [call for event, call in zip(row["effects"], row["traffic"]) if event in turns]
        row.update(requests=[r for r in row["requests"] if r["line"] < 540], effects=turns)
        self.assertEqual(Counter(e["op"] for e in turns), dict(send=5, lookup=3))
        row = changed(row, lambda r: None)
        self.assertIsNotNone(reading(row))
        row["traffic"] = prefix
        self.assertIsNone(reading(row))
        for n in range(len(turns)):
            self.assertRegex(reading(changed(row, lambda r: r["effects"].pop(n))) or "", "after 3 turns")
        self.assertRegex(reading(changed(row, lambda r: r["effects"].append(dict(r["effects"][-1], seq=999)))) or "", "after 3 turns")

    def test_a_stopped_module_test_keeps_what_it_asked_before(self):
        """M08 and M09 tests have no lines, but for each original the questions before the stop, with their number and order."""
        def row(part, line):
            node = next(n for n in d.expected_traffic() if part in n)
            base = dict(node=node, identity=self.meta, requests=None, effects=None, lines=[], pg=False, duration=0.1, phases=GREEN, errors=[])
            return dict(follow(base), **broken(line, "x"))

        def noticed(r):
            try:
                d.check_asked_before(r)
            except ValueError as exc:
                return str(exc)
            return None
        for part, line, needed in [("test_uat_m09_009_", 260, 5), ("test_uat_m09_009_", 250, 0), ("[unknown]", 0, 0), ("test_rejected_retry_preserves", 690, 2),
                                   ("test_ambiguous_attempts_only_lookup_until_dead_letter[unknown]", 545, 6),
                                   ("test_ambiguous_attempts_only_lookup_until_dead_letter[unknown]", 544, 0),
                                   ("test_only_failed_member_is_sent_again_even_after_lost_response", 100, 12),
                                   ("test_only_failed_member_is_sent_again_even_after_lost_response", 130, 13),
                                   ("test_event_taken_over_before_publishing_is_left_to_its_new_holder[rival]", 470, 2),
                                   ("test_outbox_two_restored_repositories_share_one_claim", 855, 0)]:
            good = row(part, line)
            self.assertIsNone(noticed(good), part)
            lost = [n for n in range(len(good["traffic"])) if noticed(dict(good, traffic=good["traffic"][:n] + good["traffic"][n + 1:]))]
            self.assertEqual(len(lost), needed, (part, line))
        good = row("test_only_failed_member_is_sent_again_even_after_lost_response", 100)
        firsts = {}
        [firsts.setdefault((c["key"], c["op"]), c) for c in good["traffic"]]
        swapped = [dict(c, op=dict(send="lookup", lookup="send")[c["op"]]) if "timeout" == c["answer"] or c["answer"] == "unknown" else c for c in good["traffic"]]
        one = good["traffic"][0]["key"]
        for traffic in (list(firsts.values()), good["traffic"][::-1], swapped, [dict(c, key=one) for c in good["traffic"]], [dict(c, port="M08") for c in good["traffic"]]):
            self.assertIn("something was not asked", noticed(dict(good, traffic=traffic)))
        # More than that can be why it is red. More processes than the test has cannot.
        self.assertIsNone(noticed(dict(good, traffic=good["traffic"] + good["traffic"][:1])))
        for children in (dict(spawned=1, watched=1), dict(spawned=0, watched=1)):
            self.assertIn("processes", noticed(dict(good, children=children)))

    def test_the_loops_and_processes_are_those_of_the_source(self):
        """TURNS has every loop of a test in which something is asked, read again from the pinned files."""
        def source(node):
            file = node.partition("::")[0]
            if not file:
                return pinned("test_gaps.py")
            repo = d.HERE.parents[2] / "product"
            return subprocess.check_output(["git", "show", f"{d.PIN}:{file}"], cwd=repo if (repo / ".git").exists() else d.HERE.parents[1])
        source, loops = functools.cache(source), {}
        files = {node.partition("::")[0]: node for node in d.expected_traffic()}
        trees = {file: {n.name: n for n in ast.parse(source(node)).body if isinstance(n, ast.FunctionDef)} for file, node in files.items()}
        for node, known in d.expected_traffic().items():
            file, _, name = node.partition("::")
            name = name.partition("[")[0]
            for place in {int(found[2]) for lines in known.either for line in lines for found in d.STEP.finditer(line.split(" ", 2)[2]) if found[2].isdigit()}:
                for loop in ast.walk(trees[file][name]):
                    if isinstance(loop, (ast.For, ast.While)) and loop.lineno <= place <= loop.end_lineno:
                        loops[name] = (loop.lineno, loop.end_lineno)
        self.assertEqual(loops, d.TURNS)

    def test_the_red_round_of_the_pinned_product(self):
        """The control of the fourth review: the known red rows are trusted, and no edit of them turns green or goes unnoticed."""
        jobs = linux_round(self.dir, self.meta, fixed=())
        code, out, err = self.judge()
        self.assertEqual((code, err), (1, ""))
        for case in RED_PROBES:
            line, _, _, category, owner, _ = d.PROBES[case.upper()]
            self.assertRegex(out, rf"\| {case.upper()} \| failed \| test_gaps.py:{line} .*\| {category} \| {owner} \|")
        good = {name: d.read(self.dir / (name + ".json"))["samples"] for name in ("M08", "M09", "gaps", "restore")}
        texts = {p.name: p.read_bytes() for p in self.dir.iterdir()}

        def rows(name, *changes):
            found = copy.deepcopy(good[name])
            for part, change in changes:
                [change(r) for r in found if part in r["node"]]
            save(self.dir, self.meta, jobs, name, found)

        def turned(r):
            r.update(phases=GREEN, errors=[])

        def printed_green(name="gaps", clean=False):
            """Only the printed progress and the codes say green, as in the first example of the review."""
            data = d.read(self.dir / "gaps.json")
            for r in data["samples"]:
                r["phases"]["call"] = "passed"
                r["errors"] = [] if clean else r["errors"]
            d.write(self.dir / "gaps.json", dict(data, exit=0))
            jobs["gaps"]["exit"] = 0
            text = (self.dir / "gaps.log").read_text(encoding="utf8").partition("\n")[2].replace(" FAILED [", " PASSED [")
            log(self.dir, self.meta, "gaps", text)

        def drop(name, part, *fields):
            return lambda: rows(name, (part, lambda r: [r.pop(f) for f in fields]))

        def nothing(*fields):
            return lambda: rows("gaps", ("_g1_", lambda r: r.update({f: [] for f in fields})))

        def codes(name, value, *changes):
            def change():
                rows(name, *changes)
                data = d.read(self.dir / (name + ".json"))
                d.write(self.dir / (name + ".json"), dict(data, exit=value))
                jobs[name]["exit"] = value
            return change
        own = dict(phase="call", type="AssertionError", own=True, line=642, stop=642, raised="x.py:642", message="x")
        foreign = ("_b_n01_", lambda r: r.update(identity={**self.meta, "run": "7"}))
        for change, reason in [
                (printed_green, "errors of other phases"), (lambda: printed_green(clean=True), "gaps: log ends with 6 failed, 5 passed"),
                (lambda: rows("gaps", *[(f"_{c}_", turned) for c in RED_PROBES]), "contradicts the assertion"),
                *[(lambda c=c: rows("gaps", (f"_{c}_", turned)), "contradicts the assertion|missing steps|end of the test") for c in RED_PROBES],
                (nothing("requests", "effects", "traffic"), "before line 43: step 33 member-b POST"), (nothing("effects", "traffic"), "before line 43: step 40 send"),
                (nothing("traffic"), "traffic differs from the effects"),
                (lambda: rows("gaps", ("_g1_", lambda r: r["requests"][-1]["response"].update(code="other"))), "bears|known stop"),
                (lambda: rows("M09", ("_b_n01_", lambda r: r["errors"].append(own))), "errors of other phases|log has|log lists"),
                (drop("M08", "test_a.py::test_1", "duration"), "duration"), (codes("M09", None, foreign), "stopped without a reason"),
                (codes("M08", None), "stopped without a reason"), (codes("M09", 0, foreign), "another round"),
                (lambda: jobs["M09"].update(exit=None), "stopped without a reason")]:
            for name, text in texts.items():
                (self.dir / name).write_bytes(text)
            jobs = copy.deepcopy(d.read(self.dir / "receipt.json")["jobs"])
            change()
            seal(self.dir, self.meta, jobs)
            code, _, err = self.judge()
            self.assertEqual(code, 2, reason)
            self.assertRegex(err, reason)
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as shown:
                self.assertEqual(d.main("record", self.meta["tool"], self.meta["run"], self.meta["attempt"], self.dir), 2)
            self.assertEqual(shown.getvalue(), "")

    def test_a_receipt_says_what_it_is(self):
        linux_round(self.dir, self.meta)
        good = d.read(self.dir / "receipt.json")
        for change in (dict(source="real"), dict(missing=[]), dict(missing=good["missing"][1:]), dict(acceptance="passed"), dict(source=None),
                       dict(source="real", missing=[])):
            d.write(self.dir / "receipt.json", {**good, **change})
            self.assertIn("receipt claims", self.judge()[2])
        d.write(self.dir / "receipt.json", {k: v for k, v in good.items() if k != "missing"})
        self.assertIn("receipt claims", self.judge()[2])
        d.write(self.dir / "receipt.json", good)
        self.assertEqual(self.judge()[0], 0)

    def test_a_stopped_group_is_no_group_with_a_file(self):
        """Without a file nothing ran to its end. Its log says why, and then there is nothing to read."""
        jobs = linux_round(self.dir, self.meta)
        texts = {p.name: p.read_bytes() for p in self.dir.iterdir()}
        body = (self.dir / "M09.log").read_text(encoding="utf8").partition("\n")[2]
        whole = tap(DOM)
        for name, text, file, trusted in [
                ("M09", body[:900] + "Command '['python']' timed out after 3300 seconds", False, True), ("M09", "[Errno 2] No such file: 'x'", False, True),
                ("M09", body[:900], False, False), ("M09", body + "Command '['python']' timed out after 3300 seconds", True, False),
                ("dom", whole[:2000] + "\nCommand '['node']' timed out after 900 seconds", False, True), ("dom", whole, False, False),
                ("dom", whole[:2000].replace("ok 3 ", "ok 4 ") + "\nCommand '['node']' timed out after 900 seconds", False, False),
                ("dom", whole.replace("ok 3 ", "ok 4 ") + "\nCommand '['node']' timed out after 900 seconds", False, False)]:
            for each, content in texts.items():
                (self.dir / each).write_bytes(content)
            jobs = copy.deepcopy(d.read(self.dir / "receipt.json")["jobs"])
            jobs[name]["exit"] = None
            log(self.dir, self.meta, name, text)
            if name == "M09" and not file:
                (self.dir / "M09.json").unlink()
            seal(self.dir, self.meta, jobs)
            code, out, err = self.judge()
            self.assertEqual(code, 1 if trusted else 2, (name, text[-80:], err))
            self.assertEqual(f"| {name} | not_run |" in out, trusted)

    def test_a_whole_log_has_its_results_and_ended_as_they_say(self):
        """The fifth review: a log that says how all went beside a missing file, and an exit code that no end of the log bears."""
        jobs = linux_round(self.dir, self.meta, fixed=())
        texts = {p.name: p.read_bytes() for p in self.dir.iterdir()}
        body = lambda name: texts[name + ".log"].decode().partition("\n")[2]
        cut = body("M09")[:900]

        def code(name, value, text=None, gone=False):
            def change():
                jobs[name]["exit"] = value
                path = self.dir / (name + ".json")
                if gone:
                    path.unlink()
                elif path.exists():
                    d.write(path, dict(d.read(path), exit=value))
                if text is not None:
                    log(self.dir, self.meta, name, text)
            return change

        def file(name, text=None):
            return lambda: (self.dir / name).unlink() if text is None else (self.dir / name).write_text(text, encoding="utf8")
        step = lambda **found: json.dumps(dict(identity={**self.meta, **found}, step="build")) + "\nadded\nbuild ended\n"
        late = "\nCommand '['node']' timed out after 900 seconds"
        for change, reason in [
                *[(code("M09", value, gone=True), "M09: results missing") for value in (2, 3, 4, 5, -9, 137, 1, 0)],
                (code("M09", None, body("M09") + late, gone=True), "M09: results missing"),
                (code("gaps", 2, body("gaps").replace("6 failed, 5 passed", "11 passed")), "gaps: ended with 2, but its log does not say so"),
                *[(code("gaps", value), f"gaps: ended with {value}, but its log does not say so") for value in (2, 3, 4, 5, 7, -9)],
                (code("gaps", 2, body("gaps").replace("6 failed, 5 passed", "11 passed") + "!!! KeyboardInterrupt !!!\n"), "gaps: log ends with 11 passed"),
                (code("gaps", 2, "!!! KeyboardInterrupt !!!\n" + body("gaps").rpartition("\n===")[0]), "gaps: log has no end"),
                *[(code("dom", value), "dom: exit code") for value in (1, 2, -9)], (code("dom", None, body("dom") + late), "dom: exit code"),
                (code("dom", 1, body("dom")[:900]), "dom: TAP plan"), (code("dom", None, body("dom")[:900]), "dom: stopped without a reason"),
                *[(code("pg16", value), "pg16: exit code|groups") for value in (1, 2)], (code("pg16", None), "groups"),
                (code("pg16", 0, body("pg16") + "another line\n"), "pg16: another version"),
                *[(file(name), name + ": missing") for name in ("build.log", "linux-install.log")],
                *[(file(name, ""), name + ": log of another round") for name in ("build.log", "linux-install.log")],
                *[(file("build.log", step(**found)), "build.log: log of another round") for found in (dict(run="98"), dict(attempt="1"), dict(lane="chrome"))],
                (file("build.log", step().replace("build ended\n", "")), "build.log: this step did not end"),
                (file("linux-install.log", step()), "linux-install.log: log of another round"), (file("notes.txt", "x"), "files of no job: ..notes.txt"),
                (file("browser.json", "{}"), "files of no job")]:
            for path in self.dir.iterdir():
                path.unlink()
            for name, content_ in texts.items():
                (self.dir / name).write_bytes(content_)
            jobs = copy.deepcopy(d.read(self.dir / "receipt.json")["jobs"])
            change()
            seal(self.dir, self.meta, jobs)
            found, _, err = self.judge()
            self.assertEqual(found, 2, reason)
            self.assertRegex(err, reason)
        # What did not come to its end says so, and then it is a red row and no contradiction.
        rows = d.read(self.dir / "gaps.json")
        for change, row in [
                (code("M09", -9, cut, gone=True), "UX5-UC-08-A-N01 | not_run"), (code("M09", None, "[Errno 2] No such file or directory: 'python'", gone=True), "M09 | not_run"),
                (code("M09", None, cut + late, gone=True), "M09 | not_run"), (code("M09", 4, "ERROR: usage: x\n", gone=True), "UX5-UC-08-A-N01 | not_run"),
                (code("M09", 3, cut + "\nINTERNALERROR> KeyError\n\n=== no tests ran in 0.13s ===\n", gone=True), "UX5-UC-08-A-N01 | not_run"),
                (code("dom", -9, body("dom")[:900]), "dom | error"), (code("dom", None, body("dom")[:900] + late), "dom | not_run")]:
            for path in self.dir.iterdir():
                path.unlink()
            for name, content_ in texts.items():
                (self.dir / name).write_bytes(content_)
            jobs = copy.deepcopy(d.read(self.dir / "receipt.json")["jobs"])
            change()
            seal(self.dir, self.meta, jobs)
            found, out, err = self.judge()
            self.assertEqual((found, err), (1, ""), row)
            self.assertIn(f"| linux | {row} |", out)
            with self.assertRaises(ValueError):
                block = d.record(self.dir, self.meta)
                d.read_record("linux", block.split()[3], block)
        # An interrupted round names what it had done until then.
        done = [dict(r) for r in rows["samples"][:3]] + [dict(r, phases=dict(setup="passed"), errors=[]) for r in rows["samples"][3:4]] + [
            dict(r, phases={}, errors=[]) for r in rows["samples"][4:]]
        text = printed(done[:3]).replace("=== 3 failed", "!!! KeyboardInterrupt !!!\n=== 3 failed")
        self.assertIsNone(d.check_log("gaps", text, done, 2))
        for old, new in [("3 failed", "4 failed"), ("!!! KeyboardInterrupt !!!", ""), (" FAILED [", " PASSED [")]:
            with self.assertRaises(ValueError):
                d.check_log("gaps", text.replace(old, new), done, 2)
        self.assertIsNone(d.check_log("restore", INTERRUPTED, [], 2, [dict(type="ImportError")]))
        with self.assertRaises(ValueError):
            d.check_log("restore", INTERRUPTED, [], 2)

    def test_the_first_line_of_a_step_binds_it(self):
        d.write(self.dir / "preflight.json", self.meta)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch.object(d.Path, "resolve", lambda path: self.dir):
            self.assertEqual(d.main("bind", "build"), 0)
        self.assertEqual(json.loads(out.getvalue()), dict(identity=self.meta, step="build"))
        workflow = (d.HERE.parents[1] / ".github/workflows/ux5-delivery-windows.yml").read_text(encoding="utf8")
        for step in ("linux-install", "build"):
            block = workflow.split(f"run_delivery.py bind {step}\n")[1].split(f"tee evidence/{step}.log")[0]
            self.assertTrue(block.split("} 2>&1")[0].rstrip().endswith(f'echo "{step} ended"'), step)

    def test_phases_errors_and_durations_belong_together(self):
        good = dict(node="n", phases=GREEN, errors=[], duration=0.1)
        error = broken(1, "x")["errors"][0]
        cut = dict(node="n", phases=dict(setup="passed"), errors=[])
        for row, ended, fine in [
                (good, True, True), (dict(good, **broken(1, "x")), True, True), ({k: v for k, v in good.items() if k != "duration"}, True, False),
                (dict(good, duration=None), True, False), (dict(good, duration=-1), True, False), (dict(good, duration=True), True, False),
                (dict(good, errors=[error]), True, False), (dict(good, phases=RED), True, False),
                (dict(good, **broken(1, "x"), duration=None), True, False), (dict(good, phases=dict(RED, call="xfailed")), True, False),
                (dict(good, phases=RED, errors=[error, error]), True, False), (dict(good, phases=RED, errors=[dict(error, phase="setup")]), True, False),
                (dict(node="n", **broken(1, "x", phase="setup")), True, True), (dict(good, **broken(1, "x", phase="setup")), True, False),
                (cut, True, False), (cut, False, True), (dict(cut, phases={}), False, True), (dict(cut, phases=dict(call="passed")), False, False),
                (dict(good, phases=dict(call="passed", setup="passed", teardown="passed")), True, False)]:
            if fine:
                self.assertIsNone(d.check_phases(row, ended))
            else:
                with self.assertRaises(ValueError, msg=row):
                    d.check_phases(row, ended)

    def test_the_log_has_to_end_as_its_rows_do(self):
        rows = gap_rows(self.meta)
        rows[4].update(broken(None, "no fixture", kind="KeyError", raised="conftest.py:3", phase="setup"))
        rows[5].update(phases=dict(setup="skipped", teardown="passed"))
        text = printed(rows)
        self.assertIsNone(d.check_log("gaps", text, rows, 1))
        end = text.splitlines()[-1]
        self.assertIn("6 failed, 3 passed, 1 skipped, 1 error", end)
        for old, new in [(end, ""), (end, end + "\n" + end), ("6 failed", "5 failed"), ("1 skipped, ", ""), ("1 error", "2 errors"), ("=== FAILURES ===", ""),
                         ("=== ERRORS ===", ""), (f"FAILED {rows[0]['node']} - ", f"FAILED {rows[1]['node']} - "),
                         (f"FAILED {rows[0]['node']} - AssertionError: (403, '{DENIED}')", f"FAILED {rows[0]['node']} - AssertionError: (200, None)"),
                         ("=== short test summary info ===", ""), ("test_gaps.py:43: in", "test_gaps.py:44: in"),
                         (f"{rows[0]['node']} FAILED [", f"{rows[0]['node']} PASSED [")]:
            self.assertIn(old, text)
            with self.assertRaises(ValueError, msg=old):
                d.check_log("gaps", text.replace(old, new), rows, 1)

    def test_recovery_order_versions_and_replay(self):
        good = next(r for r in uc_rows(self.meta) if "_b_n01_" in r["node"])
        self.assertIsNone(d.step_problem(good))
        at = {(r["line"]): i for i, r in enumerate(good["requests"])}
        delivered, unknown, failed = (good["facts"][role][0] for role in ("delivered", "unknown", "failed"))
        sends = {key: [i for i, e in enumerate(good["effects"]) if (e["op"], e["key"]) == ("send", key)] for key in (delivered, unknown, failed)}
        self.assertEqual([len(found) for found in sends.values()], [1, 1, 6])
        last = sends[failed][-1]
        self.assertEqual((good["effects"][last]["line"], [e["thread"] for e in good["effects"] if e["line"] in (590, 603)]), (634, ["other"] * 2))

        def request(line, **change):
            return lambda r: r["requests"][at[line]].update(change)

        def exchange(field, *places):
            def change(r):
                one, other = (functools.reduce(lambda v, k: v[k], place, r) for place in places)
                one[field], other[field] = other[field], one[field]
            return change

        def item(line, n):
            return ("requests", at[line], "response", "items", n)

        def commands(change):
            return lambda r: [change(x) for x in r["requests"] if x["path"].endswith(("/reconciliation", "/redrive"))]
        for change in [
                commands(lambda x: x.update(version='"999"')), commands(lambda x: x.update(key="one")),
                lambda r: r["requests"].pop(at[570]), request(570, status=200),
                request(571, status=202), request(590, version='"5"'), request(603, version='"6"'), request(603, version=None),
                request(603, key=good["requests"][at[590]]["key"]), request(624, version='"2"'), request(627, version='"999"'),
                request(627, key="other"), request(627, replay="false"), request(624, replay="true"),
                request(627, response=dict(state="accepted", id="x")), request(627, response=dict(state="accepted", digest="x")),
                request(590, response=dict(state="unknown", id=uid(5), version=6)),
                request(590, response=dict(state="unknown", id=uid(7), version=7)),
                request(590, path=f"/api/v1/deliveries/{uid(3)}/reconciliation"), request(624, path=f"/api/v1/dead-letters/{uid(5)}/redrive"),
                # The failed one waits for its redrive while the delivered one is sent again, and the other mixtures of keys.
                exchange("key", ("effects", sends[delivered][0]), ("effects", last)),
                exchange("key", ("effects", sends[unknown][0]), ("effects", last)),
                lambda r: r["effects"][last].update(key=delivered), lambda r: r["effects"][last].update(key=unknown),
                lambda r: r["effects"].append(dict(r["effects"][last], seq=r["requests"][at[627]]["seq"] - 0.5, line=627)),
                # The states of two originals, at each reading of the list.
                *[exchange("state", item(line, a), item(line, b)) for line in (552, 554, 642) for a, b in [(0, 1), (0, 2)]],
                exchange("state", item(554, 1), item(554, 2)), exchange("id", item(642, 0), item(642, 1)),
                exchange("version", item(642, 0), item(642, 1)), exchange("customer_id", item(642, 0), item(642, 2)),
                lambda r: r["requests"][at[642]]["response"]["items"].pop(),
                lambda r: r["requests"][at[642]]["response"]["items"][1].update(id=uid(99)),
                # The lookup comes before the answer that rests on it.
                exchange("seq", ("effects", last - 1), ("requests", at[603])), exchange("seq", ("effects", last), ("requests", at[624])),
                *[lambda r, role=role: r["facts"].pop(role) for role in good["facts"]], lambda r: r.pop("facts"),
                lambda r: r["facts"].update(original=r["facts"]["unknown"]), lambda r: r["facts"].clear(),
                lambda r: r["facts"].update(delivered=r["facts"]["failed"], failed=r["facts"]["delivered"])]:
            self.assertIsNotNone(d.step_problem(changed(good, change)))

    def test_every_key_version_and_owner_is_compared_whole(self):
        """The third review: a key that differs only behind its IDs, a bare version, and an answer about another member."""
        good = next(r for r in uc_rows(self.meta) if "_b_n01_" in r["node"])
        at = {r["line"]: i for i, r in enumerate(good["requests"])}
        listed = good["requests"][at[554]]["response"]["items"]
        delivered, failed = (next(i for i in listed if i["id"] == good["facts"][role][1]) for role in ("delivered", "failed"))

        def email(key):
            self.assertTrue(key.endswith(":legendflow"))
            return key.removesuffix("legendflow") + "email"

        def key_of(role):
            return lambda r: r["facts"][role].__setitem__(0, email(r["facts"][role][0]))
        cases = [(good, key_of(role), role + " :") for role in ("delivered", "unknown", "failed")]
        cases += [(row, key_of("original"), "original :") for row in restore_rows(self.meta)]
        # In every place where the key goes out, also on the threads of the two reconciliations.
        for row in [good, *restore_rows(self.meta)]:
            cases += [(row, lambda r, n=n: r["effects"][n].update(key=email(r["effects"][n]["key"])), "step|replay") for n in range(len(row["effects"]))]
        self.assertEqual([e["thread"] for e in good["effects"] if e["line"] in (590, 603)], ["other"] * 2)
        # Every command on a version, whether accepted, refused or a replay.
        versioned = [r["line"] for r in good["requests"] if r["version"]]
        self.assertEqual(versioned, [571, 583, 590, 603, 624, 627])
        for line in versioned:
            number = good["requests"][at[line]]["version"].strip('"')
            for value in (number, f"W/\"{number}\"", f"'{number}'", f"\"{number}", f"\"0{number}\"", f"\" {number}\"", "*", f"\"{number}\"\""):
                cases.append((good, lambda r, n=at[line], value=value: r["requests"][n].update(version=value), "step|replay"))
        for line in (590, 603):
            for change in (dict(customer_id=delivered["customer_id"]), dict(publication_id=failed["id"]), dict(id=failed["id"]),
                           dict(customer_id=failed["customer_id"]), dict(publication_id=delivered["customer_id"])):
                cases.append((good, lambda r, n=at[line], change=change: r["requests"][n]["response"].update(change), "step|replay"))
            cases += [(good, lambda r, n=at[line], f=f: r["requests"][n]["response"].pop(f), "step|replay") for f in ("customer_id", "publication_id")]
        cases += [(good, lambda r, n=at[line]: r["requests"][n]["response"].update(code="other"), "step|replay") for line in (570, 571, 583)]
        cases += [(good, lambda r, n=at[line]: r["requests"][n]["response"].update(state="unknown"), "step|replay") for line in (571, 624, 627)]
        for row, change, reason in cases:
            self.assertIsNone(d.step_problem(row))
            self.assertRegex(d.step_problem(changed(row, change)), reason)
        jobs = linux_round(self.dir, self.meta)
        for name, part, change, case in [("M09", "_b_n01_", key_of("unknown"), "B-N01"), ("restore", "[wrong_key]", key_of("original"), "G18"),
                                         ("M09", "_b_n01_", lambda r: r["requests"][at[603]].update(version="7"), "B-N01")]:
            rows = d.read(self.dir / (name + ".json"))["samples"]
            good_rows = copy.deepcopy(rows)
            change(next(r for r in rows if part in r["node"]))
            save(self.dir, self.meta, jobs, name, rows)
            seal(self.dir, self.meta, jobs)
            code, out, err = self.judge()
            if case in ("B-N01", "G18"):
                self.assertEqual(code, 2, err)
                self.assertNotIn("<!-- evidence", out)
            else:
                self.assertEqual(code, 1, err)
                self.assertRegex(out, rf"\| (UX5-UC-08-)?{case} \| error \|")
            save(self.dir, self.meta, jobs, name, good_rows)

    def test_the_originals_of_a_test_are_read_from_it(self):
        def member(n):
            return SimpleNamespace(id=f"id-{n}", provider_idempotency_key=f"key-{n}")
        names = dict(messages={n: member(n) for n in "abc"}, key_a="key-a", key_b="key-b", key_c="key-c")
        roles = dict(delivered=["key-a", "id-a"], unknown=["key-b", "id-b"], failed=["key-c", "id-c"])
        self.assertEqual(d.originals(names), roles)
        found = d.originals(dict(names, failed_job=SimpleNamespace(id="job")))
        self.assertEqual((found, list(found)), (dict(roles, job=["job"]), d.FACTS["B-N01"]))
        self.assertEqual(d.originals(dict(original=member("a"), key="key-a", ref="r")), dict(original=["key-a", "id-a"]))
        self.assertIsNone(d.originals(dict(key="key-a")))
        self.assertIsNone(d.originals(dict(original=member("a"))))

    def test_exception_members_and_redrive_originals(self):
        for row in uc_rows(self.meta):
            case = d.case_of(row["node"])
            if case not in ("A-E01", "B-E01", "B-E02", "B-N01"):
                continue
            self.assertIsNone(self.run_of(row, "test_uc08.py"))
            def reject(change):
                self.assertIsNotNone(self.run_of(changed(row, change), "test_uc08.py"), case)
            if case in ("A-E01", "B-E01"):
                def wrong(r):
                    key = r["effects"][0]["key"].split(":")[0] + ":" + uid(5000) + ":legendflow"
                    for e in r["effects"] + r["traffic"]:
                        if e["key"].startswith(key.split(":")[0]):
                            e["key"] = key
                reject(wrong)
            if case == "A-E01":
                reject(lambda r: r["locals"]["messages_before"][uid(5)].update(recipient_id=uid(4000)))
                continue
            for field in ("id", "message_id", "dead_letter_event_id"):
                reject(lambda r: r["dispatch"].update({field: uid(6000)}))
            if case != "B-E02":
                reject(lambda r: [q.update(expected_event_id=uid(6000)) for q in r["requests"] if q["path"].endswith("/redrive")])
            if case == "B-N01":
                for field in ("event_id", "receipt_id"):
                    reject(lambda r: [q["response"].pop(field) for q in r["requests"] if q["line"] in (624, 627)])
                reject(lambda r: r["requests"][-1]["response"]["items"][1].update(provider_message_ref="other"))

    def test_member_identity_and_attempts_at_every_reading(self):
        full = next(r for r in uc_rows(self.meta) if "_b_n01_" in r["node"])
        for row in (full, self.red_row("_b_n01_", 555), self.red_row("_b_n01_", 643)):
            self.assertIsNone(self.run_of(row, "test_uc08.py"))
            for member, other in (("member_a", "member_c"), ("member_b", "member_a"), ("member_c", "member_b")):
                def exchange(r):
                    local = r["locals"]
                    one, two = (local["messages"][local[m]["customer_id"]] for m in (member, other))
                    one["provider_idempotency_key"], two["provider_idempotency_key"] = two["provider_idempotency_key"], one["provider_idempotency_key"]
                self.assertIsNotNone(self.run_of(changed(row, exchange), "test_uc08.py"))
            for request in row["requests"]:
                if request["line"] not in (552, 554, 590, 603, 642):
                    continue
                body = request["response"]
                for item in body.get("items", [body]):
                    for field, wrong in (("attempt_count", 999), ("allowed_actions", ["redrive_delivery_event"])):
                        value = item.pop(field)
                        self.assertIsNotNone(self.run_of(row, "test_uc08.py"))
                        item[field] = wrong
                        self.assertIsNotNone(self.run_of(row, "test_uc08.py"))
                        item[field] = value

    def test_receipts_and_refusals_even_at_a_failed_assertion(self):
        for row, source in self.watched():
            for request in row["requests"]:
                body = request["response"]
                if request["status"] == 403:
                    for key in ("download_url", "report_version_id", "audit_access_id", "content_sha256"):
                        body[key] = uid(99)
                        self.assertIsNotNone(self.run_of(row, source))
                        del body[key]
                if request["path"].endswith("/webhooks/message-receipts"):
                    for obj, key in ((body, "receipt_id"), (body, "event_id"), (request["receipt"], "delivery_id")):
                        value = obj.pop(key)
                        self.assertIsNotNone(self.run_of(row, source))
                        obj[key] = value
                for item in body.get("items", []):
                    for receipt in item.get("receipts", []):
                        value = receipt["id"]
                        receipt["id"] = uid(999)
                        self.assertIsNotNone(self.run_of(row, source))
                        receipt["id"] = value
        # modules/{publication,legendflow_delivery}/http.py add these fields to the platform error.
        problem = dict(type="https://problems.example.invalid/m09/forbidden", title="Forbidden", status=403,
                       detail="denied", code="forbidden", correlation_id=uid(7), retryable=False,
                       instance="urn:longhao:correlation:" + uid(7), field_errors=[], current_version=None)
        req = SimpleNamespace(url=SimpleNamespace(path="/api/v1/deliveries"))
        def project(**extra):
            return d.brief(SimpleNamespace(status_code=403, content=json.dumps({**problem, **extra}).encode(), request=req))
        self.assertEqual(set(project()), {"status", "code", "digest"})
        for extra in (dict(field_errors=[{"report_version_id": uid(1)}]), dict(current_version=7), dict(instance=uid(99))):
            self.assertTrue(project(**extra)["protected"])
        for extra in (dict(download_url="private"), dict(detail=uid(99)), dict(nested=dict(content_sha256="private"))):
            response = SimpleNamespace(status_code=403, content=json.dumps(dict(extra, status=403, code="denied")).encode(),
                                       request=SimpleNamespace(url=SimpleNamespace(path=f"/api/v1/member/reports/{uid(99)}/access")))
            self.assertTrue(d.brief(response)["protected"])
            self.assertNotIn("private", json.dumps(d.brief(response)))

    def test_restore_identity_and_actual_reply(self):
        for row in restore_rows(self.meta):
            self.assertIsNone(self.run_of(row, "test_g18.py"))
            for name in ("original", "restored"):
                for index in range(3):
                    self.assertIsNotNone(self.run_of(changed(row, lambda r: r["recovery"][name].__setitem__(index, uid(88))), "test_g18.py"))
            for n in range(len(row["traffic"])):
                self.assertIsNotNone(self.run_of(changed(row, lambda r: r["traffic"][n].update(reply=[None, None] if n == 0 else ["x", "y"])), "test_g18.py"))

    def test_restore_looks_up_before_it_sends(self):
        rows = restore_rows(self.meta)
        self.assertEqual([[(e["line"], e["op"]) for e in r["effects"]] for r in rows],
                         [[(45, "send"), (62, "lookup")]] + [[(45, "send"), (62, "lookup"), (71, "lookup")]] * 3)

        def swap(field):
            def change(r):
                first, second = r["effects"][:2]
                first[field], second[field] = second[field], first[field]
            return change
        for good in rows:
            self.assertIsNone(d.step_problem(good))
            for change in [lambda r: r["effects"].reverse(), swap("seq"), swap("op"), swap("line"), lambda r: r["effects"].pop(),
                           lambda r: r["effects"][1].update(key="b"), lambda r: [e.update(key="b") for e in r["effects"]],
                           lambda r: r["effects"][1].update(seq=0), lambda r: r["effects"].append(dict(r["effects"][0], seq=9)),
                           lambda r: r["requests"].append(dict(seq=9)), lambda r: r.pop("facts"),
                           *[lambda r, n=n, value=value: r["facts"]["original"].__setitem__(n, value) for n in (0, 1) for value in (None, "", "x")],
                           lambda r: r["effects"][1].update(thread=None)]:
                self.assertIsNotNone(d.step_problem(changed(good, change, renumber=False)))

    def test_swapped_originals_keep_the_round_from_passing(self):
        jobs = linux_round(self.dir, self.meta)
        good = {name: d.read(self.dir / (name + ".json"))["samples"] for name in ("M09", "restore")}

        def row(rows, part):
            return next(r for r in rows if part in r["node"])

        def keys(rows):
            effects = row(rows, "_b_n01_")["effects"]
            effects[0]["key"], effects[-1]["key"] = effects[-1]["key"], effects[0]["key"]

        def states(rows):
            first, second = row(rows, "_b_n01_")["requests"][-1]["response"]["items"][:2]
            first["state"], second["state"] = second["state"], first["state"]

        def bare(part):
            return lambda rows: [r.update(version=None, key=None, replay=None) for r in row(rows, part)["requests"]]

        def order(rows):
            first, second = row(rows, "[original]")["effects"]
            first["seq"], second["seq"] = second["seq"], first["seq"]
        for name, change, case in [("M09", keys, "B-N01"), ("M09", states, "B-N01"), ("M09", bare("_b_e01_"), "B-E01"),
                                   ("M09", bare("_c_n01_"), "C-N01"), ("restore", order, "G18")]:
            rows = copy.deepcopy(good[name])
            change(rows)
            save(self.dir, self.meta, jobs, name, rows)
            seal(self.dir, self.meta, jobs)
            code, out, err = self.judge()
            if case in ("B-N01", "G18"):
                self.assertEqual(code, 2, err)
                self.assertNotIn("<!-- evidence", out)
            else:
                self.assertEqual(code, 1, err)
                self.assertRegex(out, rf"\| (UX5-UC-08-)?{case} \| error \|")
            save(self.dir, self.meta, jobs, name, good[name])

    def test_probes_are_listed_at_the_cases_they_check(self):
        gaps = {case: gaps for case, (_, _, gaps) in d.COVERAGE.items()}
        self.assertEqual((gaps["A-E02"], gaps["B-E01"], gaps["B-N01"]), ([], ["g4b", "g4c"], ["g3", "g4c", "g18"]))
        self.assertEqual({g for listed in gaps.values() for g in listed}, {*d.GAPS, "g18"})
        states = {state for listed, _, _ in d.COVERAGE.values() for state in listed}
        self.assertEqual(len(states), 8)
        self.assertTrue(states <= {name.partition("-")[2] for name in d.BROWSER})

    def test_browser_rows_are_those_of_the_collector(self):
        code = "import(process.argv[1]).then(m => console.log(JSON.stringify(m.names.map(n => [n, m.specs[n].missing?.owner ?? null]))))"
        out = subprocess.check_output(["node", "-e", code, (d.HERE / "delivery.mjs").as_uri()], text=True, encoding="utf8")
        self.assertEqual(json.loads(out), [[name, d.NO_ENTRY.get(name)] for name in d.BROWSER])

    def test_pinned_sources(self):
        for name, digest in d.SOURCES.items():
            self.assertEqual(hashlib.sha256(pinned(name)).hexdigest(), digest)
            compile(pinned(name), name, "exec")
        # These names are in the pinned sources. The others are compared in the hosted round.
        for group, rows in [("gaps", gap_rows({})), ("restore", restore_rows({}))]:
            self.assertEqual((len(rows), d.digest_of(r["node"] for r in rows)), PINNED[group])
        for group, names in TAPS.items():
            self.assertEqual((len(names), d.digest_of(names)), PINNED[group])
        self.assertEqual({k: v[0] for k, v in PINNED.items()}, {k: v[0] for k, v in d.FIXED.items()})

    def test_only_an_assertion_in_the_test_counts_as_failed(self):
        self.assertEqual(d.outcome(broken(43, "x")), "failed")
        self.assertEqual(d.outcome(broken(43, "DID NOT RAISE <class 'ValueError'>", kind="Failed")), "failed")
        for row in [broken(43, "x", kind="KeyError"), broken(43, "x", phase="setup"), dict(phases=RED),
                    dict(phases=RED, errors=[]), broken(43, "NOT RUN", kind="Failed"),
                    broken(43, "x", raised="synthetic_seed.py:9", own=False)]:
            self.assertEqual(d.outcome(row), "error")
        row = gap_rows(self.meta)[0]
        row.update(broken(43, "x", kind="KeyError"))
        self.assertEqual(d.matrix([row])[13]["status"], "error")

    def test_exception_position_is_recorded(self):
        def helper():
            raise RuntimeError("boom")

        try:
            helper()
        except RuntimeError as exc:
            frames, tb = [], exc.__traceback__
            while tb:
                frames.append(SimpleNamespace(path=tb.tb_frame.f_code.co_filename, lineno=tb.tb_lineno - 1))
                tb = tb.tb_next
            frames.append(SimpleNamespace(path="/elsewhere/seed.py", lineno=8))
            call = SimpleNamespace(excinfo=SimpleNamespace(typename="RuntimeError", value=exc, traceback=frames))
        d.samples["n"] = dict(errors=[])
        self.addCleanup(d.samples.clear)
        self.addCleanup(d.collection.clear)
        d.pytest_exception_interact(SimpleNamespace(nodeid="n", path=__file__), call, SimpleNamespace(when="call"))
        d.pytest_exception_interact(SimpleNamespace(nodeid="other"), call, SimpleNamespace())
        error, = d.samples["n"]["errors"]
        self.assertEqual((error["phase"], error["type"], error["raised"], error["line"], error["own"], error["stop"]),
                         ("call", "RuntimeError", "seed.py:9", frames[-2].lineno + 1, False, frames[0].lineno + 1))
        # The last line of this file is in the helper, the first one in the test.
        self.assertNotEqual(error["line"], error["stop"])
        # Mock.assert_called_once and pytest.raises stop in their own files for a claim of the test.
        for path, own in [("/usr/lib/python3.12/unittest/mock.py", True), ("/site-packages/_pytest/raises.py", True),
                          (__file__, True), ("/product/qa/mock.py", False)]:
            frames[-1].path = path
            d.pytest_exception_interact(SimpleNamespace(nodeid="n", path=__file__), call, SimpleNamespace(when="call"))
            self.assertEqual(d.samples["n"]["errors"][-1]["own"], own, path)
        self.assertEqual(d.collection[0]["phase"], "collect")

    def test_probe_attribution_needs_the_exact_signature(self):
        lines = pinned("test_gaps.py").decode().splitlines()
        rows = {d.case_of(r["node"]).upper(): r for r in gap_rows(self.meta)}
        for name, (line, text, status, category, owner, reason) in d.PROBES.items():
            self.assertTrue(lines[line - 1].strip().startswith("assert "), name)
            node = rows[name]["node"]
            good = dict(rows[name], **broken(line, text))
            row = dict(id=name, status="failed", nodes=[node])
            self.assertEqual(good["requests"][-1]["status"], status)
            self.assertEqual(d.probe_item(row, [good])["category"], category)
            self.assertTrue(owner and reason)
            for bad in [broken(line + 1, text), broken(line, "other"), broken(line, text, raised="synthetic_seed.py:9"),
                        broken(line, ""), dict(broken(line, text), requests=[]),
                        dict(broken(line, text), requests=good["requests"][:-1] + [dict(good["requests"][-1], status=500)]),
                        broken(line, text, kind="KeyError"), broken(line, text, phase="setup")]:
                bad = {**good, **bad}
                red = d.probe_item(dict(row, status=d.outcome(bad)), [bad])
                self.assertEqual((red["category"], red["result"] == "passed"), (d.UNKNOWN, False))
        self.assertEqual(d.probe_item(dict(id="G1", status="not_run", nodes=[]), [])["category"], d.UNKNOWN)

    def test_ui_attribution_needs_facts_of_the_same_round(self):
        def facts(content=1122, left=0, **change):
            return [dict(name=n, complete=c, errors=[], client=1122, content=1391 if n == "long" else content,
                         left=269 if n == "long" else left, reason=c, query=c, **change)
                    for c in (False, True) for n in d.SAMPLES]

        def tap(name, line, error, kind="TimeoutError"):
            above, below = stop("delivery" if name == "delivery" else "delivery-monitor-layout", line, error, kind)
            entry, = d.tap_items("x", f"{above}not ok 1 - {name}\n{below}1..1\n")
            return entry

        scroll, find = "page.waitForFunction: Timeout 1ms", "locator.waitFor: Timeout 1ms"
        title = "Edge 1440×900 {} keeps labels readable, scroll local"
        script = tap("delivery", 64, "test failed", "AssertionError")
        short, long = tap(title.format("short"), 124, scroll), tap(title.format("long"), 161, find)
        self.assertEqual([script["result"], script["at"], short["result"], long["at"]],
                         ["failed", "delivery.mjs:64", "error", "delivery-monitor-layout.mjs:161"])
        for entry in [script, short, long]:
            self.assertEqual(d.attribute(entry, facts())["category"], d.MISSING)
            for bad in [[], facts()[:7], facts() + facts()[:1], facts()[:7] + facts()[:1],
                        [dict(f, errors=["closed"]) for f in facts()]]:
                self.assertEqual(d.attribute(entry, bad)["category"], d.UNKNOWN)
        self.assertEqual(d.attribute(short, facts(content=1200))["category"], d.PRODUCT)
        self.assertEqual(d.attribute(short, facts(content=1200, left=40))["category"], d.UNKNOWN)
        inert = [dict(f, reason=False, query=False) for f in facts()]
        for entry in [script, long]:
            self.assertEqual(d.attribute(entry, inert)["category"], d.UNKNOWN)
        # Each test rests on its own sample. That of the layout says nothing about delivery.mjs.
        other = [dict(f, reason=True, query=True) if f["name"] == "delivery.mjs" else f for f in facts()]
        self.assertEqual((d.attribute(script, other)["category"], d.attribute(long, other)["category"]), (d.UNKNOWN, d.MISSING))
        self.assertIn("actor_id", d.attribute(script, facts())["reason"])
        self.assertNotIn("actor_id", d.attribute(long, facts())["reason"])
        for entry in [tap("delivery", 71, "test failed", "AssertionError"), tap(title.format("short"), 120, scroll),
                      tap(title.format("other"), 124, scroll), tap(title.format("long"), 161, find, "TypeError")]:
            self.assertEqual(d.attribute(entry, facts())["category"], d.UNKNOWN)
            self.assertNotEqual(d.attribute(entry, facts())["result"], "passed")

    def test_red_group_without_a_red_row_is_listed(self):
        jobs = dict(gaps=dict(exit=2), M09=dict(exit=None), dom=dict(exit=0))
        rows = d.job_items(self.dir, jobs, [d.item("G18", "failed")])[1:]
        self.assertEqual([(r["id"], r["result"], r["category"]) for r in rows],
                         [("gaps", "error", d.UNKNOWN), ("M09", "not_run", d.TOOL)])
        self.assertEqual(len(d.job_items(self.dir, jobs, [d.item("G1", "failed")])), 2)

    def judge(self, lanes=("linux",)):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = d.judge(lambda lane: self.dir, [{**self.meta, "lane": lane} for lane in lanes])
        return code, out.getvalue(), err.getvalue()

    def test_whole_round_green_red_and_untrusted(self):
        jobs = linux_round(self.dir, self.meta)
        self.assertEqual(self.judge()[0], 0)
        self.assertEqual(self.judge(["linux", "chrome"])[0], 2)

        # Every red row is listed, not only the first group that stops.
        rows = d.read(self.dir / "gaps.json")["samples"]
        for i in (0, 9):
            rows[i] = gap_rows(self.meta)[i]
        rows[4].update(broken(97, "boom", kind="KeyError"), lines=rows[4]["lines"][:rows[4]["lines"].index(97) + 1])
        del rows[4]["locals"]["actions"]
        save(self.dir, self.meta, jobs, "gaps", rows)
        rows = d.read(self.dir / "restore.json")["samples"]
        good = copy.deepcopy(rows)
        rows[1]["effects"].append(dict(rows[1]["effects"][0]))
        save(self.dir, self.meta, jobs, "restore", rows)
        seal(self.dir, self.meta, jobs)
        self.assertEqual(self.judge()[0], 2)
        rows = good
        save(self.dir, self.meta, jobs, "restore", rows)
        seal(self.dir, self.meta, jobs)
        code, out, err = self.judge()
        self.assertEqual(code, 1, err)
        for text in ["| G1 | failed | test_gaps.py:43 (test line 43, call) |", d.PRODUCT, d.MISSING,
                     "| G4B | error |", d.UNKNOWN, "| G18 | passed |"]:
            self.assertIn(text, out)
        self.assertIn("| G8 | failed |", out)
        self.assertEqual(err, "")

        # A receipt may not hide or relabel a red row, and a stopped collector is never trusted.
        receipt = d.read(self.dir / "receipt.json")
        at = next(i for i, row in enumerate(receipt["report"]["items"]) if row["id"] == "G1")
        for change in [lambda r: r["report"]["items"].pop(at), lambda r: r["report"]["items"][at].update(result="passed"),
                       lambda r: r["report"]["items"][at].update(category=d.TOOL), lambda r: r.update(error="stopped")]:
            changed = json.loads(json.dumps(receipt))
            change(changed)
            d.write(self.dir / "receipt.json", changed)
            self.assertEqual(self.judge()[0], 2)

    def test_each_row_belongs_to_this_round(self):
        """Every change is sealed again, so only the content of the originals can object."""
        jobs = linux_round(self.dir, self.meta)
        good = {name: d.read(self.dir / (name + ".json"))["samples"] for name in ("M08", "M09", "gaps", "restore")}
        other = d.identity("a" * 40, "98", "2", "linux")

        def index(name, part):
            return next(i for i, r in enumerate(good[name]) if part in r["node"])
        a_n01, b_n01, c_n01 = (index("M09", f"_{c}_n01_") for c in "abc")
        foreign = {"_a_n01_": a_n01, "_b_n01_": b_n01}
        cases = [("M09", lambda rows, at=at: rows[at].update(identity=other), "another round") for at in foreign.values()]
        cases += [
            ("M08", lambda rows: rows[7].pop("identity"), "another round"),
            ("M08", lambda rows: [r.update(pg=False) for r in rows[1:]], "M08:pg: other cases"),
            ("M08", lambda rows: rows[3].update(node=d.M08 + "/test_a.py::test_new"), "M08: other cases"),
            ("M09", lambda rows: rows[-1].update(pg=True), "M09:pg: other cases"),
            ("M09", lambda rows: rows.pop(), "M09: other cases"),
            ("gaps", lambda rows: rows[3].update(node="::test_g4a_other"), "gaps: other cases"),
            ("M09", lambda rows: rows[c_n01].update(lines=rows[c_n01]["lines"][:1]), "missing steps"),
            ("restore", lambda rows: rows[2].update(lines=[]), "missing steps")]
        for name, change, reason in cases:
            rows = copy.deepcopy(good[name])
            change(rows)
            save(self.dir, self.meta, jobs, name, rows)
            seal(self.dir, self.meta, jobs)
            code, _, err = self.judge()
            self.assertEqual(code, 2, reason)
            self.assertIn(reason, err)
            save(self.dir, self.meta, jobs, name, good[name])

        # C-N01 without its requests is no longer a passed case.
        rows = copy.deepcopy(good["M09"])
        rows[c_n01]["requests"] = []
        save(self.dir, self.meta, jobs, "M09", rows)
        seal(self.dir, self.meta, jobs)
        code, out, _ = self.judge()
        self.assertEqual(code, 1)
        self.assertIn("| UX5-UC-08-C-N01 | error |", out)
        save(self.dir, self.meta, jobs, "M09", good["M09"])

        # The printed results, the exit codes and the TAP rows have to agree with the rows.
        text = (self.dir / "M08.log").read_text(encoding="utf8")
        dom = tap(DOM)
        for name, body, reason in [
                ("M08", text.partition("\n")[2].replace("test_9 PASSED", "test_9 FAILED"), "log disagrees"),
                ("M08", text.partition("\n")[2].replace(d.M08 + "/test_a.py::test_9 PASSED [ 50%]\n", ""), "log disagrees"),
                ("dom", dom[dom.index("1.."):], "TAP plan"), ("dom", "ok 1 - dom case 0\n" * 59 + dom[dom.index("1.."):], "TAP rows"),
                ("dom", dom.replace("dom case 7\n", "dom case 8\n"), "other tests")]:
            log(self.dir, self.meta, name, body)
            seal(self.dir, self.meta, jobs)
            code, _, err = self.judge()
            self.assertEqual((code, reason in err), (2, True), (reason, err))
            log(self.dir, self.meta, name, dom if name == "dom" else text.partition("\n")[2])
        jobs["M08"]["exit"] = 1
        seal(self.dir, self.meta, jobs)
        self.assertIn("exit code", self.judge()[2])
        jobs["M08"]["exit"] = 0
        (self.dir / "test_uc08.py").write_bytes(b"changed")
        seal(self.dir, self.meta, jobs)
        self.assertIn("probe changed", self.judge()[2])
        (self.dir / "test_uc08.py").write_bytes(pinned("test_uc08.py"))
        seal(self.dir, self.meta, jobs)
        self.assertEqual(self.judge()[0], 0)

    def test_only_postgres_16_is_evidence(self):
        """Another server is no red row beside the others. Its M08 and M09 are those of another round."""
        jobs = linux_round(self.dir, self.meta)
        for version in ["postgres (PostgreSQL) 17.2\n", "postgres (PostgreSQL) 15.16.1\n", "PostgreSQL) 16.9\n", ""]:
            log(self.dir, self.meta, "pg16", version)
            seal(self.dir, self.meta, jobs)
            code, _, err = self.judge()
            self.assertEqual((code, err), (2, "linux: UNTRUSTED ValueError: pg16: another version\n"))

    def test_the_rows_alone_say_whether_a_lane_passed(self):
        """Whatever else ends a group red has a row of its own, so the exit code needs no second list."""
        green = linux_round(self.dir, self.meta)
        texts = {p.name: p.read_bytes() for p in self.dir.iterdir()}

        def collection():
            data = d.read(self.dir / "restore.json")
            data.update(exit=2, samples=[], collection=[dict(type="ImportError", message="x", raised="conftest.py:1")])
            jobs["restore"]["exit"] = 2
            d.write(self.dir / "restore.json", data)
            log(self.dir, self.meta, "restore", d.observation([]) + "\n" + INTERRUPTED)

        def killed():
            jobs["gaps"]["exit"] = -9
            (self.dir / "gaps.json").unlink()
            log(self.dir, self.meta, "gaps", (self.dir / "gaps.log").read_text(encoding="utf8").partition("\n")[2][:300])

        def pg():
            jobs["pg16"]["exit"] = None
            log(self.dir, self.meta, "pg16", "[Errno 2] No such file or directory: 'postgres'")
            for name in ("M08", "M09"):
                del jobs[name]
                for end in (".json", ".log"):
                    (self.dir / (name + end)).unlink()
        for change, rows in [(collection, ["restore:collect | error", "G18 | not_run"]), (killed, ["G1 | not_run", "G9 | not_run"]),
                             (pg, ["pg16 | not_run", "UX5-UC-08-A-E02 | not_run"])]:
            for name, text in texts.items():
                (self.dir / name).write_bytes(text)
            jobs = copy.deepcopy(green)
            change()
            seal(self.dir, self.meta, jobs)
            code, out, err = self.judge()
            self.assertEqual((code, err), (1, ""))
            for row in rows:
                self.assertIn(f"| linux | {row} |", out)
            self.assertIn("| collect 退出碼 | `1` |", d.record(self.dir, self.meta))
            with self.assertRaises(ValueError):
                block = d.record(self.dir, self.meta)
                d.read_record("linux", block.split()[3], block)

    def test_missing_group_and_early_stop(self):
        jobs = linux_round(self.dir, self.meta)
        for name in ["M08.json", "M08.log"]:
            (self.dir / name).unlink()
        del jobs["M08"]
        seal(self.dir, self.meta, jobs)
        # With PG16 the collector always starts M08. Only without it a round can lack both modules.
        code, _, err = self.judge()
        self.assertEqual((code, "UNTRUSTED ValueError: groups" in err), (2, True))
        jobs["pg16"]["exit"] = None
        jobs.pop("M09")
        log(self.dir, self.meta, "pg16", "postgres (PostgreSQL) 16.9\n" + d.ANOTHER_SERVER)
        seal(self.dir, self.meta, jobs)
        self.assertIn("M09: results without a job", self.judge()[2])
        for name in ["M09.json", "M09.log"]:
            (self.dir / name).unlink()
        seal(self.dir, self.meta, jobs)
        code, out, err = self.judge()
        self.assertEqual(code, 1, err)
        self.assertIn("| pg16 | not_run |", out)
        # A group that ended with 0 or 1 has written its rows.
        (self.dir / "gaps.json").unlink()
        seal(self.dir, self.meta, jobs)
        self.assertIn("gaps: results missing", self.judge()[2])

    def test_collector_failure_still_writes_a_receipt(self):
        d.write(self.dir / "preflight.json", self.meta)
        with patch.object(d, "checkout", return_value=self.meta), \
                patch.object(d, "run_groups", side_effect=RuntimeError("stopped")), self.assertRaises(RuntimeError):
            d.collect(self.dir, self.meta)
        receipt = d.read(self.dir / "receipt.json")
        self.assertIn("stopped", receipt["error"])
        self.assertIn("preflight.json", receipt["files"])
        self.assertEqual(self.judge()[0], 2)

    def collect(self, meta, **replaced):
        """The command of the workflow in this directory, with parts of the collector replaced."""
        env = dict(TOOL_SHA=meta["tool"], GITHUB_RUN_ID=meta["run"], GITHUB_RUN_ATTEMPT=meta["attempt"], LANE=meta["lane"],
                   GITHUB_STEP_SUMMARY=str(self.dir.parent / (self.dir.name + ".summary")))
        self.addCleanup(Path(env["GITHUB_STEP_SUMMARY"]).unlink, missing_ok=True)
        out, err = io.StringIO(), io.StringIO()
        with patch.dict(d.os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                patch.object(d.Path, "resolve", lambda path: self.dir if str(path) == "evidence" else path), \
                patch.multiple(d, **replaced):
            return d.main("collect"), out.getvalue()

    def test_a_stopped_collector_never_borrows_a_receipt(self):
        meta = self.meta
        linux_round(self.dir, meta)
        self.assertEqual(self.judge()[0], 0)
        before = {p.name: p.read_bytes() for p in self.dir.iterdir()}
        code, out = self.collect(meta, checkout=lambda meta: meta)
        self.assertEqual((code, "evidence linux" in out), (2, False))
        self.assertIn("reused output", d.read(self.dir / "collect-error.json")["error"])
        # The originals stay as they were, and offline the directory is not trusted either.
        self.assertEqual({name: (self.dir / name).read_bytes() for name in before}, before)
        self.assertEqual(self.judge()[0], 2)
        self.assertEqual(self.collect(meta, checkout=lambda meta: meta)[0], 2)
        self.assertTrue((self.dir / "collect-error-2.json").exists())

    def test_every_early_stop_is_kept(self):
        def dirty(meta):
            raise ValueError("dirty product")

        def lost(directory):
            raise OSError("disk")

        def cancelled(*args):
            raise KeyboardInterrupt
        same = dict(checkout=lambda meta: meta)
        for replaced, files, reason in [
                (dict(checkout=dirty), True, "dirty product"), (same, False, "preflight.json"),
                (dict(same, run_groups=cancelled), True, "KeyboardInterrupt"), (dict(checkout=dirty, inventory=lost), True, "disk"),
                (dict(environment=lambda: dirty(None)), False, "dirty product")]:
            for path in self.dir.iterdir():
                path.unlink()
            if files:
                d.write(self.dir / "preflight.json", self.meta)
            code, out = self.collect(self.meta, **replaced)
            self.assertEqual((code, "evidence linux" in out), (2, False), reason)
            self.assertIn(reason, d.read(self.dir / "collect-error.json")["error"])
            self.assertEqual(self.judge()[0], 2)

    def test_a_reader_that_stops_once_leaves_no_record(self):
        """The collector reads its originals once, so no second reading can cover for the first or contradict it."""
        meta = {**self.meta, "lane": "chrome"}
        kept = self.dir.parent / (self.dir.name + ".kept")
        kept.mkdir()
        self.addCleanup(shutil.rmtree, kept)
        jobs = windows_round(kept, meta)
        red = ended_with([dict(name=n, status="not_run") for n in d.NO_ENTRY], kept)
        good, stopped = SimpleNamespace(returncode=1, stdout=red, stderr=""), SimpleNamespace(returncode=2, stdout="", stderr="reader stopped")

        def replay(directory, _, running):
            for path in kept.iterdir():
                if path.name not in ("receipt.json", "preflight.json"):
                    shutil.copyfile(path, directory / path.name)
            running.update(sealed_jobs(directory, meta, jobs))
        for answers, expected in [([good], 1), ([stopped, good, good], 2), ([OSError("no node"), good, good], 2)]:
            for path in self.dir.iterdir():
                path.unlink()
            d.write(self.dir / "preflight.json", meta)
            with patch.object(d.subprocess, "run", side_effect=answers) as run:
                code, out = self.collect(meta, checkout=lambda meta: meta, run_groups=replay)
            summary = Path(str(self.dir) + ".summary")
            self.assertEqual((code, run.call_count), (expected, 1))
            self.assertEqual("<!-- evidence chrome" in out, expected == 1)
            self.assertEqual((self.dir / "collect-error.json").exists(), expected == 2)
            if expected == 2:
                self.assertIn("收證中斷", summary.read_text(encoding="utf8"))
                self.assertNotIn("<!-- evidence", summary.read_text(encoding="utf8"))
                with patch.object(d.subprocess, "run", return_value=good):
                    self.assertEqual(self.judge(["chrome"])[0], 2)
                continue
            # The control: a trusted round with red rows can be copied, and the copy says the same.
            block = re.search(r"<!-- evidence chrome (\w+) -->.*?<!-- /evidence chrome -->", out, re.S)
            self.assertEqual(d.read_record("chrome", block[1], block[0])["exit"], "1")
            summary.unlink()

    def test_the_browser_reader_must_name_its_red_rows(self):
        meta = {**self.meta, "lane": "chrome"}
        windows_round(self.dir, meta)
        red = ["S08.1-權益不符-檢查時點", "S08.2-修訂待簽", "S08.2-舊連結權益不足"]
        whole = json.loads(ended_with([dict(name=n, status="not_run") for n in red], self.dir))
        for code, out, trusted in [(1, whole, True), (1, "", False), (1, {}, False), (2, "", False), (0, whole, False), (1, dict(whole, red=red[:1]), False),
                                   (0, dict(whole, red=[]), False), (-9, whole, False), (1, dict(red=red), False), (1, dict(whole, more=1), False),
                                   (1, dict(whole, pictures="0" * 64), False), (1, dict(whole, pictures=None), False)]:
            out = json.dumps(out) if out or out == {} else ""
            with patch.object(d.subprocess, "run", return_value=SimpleNamespace(returncode=code, stdout=out, stderr="")):
                if trusted:
                    self.assertEqual([i["id"] for i in d.verify(self.dir, meta) if i["result"] == "not_run"], ["browser:" + n for n in red])
                else:
                    with self.assertRaisesRegex(ValueError, "browser evidence"):
                        d.verify(self.dir, meta)

    def test_pictures_are_judged_by_the_reader_itself(self):
        """Nothing replaced here: verify runs the reader on pictures the collector took of a page that repeats."""
        meta = {**self.meta, "lane": "chrome"}
        name = "a view that returns in a later phase"
        subprocess.run(["node", "--test", "--test-name-pattern=" + name, "test_delivery.mjs"], cwd=d.HERE, check=True,
                       stdout=subprocess.DEVNULL, env=dict(os.environ, ROUND=json.dumps(dict(dir=str(self.dir), identity=meta))))
        record = d.read(self.dir / "browser.json")

        def judge(data):
            windows_round(self.dir, meta, data)
            return self.judge(["chrome"])
        code, out, err = judge(record)
        self.assertEqual((code, "UNTRUSTED" in err), (1, False), err)
        self.assertEqual(re.findall(r"\| browser:(\S*) \| not_run \|", out), list(d.NO_ENTRY))
        ended = ended_with(record["rows"], self.dir)
        shots = record["rows"][0]["shots"]
        self.assertEqual([s.get("same") for s in shots], [None, shots[0]["file"], None])
        unmarked, copied = copy.deepcopy(record), copy.deepcopy(record)
        del unmarked["rows"][0]["shots"][1]["same"]
        copied["rows"][0]["shots"][2].update(digest=shots[0]["digest"], same=shots[0]["file"], taken=dict(shots[2]["taken"], digest=shots[0]["digest"]))
        self.assertIn("its earlier picture", judge(unmarked)[2])
        # The collector has to have ended by itself, with the list that the reader finds again.

        def end(body=ended, code=1, change=lambda data, jobs: None):
            data = copy.deepcopy(record)
            windows_round(self.dir, meta, data)
            jobs = d.read(self.dir / "receipt.json")["jobs"]
            jobs["browser"]["exit"] = code
            log(self.dir, meta, "browser", body)
            change(data, jobs)
            d.write(self.dir / "browser.json", data)
            d.write(self.dir / "receipt.json", dict(identity=meta, before=meta, after=meta, **d.CLAIMS, jobs=sealed_jobs(self.dir, meta, jobs),
                    report=d.windows_report(self.dir, meta, jobs), files=d.inventory(self.dir)))
            return self.judge(["chrome"])

        def lost(data, jobs):
            del jobs["browser"]
            data["rows"][0]["identity"]["run"] = "8"
            data["rows"][0]["shots"][0]["digest"] = "0" * 64
        self.assertEqual(end()[0], 1)
        self.assertEqual(end(ended + "\n")[0], 1)
        for change in (lambda data, jobs: data["samples"][0].update(client=data["samples"][0]["client"] - 1),
                       lambda data, jobs: data["rows"][0]["shots"][0].update(visible="changed")):
            self.assertEqual(end(change=change)[0], 2)
        # Whatever is written into the record later, the log still has the pictures that were taken.
        forged = copy.deepcopy(record)
        forged["rows"][0]["shots"][0].update(taken=dict(forged["rows"][0]["shots"][0]["taken"], digest="0" * 64))
        for body in [ended_with(forged["rows"], self.dir), ended.replace('"pictures"', '"album"'), json.dumps(dict(red=json.loads(ended)["red"])), "", '{"red":[]}', "Error: collector stopped", ended + "\nError: collector stopped", "Error: x\n" + ended, ended * 2,
                     ended.replace("修訂待簽", "撤回完成"), json.dumps(dict(red=list(d.NO_ENTRY)[:2])), '["red"]', "null"]:
            code, _, err = end(body)
            self.assertEqual((code, "browser evidence" in err), (2, True), body)
        for code in (0, 2, None, -9, 3221225477):
            self.assertEqual(end(code=code)[0], 2, code)
        for change in (lost, lambda data, jobs: jobs.pop("browser"), lambda data, jobs: jobs.pop("delivery")):
            self.assertIn("UNTRUSTED ValueError: groups", end(change=change)[2])
        for name in ("browser.json", "browser.log"):
            judge(record)
            (self.dir / name).unlink()
            receipt = d.read(self.dir / "receipt.json")
            d.write(self.dir / "receipt.json", dict(receipt, files=d.inventory(self.dir),
                    report=d.windows_report(self.dir, meta, receipt["jobs"])))
            self.assertEqual(self.judge(["chrome"])[0], 2, name)

        shutil.copyfile(self.dir / shots[0]["file"], self.dir / shots[2]["file"])
        code, out, err = judge(copied)
        self.assertEqual(code, 2)
        self.assertIn("UNTRUSTED ValueError: browser evidence", err)
        self.assertIn("list has no 交付", err)


def ended_with(rows, directory):
    """What delivery.mjs prints last: its red rows, and the digest over the origins of all pictures."""
    origins = [shot.get("taken") for r in rows for shot in r.get("shots", [])]
    pictures = hashlib.sha256(json.dumps(origins, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    return json.dumps(dict(red=[r["name"] for r in rows if r["status"] != "passed"], pictures=pictures,
                           record=hashlib.sha256((directory / "browser.json").read_bytes()).hexdigest()), ensure_ascii=False)


def windows_round(directory, meta, record=None):
    """The recorded shape of a red browser lane. Without a record its pictures are left to test_delivery.mjs."""
    rows = [dict(name=n, status="not_run", missing=dict(looked=["檢查時點"], owner=d.NO_ENTRY[n], reason="沒有入口")) if n in d.NO_ENTRY else dict(name=n, status="passed") for n in d.BROWSER]
    samples = [dict(name=n, complete=c, errors=[], client=1122, content=1391 if n == "long" else 1122,
                    left=40 if n == "long" else 0, reason=c, query=c) for c in (False, True) for n in d.SAMPLES]
    d.write(directory / "browser.json", record or dict(identity=meta, rows=rows, samples=samples))
    jobs = {g: dict(exit=1, command=[g]) for g in d.GROUPS[meta["lane"]]}
    log(directory, meta, "browser", ended_with((record or dict(rows=rows))["rows"], directory))
    for group, names in TAPS.items():
        if group in jobs:
            log(directory, meta, group, tap(names, dict(zip(names, STOPS[group]))))
    d.write(directory / "preflight.json", meta)
    steps_before(directory, meta)
    d.write(directory / "receipt.json", dict(identity=meta, before=meta, after=meta, **d.CLAIMS, jobs=sealed_jobs(directory, meta, jobs),
            report=d.windows_report(directory, meta, jobs), files=d.inventory(directory)))
    return jobs


class ReadmeOnly(unittest.TestCase):
    """The follow-up commit may skip only on an intact record of its own ancestor."""

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.base = self.commit({d.README: "# first\n", "tools/ux5-delivery-windows/run_delivery.py": "1\n"})
        self.blocks = self.records(self.base)

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@t.invalid",
                                        "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args],
                                       text=True, stderr=subprocess.DEVNULL).strip()

    def commit(self, files):
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf8")
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "x")
        return self.git("rev-parse", "HEAD")

    def records(self, tool, run="99", attempt="1"):
        blocks = {}
        for lane in d.LANES:
            directory = self.root / f"{tool[:7]}-{run}-{attempt}-{lane}"
            directory.mkdir()
            meta = d.identity(tool, run, attempt, lane)
            if lane != "linux":
                windows_round(directory, meta)
                blocks[lane] = d.record(directory, meta)
                continue
            jobs = linux_round(directory, meta)
            rows = d.read(directory / "gaps.json")["samples"]
            for index in (0, 9):
                rows[index] = gap_rows(meta)[index]
            save(directory, meta, jobs, "gaps", rows)
            seal(directory, meta, jobs)
            d.verify(directory, meta)
            blocks[lane] = d.record(directory, meta)
            self.linux = directory, meta, jobs
        return blocks

    def decide(self, text, event="pull_request", **files):
        head = self.commit({d.README: text, **files})
        return d.skip_decision(self.repo, head, event)

    def readme(self, **change):
        return "# B\n\n" + "\n\n".join({**self.blocks, **change}.values()) + "\n"

    def edit(self, lane, *changes, resign=True):
        """Edit one record. Resigned edits repair the digest, so only the content rules can object."""
        block = self.blocks[lane]
        for old, new in changes:
            self.assertIn(old, block)
            block = block.replace(old, new)
        if resign:
            old = block.split()[3]
            block = block.replace(old, d.record_digest(lane, d.read_tables(lane, block)))
        return self.readme(**{lane: block})

    def test_skip_keeps_every_red_row_visible(self):
        decision = self.decide(self.readme())
        self.assertTrue(decision["skip"], decision["reason"])
        summary = d.skip_summary(decision)
        for text in ["略過不算通過", self.base, "`99`／`1`", "`G1` failed", "`G8` failed", "layout:Edge", "collect 退出碼 `1`",
                     "`browser:S08.2-修訂待簽` not_run",
                     *(r["receipt"] for r in decision["record"]["lanes"].values())]:
            self.assertIn(text, summary)

    def test_other_changes_and_events_collect_again(self):
        good = self.readme()
        self.assertTrue(self.decide(good)["skip"])
        for event in ["workflow_dispatch", "push", ""]:
            self.assertIn("always collects", self.decide(good, event)["reason"])
        for name in ["tools/ux5-delivery-windows/run_delivery.py", ".github/workflows/ux5-delivery-windows.yml", "other.md"]:
            self.git("reset", "-q", "--hard", self.base)
            decision = self.decide(good, **{name: "2\n"})
            self.assertFalse(decision["skip"])
            self.assertIn(name, decision["reason"])

    def test_history_must_be_complete_and_contain_the_recorded_commit(self):
        head = self.commit({d.README: self.readme()})
        self.assertFalse(d.skip_decision(self.repo, self.base, "pull_request")["skip"])
        self.assertFalse(d.skip_decision(self.repo, "HEAD", "pull_request")["skip"])
        shallow = self.root / "shallow"
        subprocess.check_call(["git", "clone", "-q", "--depth", "1", self.repo.as_uri(), shallow], stderr=subprocess.DEVNULL)
        self.assertIn("shallow", d.skip_decision(shallow, head, "pull_request")["reason"])
        # Same files as the recorded commit, on a branch that does not contain it.
        self.git("checkout", "-q", "--orphan", "other", self.base)
        self.assertIn("not an ancestor", self.decide(self.readme())["reason"])
        self.blocks = self.records("c" * 40)
        self.assertIn("cat-file", self.decide(self.readme())["reason"])

    def test_missing_mixed_or_untrusted_records(self):
        other = self.records(self.base, run="98")
        linux, chrome, edge = (self.blocks[lane] for lane in d.LANES)
        for text in ["", "# B\n", linux + "\n" + chrome, self.readme() + linux, self.readme(chrome=linux),
                     self.readme(chrome=other["chrome"]), self.readme(chrome=chrome.replace("-->", "", 1))]:
            decision = self.decide(text)
            self.assertFalse(decision["skip"])
        # Nothing can be copied from originals that cannot be read.
        tool, run, attempt, _ = (self.base, "97", "1", self.records(self.base, run="97"))
        root = self.root / "evidence"
        root.mkdir()
        for lane in d.LANES:
            (self.root / f"{tool[:7]}-{run}-{attempt}-{lane}").rename(root / lane)
        out, err = io.StringIO(), io.StringIO()
        with patch.object(d, "verify", side_effect=ValueError("artifact digest")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(d.main("record", tool, run, attempt, root), 2)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("UNTRUSTED ValueError: artifact digest", err.getvalue())

    def test_edited_records_are_refused(self):
        g8 = "| `G8` | failed |"
        for old, new in [(g8, "| `G8` | passed |"), ("| run | `99` |", "| run | `100` |"), (self.base, "d" * 40),
                         ("test_gaps.py:202", "test_gaps.py:203"), ("| 1391 | 1122 | 40 | 有 |", "| 1122 | 1122 | 0 | 有 |")]:
            lane = "chrome" if "1122" in old else "linux"
            self.assertIn("record digest", self.decide(self.edit(lane, (old, new), resign=False))["reason"], old)
        gaps = "| `gaps` | 1 | 11 | 11 | 9 | 2 | 0 | 0 | 0 |"
        pg8, pg9 = "| `M08:pg` | 0 | 55 | 55 | 55 | 0 | 0 | 0 | 0 |", "| `M09:pg` | 0 | 162 | 162 | 162 | 0 | 0 | 0 | 0 |"
        dom, sample = "| `dom` | 0 | 59 | 59 | 59 | 0 | 0 | 0 | 0 |", "| `short` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |\n"
        delivery, layout = "| `delivery` | 1 | 1 | 1 | 0 | 1 | 0 | 0 | 0 |", "| `layout` | 1 | 3 | 3 | 0 | 0 | 3 | 0 | 0 |"
        browser, borne = "| `browser` | 1 | 12 | 9 | 9 | 0 | 0 | 0 | 3 |", "is not borne by its facts"
        script = f"delivery.mjs` | failed | delivery.mjs:64 | {d.MISSING} | UX5-DELIVERY 更新既有測試樣本 |"
        still = f"focus` | error | delivery-monitor-layout.mjs:124 | {d.MISSING} | UX5-DELIVERY 更新既有測試樣本 |"
        for lane, changes, reason in [
                ("linux", [(g8, "| `G8` | passed |")], "disagree with its rows"),
                ("linux", [(g8, "| `G8` | passed |"), ("| `G1` | failed |", "| `G1` | passed |")], "disagree with its rows"),
                ("linux", [(gaps, gaps.replace("| 1 |", "| 0 |"))], "exited 0"),
                # The examples of the second review: how many ran, how the group ended, and what the widths bear.
                ("linux", [(gaps, gaps.replace("| 11 | 11 |", "| 11 | 5 |"))], "gaps ran another number"),
                ("linux", [(gaps, gaps.replace("| 11 | 11 |", "| 11 | 10 |"))], "gaps ran another number"),
                ("linux", [(pg9, pg9.replace("| 162 | 162 | 162 |", "| 162 | 161 | 162 |"))], "M09:pg ran another number"),
                ("linux", [(dom, dom.replace("| 59 | 59 | 59 |", "| 59 | 58 | 59 |"))], "dom ran another number"),
                ("linux", [(gaps, gaps.replace("| 1 |", "| 2 |"))], "gaps exit code"),
                ("linux", [("| `M08` | 0 |", "| `M08` | 1 |"), ("| `M08:pg` | 0 |", "| `M08:pg` | 1 |")], "no red row"),
                ("linux", [(dom, "| `dom` | 1 | 59 | 58 | 58 | 0 | 0 | 1 | 0 |")], "dom has no red row"),
                ("linux", [("| `pg16` | 0 |", "| `pg16` | 1 |")], "pg16 counts"),
                ("chrome", [(delivery, delivery.replace("| 1 | 1 | 1 |", "| 1 | 1 | 0 |"))], "delivery ran another number"),
                ("chrome", [(browser, browser.replace("| 1 |", "| 2 |"))], "browser exit code"),
                ("chrome", [(browser, browser.replace("| 1 |", "| 0 |"))], "browser exited 0"),
                ("chrome", [(browser, browser.replace("| 12 | 9 |", "| 12 | 8 |"))], "browser ran another number"),
                ("chrome", [(browser, browser.replace("| 12 | 9 |", "| 12 | 12 |"))], "browser ran another number"),
                *[("msedge", [(layout, layout.replace("| 3 | 3 |", f"| 3 | {n} |"))], "layout ran another number") for n in (0, 2)],
                ("msedge", [(layout, layout.replace("| 1 |", "| 2 |"))], "layout exit code"),
                ("msedge", [(layout, layout.replace("| 1 |", "| 0 |"))], "layout exited 0"),
                *[("msedge", [(sample, sample.replace("| 1122 | 1122 | 0 |", sizes))], borne) for sizes in
                  ("| 1391 | 1122 | 40 |", "| 1391 | 1122 | 0 |")],
                # A measurement that stopped leaves everything after it open, and then no cause rests on it.
                ("msedge", [(sample, "| `short` | 原樣 | - | - | - | - | - |\n")], borne), ("msedge", [(sample, "| `short` | 原樣 | 1122 | 1122 | - | - | - |\n")], borne),
                *[("msedge", [(sample, f"| `short` | 原樣 | {cells} |\n")], "out of turn") for cells in
                  ("- | 1122 | 0 | 無 | 無", "1122 | - | - | - | -", "1122 | 1122 | - | 無 | 無", "- | - | - | - | 有", "1122 | 1122 | 0 | - | 無")],
                *[("msedge", [(sample, sample.replace("| 1122 | 1122 | 0 |", sizes))], "scrolled further") for sizes in
                  ("| 1122 | 1122 | 40 |", "| 1000 | 1122 | 0 |")],
                ("msedge", [(still, still.replace(d.MISSING, d.PRODUCT))], borne),
                ("msedge", [(still, still.replace("更新既有測試樣本", "其他"))], borne),
                ("msedge", [(still, still.replace(":124", ":120"))], borne), ("msedge", [(still, still.replace(":124", ":161"),),
                            (sample, sample.replace("無 | 無", "有 | 有"))], borne),
                ("chrome", [(script, script.replace(":64", ":71"))], borne),
                ("chrome", [(script, script.replace(d.MISSING, d.TOOL))], borne),
                ("chrome", [("| `browser:S08.1-全部成功` | passed | - | - |", f"| `browser:S08.1-全部成功` | passed | - | {d.MISSING} |")],
                 "passed with a cause"),
                *[("chrome", [("| `browser:S08.2-舊連結權益不足` | not_run | - | " + d.MISSING + " | UX5-DELIVERY |",
                               "| `browser:S08.2-舊連結權益不足` | not_run | " + rest)], borne) for rest in
                  (f"- | {d.MISSING} | x |", f"- | {d.PRODUCT} | UX5-DELIVERY |")],
                ("chrome", [("| `browser:S08.2-舊連結權益不足` | not_run | - |", "| `browser:S08.2-舊連結權益不足` | not_run | x |")], "did not stop at x"),
                ("linux", [("test_gaps.py:202 (test line 202, call)", "test_gaps.py:203 (test line 203, call)")], borne),
                ("linux", [(d.PRODUCT, d.MISSING)], borne), ("linux", [("| UX5-RESEARCH |", "| UX5-DELIVERY |")], borne),
                ("linux", [(gaps, gaps.replace("| 9 | 2 |", "| 11 | 0 |"))], "no red row"),
                ("linux", [(gaps, gaps.replace("| 9 | 2 |", "| 9 | 1 |"))], "counts"),
                ("linux", [(gaps, "| `gaps` | not_run | - | - | - | - | - | - | - |")], "exit code"),
                # The three examples of the first review, and their neighbours.
                ("linux", [(pg9, "| `M09:pg` | 0 | 1 | 0 | 0 | 0 | 0 | 1 | 0 |")], "other cases"),
                ("linux", [(pg9, "| `M09:pg` | 0 | 162 | 0 | 0 | 0 | 0 | 162 | 0 |")], "exceeds its module"),
                ("linux", [(pg8, "| `M08:pg` | 0 | - | - | - | - | - | - | - |")], "no counts"),
                ("linux", [(pg8, "| `M08:pg` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |")], "other cases"),
                ("linux", [(dom, "| `dom` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |")], "other cases"),
                ("linux", [(dom, "| `dom` | 0 | - | - | - | - | - | - | - |")], "no counts"),
                ("linux", [(dom, "| `dom` | 0 | 59 | 58 | 58 | 0 | 0 | 1 | 0 |")], "disagree with its rows"),
                ("linux", [("| `M08` | 0 | 240 | 240 | 240 |", "| `M08` | 0 | 239 | 239 | 239 |")], "other cases"),
                ("linux", [("| `G9` | passed | - | - | - |", "| `G9` | passed | - | - | - |\n| `new:1` | passed | - | - | - |")], "item rows"),
                ("linux", [("| collect 退出碼 | `1` |", "| collect 退出碼 | `0` |")], "exit code disagrees"),
                ("linux", [("| collect 退出碼 | `1` |", "| collect 退出碼 | `2` |")], "not trusted"),
                ("linux", [("| `G5` | passed | - | - | - |\n", "")], "missing items"),
                ("linux", [("| `G5` | passed |", "| `G5` | skipped-ok |")], "item rows"),
                ("linux", [("| attempt | `1` |\n", "")], "fields"),
                # Free text can neither explain a red round nor stand beside a green one.
                ("linux", [("| collect 退出碼 | `1` |", "| collect 退出碼 | `1` |\n| 其他問題 | `PG16` |")], "fields"),
                ("linux", [(d.PIN, "d" * 40)], "product SHA"),
                ("linux", [("| run | `99` |", "| run | `100` |")], "different runs"),
                ("chrome", [("| `browser:S08.1-全部成功`", "| `browser:S08.1-其他`")], "other states"),
                ("chrome", [("| `browser:S08.2-修訂待簽` |", "| `browser:S08.1-修訂待簽` |")], "other states"),
                ("chrome", [("| `browser:S08.2-修訂待簽` | not_run |", "| `browser:S08.2-修訂待簽` | passed |"),
                            ("| `browser` | 1 | 12 | 9 | 9 | 0 | 0 | 0 | 3 |", "| `browser` | 1 | 12 | 10 | 10 | 0 | 0 | 0 | 2 |")],
                 "without an entry"),
                ("chrome", [("| `browser` | 1 | 12 | 9 | 9 | 0 | 0 | 0 | 3 |", "| `browser` | 1 | 12 | 12 | 9 | 3 | 0 | 0 | 0 |")],
                 "disagree with its rows"),
                ("chrome", [(sample, "")], "samples"), ("chrome", [(sample, sample * 2)], "samples"),
                ("chrome", [("| `delivery.mjs` | 補齊 |", "| `delivery.mjs` | 原樣 |")], "samples"),
                ("chrome", [(sample, sample.replace("1122", "寬"))], "sample values"),
                ("msedge", [("long keeps labels readable", "wide keeps labels readable")], "other rows"),
                ("msedge", [("| `layout` | 1 |", "| `layout` | not_run |")], "exit code"),
                ("chrome", [("| `delivery.mjs` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |", "| `delivery.mjs` | 原樣 | 1122 | 1122 | 0 | 有 | 有 |")],
                 borne),
                ("msedge", [(still, "focus` | passed | - | - | - |")], "disagree with its rows")]:
            decision = self.decide(self.edit(lane, *changes))
            self.assertFalse(decision["skip"], changes)
            self.assertIn(reason, decision["reason"], changes)
        # Less than the rule gives is no contradiction. A table that does scroll bears another cause, with its own words.
        unknown = still.replace(d.MISSING, d.UNKNOWN).replace("UX5-DELIVERY 更新既有測試樣本", "-")
        self.assertTrue(self.decide(self.edit("msedge", (still, unknown)))["skip"])
        wide = sample.replace("| 1122 | 1122 | 0 |", "| 1391 | 1122 | 0 |")
        first = f"UAT 未提供 keeps labels readable, scroll local and restores row {still}"
        decision = self.decide(self.edit("msedge", (still, unknown), (sample, wide), (first.replace(still, unknown), first)))
        self.assertTrue(decision["skip"], decision["reason"])

    def test_each_count_is_that_of_a_row(self):
        """The third review: not only how many are red, but which result each group counts, and what A-E02 and G18 make of theirs."""
        def group(name, code, *counts):
            whole = d.FIXED[name][0]
            old = f"| `{name}` | 0 | {whole} | {whole} | {whole} | 0 | 0 | 0 | 0 |"
            failed, error, skipped, waiting = counts
            passed = whole - sum(counts)
            ran = whole - skipped - waiting
            return old, f"| `{name}` | {code} | {whole} | {ran} | {passed} | {failed} | {error} | {skipped} | {waiting} |"

        def row(name, result, at):
            old = f"| `{name}` | passed | - | - | - |"
            return old, f"| `{name}` | {result} | {at} | {d.UNKNOWN} | - |"

        def added(name, result, at):
            last = "| `G18` | passed | - | - | - |"
            return last, f"{last}\n| `{name}` | {result} | {at} | {d.UNKNOWN} | - |"
        stop, setup = "mock.py:7 (test line 7, call)", "conftest.py:7 (test line None, setup)"
        m08, m09, pg = PLAIN["M08"], PLAIN["M09"], PLAIN["M09:pg"]
        ae02, module = "UX5-UC-08-A-E02", ("| `M09:pg` | 0 | 162 |", "| `M09:pg` | 1 | 162 |")
        disagree, joint = "counts disagree with its rows", "counts do not give the result"
        for changes, reason in [
                # The examples of the review.
                ([group("restore", 0, 0, 0, 1, 0), row("G18", "failed", "-")], joint),
                ([group("dom", 0, 0, 0, 1, 0), added("dom:dom case 7", "failed", "x.mjs:7")], disagree),
                ([group("M08", 0, 0, 0, 1, 0), added(m08, "failed", stop)], disagree),
                # G18 joins four runs, A-E02 two. An error comes first, then a failure, then a skip.
                ([group("restore", 1, 1, 0, 0, 0), row("G18", "failed", stop)], None),
                ([group("restore", 1, 4, 0, 0, 0), row("G18", "failed", stop)], None),
                ([group("restore", 1, 1, 1, 1, 0), row("G18", "error", setup)], None),
                ([group("restore", 1, 1, 0, 2, 0), row("G18", "failed", stop)], None),
                ([group("restore", 0, 0, 0, 2, 0), row("G18", "skipped", "-")], None),
                ([group("restore", 1, 1, 1, 0, 0), row("G18", "failed", stop)], joint),
                ([group("restore", 1, 1, 0, 0, 0), row("G18", "error", setup)], joint),
                ([group("restore", 1, 1, 0, 0, 0), row("G18", "skipped", "-")], joint),
                ([group("restore", 1, 0, 1, 0, 0), row("G18", "failed", stop)], joint),
                ([group("restore", 0, 0, 0, 1, 0), row("G18", "not_run", "-")], joint),
                ([group("restore", 1, 1, 0, 0, 0)], joint), ([row("G18", "failed", stop)], joint),
                ([group("restore", 1, 0, 0, 1, 0), row("G18", "skipped", "-")], "no red row"),
                ([group("restore", 0, 1, 0, 0, 0), row("G18", "failed", stop)], "exited 0"),
                ([group("restore", 0, 0, 0, 0, 1), row("G18", "not_run", "-")], "exited 0"),
                ([group("M09", 1, 2, 0, 0, 0), module, row(ae02, "failed", stop)], None),
                ([group("M09", 1, 1, 1, 0, 0), module, row(ae02, "error", stop)], None),
                ([group("M09", 1, 1, 1, 0, 0), module, row(ae02, "failed", stop)], joint),
                ([group("M09", 1, 3, 0, 0, 0), module, row(ae02, "failed", stop)], disagree),
                ([group("M09", 1, 2, 0, 0, 0), module, row(ae02, "failed", stop), added(m09, "failed", stop)], None),
                ([group("M09", 1, 1, 0, 1, 0), module, row(ae02, "skipped", "-"), added(m09, "failed", stop)], None),
                ([group("M09", 1, 1, 0, 1, 0), module, row(ae02, "failed", stop), added(m09, "skipped", "-")], None),
                ([group("M09", 1, 1, 0, 0, 0), module, row(ae02, "failed", stop), added(m09, "failed", stop)], joint),
                ([group("M09", 1, 1, 1, 0, 0), module, row("UX5-UC-08-A-N01", "failed", stop), added(m09, "failed", stop)], disagree),
                # A PG case is one of both groups, and any other case is one of the module only.
                ([group("M09", 1, 1, 0, 0, 0), group("M09:pg", 1, 1, 0, 0, 0), added(pg, "failed", stop)], None),
                ([group("M09", 1, 1, 0, 0, 0), group("M09:pg", 1, 1, 0, 0, 0), added(m09, "failed", stop)], disagree),
                ([group("M09", 1, 1, 0, 0, 0), module, added(pg, "failed", stop)], disagree),
                ([group("M09", 1, 0, 1, 0, 0), group("M09:pg", 1, 1, 0, 0, 0), added(pg, "error", setup)], "exceeds its module"),
                ([group("M08", 1, 1, 0, 0, 0), ("| `M08:pg` | 0 | 55 |", "| `M08:pg` | 1 | 55 |"), added(m08, "failed", stop)], None),
                ([group("dom", 1, 1, 0, 1, 0), added("dom:dom case 7", "failed", "x.mjs:7"), added("dom:dom case 8", "skipped", "-")], None),
                ([group("dom", 1, 1, 0, 1, 0), added("dom:dom case 7", "failed", "x.mjs:7"), added("dom:dom case 8", "failed", "x.mjs:7")], disagree),
                ([group("dom", 1, 1, 0, 0, 0), added("dom:dom case 7", "error", "x.mjs:7")], disagree),
                # Where it stopped has to be a place in which that result can come about.
                *[([group("restore", 1, 1, 0, 0, 0), row("G18", "failed", at)], "did not stop at") for at in
                  ("-", setup, "x", "test_x.py:7", "x.py:7 (test line 7, call)", "probe_ux5_open_gaps.py:74 (test line 62, call)")],
                ([group("restore", 1, 1, 0, 0, 0), row("G18", "failed", "probe_ux5_open_gaps.py:62 (test line 62, call)")], None),
                *[([group("restore", 1, 0, 1, 0, 0), row("G18", "error", at)], "did not stop at") for at in ("-", "x")],
                ([group("restore", 0, 0, 0, 1, 0), row("G18", "skipped", stop)], "did not stop at"),
                ([group("dom", 1, 1, 0, 0, 0), added("dom:dom case 7", "failed", stop)], "did not stop at")]:
            decision = self.decide(self.edit("linux", *changes))
            self.assertEqual(decision["skip"], reason is None, (changes, decision["reason"]))
            self.assertIn(reason or "", decision["reason"], changes)

    def test_only_rows_and_states_that_a_round_can_have(self):
        """The fourth review: a row of no test, an error in the call that ran nothing, and a state that a started browser leaves open."""
        gaps, node = "| `gaps` | 1 | 11 | 11 | 9 | 2 | 0 | 0 | 0 |", "test_a.py::test_x"
        last, stop, setup = "| `G18` | passed | - | - | - |", "mock.py:7 (test line 7, call)", "conftest.py:7 (test line None, setup)"
        g8 = re.search(r"\| `G8` \|.*", self.blocks["linux"])[0]
        one = re.search(r"\| `G1` \|.*", self.blocks["linux"])[0]
        silent = next(n for n, t in d.expected_traffic().items() if n.startswith(d.M08 + "/") and t.pg)

        def error(at):
            return one, f"| `G1` | error | {at} | {d.UNKNOWN} | - |"

        def counts(ran, *rest):
            return gaps, "| `gaps` | 1 | 11 | " + " | ".join(map(str, (ran, *rest))) + " |"

        def restore(at, ran, *rest, result="error"):
            return [(last, f"| `G18` | {result} | {at} | {d.UNKNOWN} | - |"),
                    ("| `restore` | 0 | 4 | 4 | 4 | 0 | 0 | 0 | 0 |", "| `restore` | 1 | 4 | " + " | ".join(map(str, (ran, *rest))) + " |")]
        for changes, reason in [
                *[([(last, f"{last}\n| `{name}` | error | {at} | {d.UNKNOWN} | - |")], "item rows") for name in
                  ("pg16:postgres", "gaps:x", "gaps:collect", "M08:collect", "M09:collect", "restore:x", "dom:collect", f"M08:{d.M09}/{node}",
                   f"M08:{node}", f"M09:{d.M09}/{node}x::y", f"M09:pg:{UC[0]}", f"M09:{UC[0]}", f"M08:{silent}", "M08:pg", "M08:", "M09:pg:")
                  for at in ("postgres:1 (test line None, setup)", stop)],
                ([(last, f"{last}\n| `M08:{d.M08}/{node}` | passed | - | - | - |")], "item rows"),
                ([(last, f"{last}\n| `dom:x` | passed | - | - | - |")], "item rows"),
                # An error in the call or behind it was called, one in the setup was not.
                ([error("test_gaps.py:43 (test line 43, call)"), counts(11, 9, 1, 1, 0, 0)], None),
                ([error("test_gaps.py:43 (test line 43, call)"), counts(10, 9, 1, 1, 0, 0)], "gaps ran another number"),
                ([error("conftest.py:9 (test line None, teardown)"), counts(10, 9, 1, 1, 0, 0)], "gaps ran another number"),
                ([error("conftest.py:9 (test line None, teardown)"), counts(11, 9, 1, 1, 0, 0)], None),
                ([error(setup), counts(10, 9, 1, 1, 0, 0)], None), ([error(setup), counts(11, 9, 1, 1, 0, 0)], "gaps ran another number"),
                ([error("x.py:9 (test line None, call)"), counts(11, 9, 1, 1, 0, 0)], "did not stop at"),
                ([(one, f"| `G1` | skipped | - | {d.UNKNOWN} | - |"), counts(11, 9, 1, 0, 1, 0)], None),
                ([(one, f"| `G1` | skipped | - | {d.UNKNOWN} | - |"), counts(10, 9, 1, 0, 1, 0)], None),
                ([(one, f"| `G1` | skipped | - | {d.UNKNOWN} | - |"), counts(9, 9, 1, 0, 1, 0)], "gaps ran another number"),
                ([(one, f"| `G1` | not_run | - | {d.UNKNOWN} | - |"), counts(10, 9, 1, 0, 0, 1)], "never came up"),
                # Of G18 the record shows one run out of four.
                (restore(setup, 3, 3, 0, 1, 0, 0), None), (restore(setup, 4, 3, 0, 1, 0, 0), "restore ran another number"),
                (restore(stop, 4, 3, 0, 1, 0, 0), None), (restore(stop, 3, 3, 0, 1, 0, 0), "restore ran another number"),
                (restore(stop, 3, 2, 0, 2, 0, 0), None), (restore(stop, 1, 2, 0, 2, 0, 0), "restore ran another number"),
                (restore(stop, 3, 3, 1, 0, 0, 0, result="failed"), "restore ran another number"),
                ([(g8, g8.replace("test_gaps.py:202 (test line 202, call)", "test_gaps.py:202 (test line None, call)"))], "did not stop at")]:
            decision = self.decide(self.edit("linux", *changes))
            self.assertEqual(decision["skip"], reason is None, (changes, decision["reason"]))
            self.assertIn(reason or "", decision["reason"], changes)
        # delivery.mjs either takes every state to its end or ends with 2. It leaves open only the three without an entry.
        entry = {name: re.search(rf"\| `browser:{name}` \|.*", self.blocks["chrome"])[0] for name in d.BROWSER}

        def browser(waiting, red=0):
            done = 12 - waiting
            return "| `browser` | 1 | 12 | 9 | 9 | 0 | 0 | 0 | 3 |", f"| `browser` | 1 | 12 | {done} | {done - red} | 0 | {red} | 0 | {waiting} |"

        def state(name, text):
            return entry[name], f"| `browser:{name}` | {text} |"
        normal = [name for name in d.BROWSER if name not in d.NO_ENTRY]
        open_ = f"not_run | - | {d.UNKNOWN} | -"
        for changes, reason in [
                *[([state(name, open_), browser(4)], "did not run") for name in normal],
                *[([state(name, f"not_run | - | {d.MISSING} | UX5-DELIVERY"), browser(4)], "did not run") for name in normal[:2]],
                ([*[state(name, open_) for name in normal], browser(12)], "did not run"),
                ([*[state(name, open_) for name in d.BROWSER], browser(12)], "did not run"),
                ([state(normal[0], f"skipped | - | {d.UNKNOWN} | -"), ("| `browser` | 1 | 12 | 9 | 9 | 0 | 0 | 0 | 3 |", "| `browser` | 1 | 12 | 8 | 8 | 0 | 0 | 1 | 3 |")],
                 "did not run"),
                *[([state(name, open_)], "is not borne by its facts") for name in d.NO_ENTRY],
                *[([state(name, f"error | - | {d.UNKNOWN} | -"), browser(waiting, 1)], None) for name, waiting in ((normal[0], 3), ("S08.2-修訂待簽", 2))]]:
            decision = self.decide(self.edit("chrome", *changes))
            self.assertEqual(decision["skip"], reason is None, (changes, decision["reason"]))
            self.assertIn(reason or "", decision["reason"], changes)

    def test_a_record_names_pinned_cases_and_counts_what_their_stops_allow(self):
        """The fifth review: errors in the call that ran nothing, invented names, and more processes than the tests have."""
        last, stop = "| `G18` | passed | - | - | - |", "probe_ux5_open_gaps.py:62 (test line 62, call)"
        setup, dom, ae02 = "conftest.py:7 (test line None, setup)", "| `dom` | 0 | 59 | 59 | 59 | 0 | 0 | 0 | 0 |", "| `UX5-UC-08-A-E02` | passed | - | - | - |"
        whole = {name: f"| `{name}` | 0 | {n} | {n} | {n} | 0 | 0 | 0 | 0 |" for name, n in [("restore", 4), ("M08", 240), ("M08:pg", 55), ("M09", 419), ("M09:pg", 162)]}

        def counts(name, *cells):
            return whole[name], f"| `{name}` | 1 | " + " | ".join(map(str, cells)) + " |"

        def g18(result, at, *cells):
            return [(last, f"| `G18` | {result} | {at} | {d.UNKNOWN} | - |"), counts("restore", 4, *cells)]

        def red(*names):
            return last, "\n".join([last, *(f"| `{name}` | failed | mock.py:7 (test line 7, call) | {d.UNKNOWN} | - |" for name in names)])

        def private(at, ran):
            return [(ae02, f"| `UX5-UC-08-A-E02` | error | {at} | {d.UNKNOWN} | - |"), counts("M09", 419, ran, 417, 0, 2, 0, 0),
                    (whole["M09:pg"], whole["M09:pg"].replace("| 0 | 162 |", "| 1 | 162 |", 1))]
        few = "restore ran another number"
        made_up = "test_missing.py::test_never_collected"
        m08, pg = PLAIN["M08"], PLAIN["M08:pg"]
        for changes, reason in [
                *[(g18("error", stop, ran, 2, 0, 2, 0, 0), few if ran == 2 else None) for ran in (2, 3, 4)],
                *[(g18("error", setup, ran, 2, 0, 2, 0, 0), few if ran == 4 else None) for ran in (2, 3, 4)],
                *[(g18("error", setup, ran, 2, 1, 1, 0, 0), few if ran != 3 else None) for ran in (3, 4)],
                *[(g18("error", stop, ran, 2, 1, 1, 0, 0), few if ran != 4 else None) for ran in (3, 4)],
                *[(g18("error", stop, ran, 1, 1, 1, 1, 0), few if ran < 3 else None) for ran in (2, 3, 4)],
                *[(private(stop, ran), "ran another number" if ran == 417 else None) for ran in (417, 418, 419)],
                *[(private(setup, ran), "ran another number" if ran == 419 else None) for ran in (417, 418, 419)],
                *[([(dom, "| `dom` | 1 | 59 | 59 | 58 | 1 | 0 | 0 | 0 |"), (last, f"{last}\n| `dom:{name}` | failed | x.mjs:7 | {d.UNKNOWN} | - |")], reason)
                  for name, reason in [("never-run", "item rows: dom:never-run"), (DOM[7], None), (DOM[7] + " ", None), (DOM[7] + "0", "item rows")]],
                ([counts("M08", 240, 240, 239, 1, 0, 0, 0), counts("M08:pg", 55, 55, 54, 1, 0, 0, 0), red(f"M08:pg:{d.M08}/{made_up}")], "item rows"),
                ([counts("M08", 240, 240, 239, 1, 0, 0, 0), counts("M08:pg", 55, 55, 54, 1, 0, 0, 0), red(pg)], None),
                ([counts("M08", 240, 240, 239, 1, 0, 0, 0), counts("M08:pg", 55, 55, 54, 1, 0, 0, 0), red(pg.replace("pg:", ""))], "item rows"),
                ([counts("M08", 240, 240, 239, 1, 0, 0, 0), (whole["M08:pg"], whole["M08:pg"].replace("| 0 | 55 |", "| 1 | 55 |", 1)), red(m08)], None),
                # A skipped PG case may have run or not. What is left of the module then has to fit as well.
                *[([(whole["M08"], f"| `M08` | 1 | 240 | {ran} | 238 | 0 | 1 | 1 | 0 |"), (whole["M08:pg"], f"| `M08:pg` | 1 | 55 | {part} | 54 | 0 | 0 | 1 | 0 |"),
                    (last, f"{last}\n| `{m08}` | error | {setup} | {d.UNKNOWN} | - |\n| `{pg}` | skipped | - | {d.UNKNOWN} | - |")],
                   None if ran - part == 184 else "M08 without PG ran another number") for ran in (238, 239) for part in (54, 55)]]:
            decision = self.decide(self.edit("linux", *changes))
            self.assertEqual(decision["skip"], reason is None, (changes, decision["reason"]))
            self.assertRegex(decision["reason"], reason or "only README changed", changes)
        lines = {name: next(line for line in self.blocks["linux"].partition("| 送查 |")[2].splitlines() if line.startswith(f"| `{name}` |")) for name in ("M08", "M09")}
        for name, line in lines.items():
            known = sum(t.children for node, t in d.expected_traffic().items() if node.startswith(d.MODULES[name] + "/"))
            self.assertTrue(line.endswith(f"| {known} |"), line)
            for n in (0, known - 1, known + 1, 5000):
                self.assertIn("asked something else", self.decide(self.edit("linux", (line, line.removesuffix(f"{known} |") + f"{n} |")))["reason"])
        # Nor can a red test have asked or started more than it does when it is green.
        listed = next(n for n, t in d.expected_traffic().items() if n.startswith(d.M08 + "/") and t.pg and t.children == 10)
        row = [counts("M08", 240, 240, 239, 1, 0, 0, 0), counts("M08:pg", 55, 55, 54, 1, 0, 0, 0), red(f"M08:pg:{listed}")]
        for n, skip in [(39, True), (29, True), (28, False), (40, False)]:
            part = lines["M08"].replace("`M08`", "`M08:pg`")
            old = next(line for line in self.blocks["linux"].splitlines() if line.startswith("| `M08:pg` | 0 | ") and line.endswith("| 34 |"))
            decision = self.decide(self.edit("linux", *row, (lines["M08"], lines["M08"].removesuffix("39 |") + f"{n} |"), (old, old.removesuffix("34 |") + f"{n - 5} |")))
            self.assertEqual(decision["skip"], skip, (n, decision["reason"]))

    def test_the_short_names_are_those_of_the_pinned_cases(self):
        """The hosted reader compares them with the names of each round. Here what the source and TRAFFIC say of them."""
        for name, count in [("M08", 240), ("M09", 419), ("dom", 59)]:
            self.assertEqual((len(PINNED_NAMES[name]), len(set(PINNED_NAMES[name])), PINNED[name][0]), (count,) * 3)
        for node, known in d.expected_traffic().items():
            module = d.module_of(dict(node=node))
            if module:
                self.assertIn(d.short_digest("pg:" * known.pg + node), PINNED_NAMES[module], node)
                self.assertNotIn(d.short_digest("pg:" * (not known.pg) + node), PINNED_NAMES[module], node)

    def test_the_traffic_of_a_record_is_that_of_the_pinned_tests(self):
        lines = {cells[1].strip(" `"): cells for cells in (line.split("|") for line in self.blocks["linux"].partition("| 送查 |")[2].splitlines()[2:])
                 if len(cells) > 3}
        self.assertEqual(list(lines), ["M08", "M08:pg", "M09", "M09:pg"])
        self.assertTrue(self.decide(self.readme())["skip"])
        for name, cells in lines.items():
            old = "|".join(cells)
            for n in range(2, len(cells) - 1):
                for value in (str(int(cells[n]) + 1000), "-", *(["0"] if int(cells[n]) else [])):
                    new = "|".join([*cells[:n], f" {value} ", *cells[n + 1:]])
                    decision = self.decide(self.edit("linux", (old, new)))
                    self.assertFalse(decision["skip"])
                    self.assertIn("linux: ", decision["reason"])
            self.assertFalse(self.decide(self.edit("linux", (old + "\n", "")))["skip"])

    def test_record_shows_counts_and_measurements(self):
        linux, chrome, edge = (self.blocks[lane] for lane in d.LANES)
        for text in ["| `M08` | 0 | 240 | 240 | 240 | 0 | 0 | 0 | 0 |", "| `M08:pg` | 0 | 55 | 55 | 55 | 0 | 0 | 0 | 0 |",
                     "| `dom` | 0 | 59 | 59 | 59 | 0 | 0 | 0 | 0 |", "| `pg16` | 0 | - |", "| collect 退出碼 | `1` |",
                     "| `G1` | failed | test_gaps.py:43 (test line 43, call) | " + d.MISSING + " | UX5-RESEARCH |"]:
            self.assertIn(text, linux)
        for text in ["| `layout` | 1 | 3 | 3 | 0 | 0 | 3 | 0 | 0 |", "| `browser` | 1 | 12 | 9 | 9 | 0 | 0 | 0 | 3 |",
                     "| `browser:S08.2-舊連結權益不足` | not_run | - | " + d.MISSING + " | UX5-DELIVERY |",
                     "| `long` | 補齊 | 1391 | 1122 | 40 | 有 | 有 |"]:
            self.assertIn(text, edge)
        self.assertIn(hashlib.sha256((self.linux[0] / "receipt.json").read_bytes()).hexdigest(), linux)
        self.assertNotIn("layout", chrome)

    def test_check_skip_command(self):
        decision = self.decide(self.readme())
        for skip in [True, False]:
            files = {k: self.root / f"{k}-{skip}" for k in ["GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"]}
            env = {**{k: str(v) for k, v in files.items()}, "TOOL_SHA": decision["head"], "GITHUB_EVENT_NAME": "pull_request"}
            with patch.dict(d.os.environ, env), contextlib.redirect_stdout(io.StringIO()), \
                    patch.object(d, "skip_decision", return_value=decision if skip else dict(skip=False, reason="x")):
                self.assertEqual(d.main("check-skip"), 0)
            self.assertEqual(files["GITHUB_OUTPUT"].read_text(), f"skip={str(skip).lower()}\n")
            self.assertEqual(files["GITHUB_STEP_SUMMARY"].exists(), skip)

    def test_collect_prints_the_record_and_keeps_the_exit_code(self):
        directory, meta, jobs = self.linux
        work = self.root / "work"
        work.mkdir()
        directory.rename(work / "evidence")
        summary = self.root / "summary"
        env = dict(TOOL_SHA=meta["tool"], GITHUB_RUN_ID="99", GITHUB_RUN_ATTEMPT="1", LANE="linux",
                   GITHUB_STEP_SUMMARY=str(summary))
        def stop(*_):
            raise RuntimeError("stopped")

        for effect, expected in [(None, 1), (stop, 2)]:
            out = io.StringIO()
            with patch.dict(d.os.environ, env), patch.object(d, "collect", side_effect=effect), \
                    patch.object(d.Path, "resolve", lambda path: work / "evidence" if str(path) == "evidence" else path), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(d.main("collect"), expected)
            self.assertEqual(self.blocks["linux"] in out.getvalue(), expected == 1)
        self.assertIn("````markdown\n" + self.blocks["linux"], summary.read_text(encoding="utf8"))


def hosted(tool, run, attempt, evidence, older):
    """Replay on independent hosted originals. Never derive these rows from STEPS."""
    d.FIXED.update(PINNED)
    d.NAMES.update(PINNED_NAMES)
    evidence, older = Path(evidence).resolve(), Path(older).resolve()
    failures = []

    def sample(root, group, part):
        return next(x for x in d.read(root / "linux" / (group + ".json"))["samples"] if part in x["node"])

    def request(row, line):
        return next(x for x in row["requests"] if x["line"] == line and d.is_step(x))

    def probe(label, change=None, group="M09", part="_b_n01_", lane="linux", stream=False):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for other in set(d.LANES) - {lane}:
                (root / other).symlink_to(evidence / other)
            directory = root / lane
            shutil.copytree(evidence / lane, directory)
            if change:
                if stream:
                    path = directory / (group + ".log")
                    before = path.read_bytes()
                    after = change(before)
                    assert after != before, label
                    path.write_bytes(after)
                else:
                    path = directory / (group + ".json")
                    data = d.read(path)
                    target = next(x for x in data["samples"] if part in x["node"]) if lane == "linux" else data
                    before = copy.deepcopy(target)
                    change(target)
                    assert target != before, label
                    d.write(path, data)
                receipt = d.read(directory / "receipt.json")
                receipt["report"] = d.build_report(directory, receipt["identity"], receipt["jobs"])
                receipt["files"] = d.inventory(directory)
                d.write(directory / "receipt.json", receipt)
            codes = []
            for mode in ("verify", "record"):
                out = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                    codes.append(d.main(mode, tool, run, attempt, root))
                block = "<!-- evidence " in out.getvalue()
                if block:
                    d.parse_readme(out.getvalue())
                assert not block or mode == "record"
            print(label, codes, block, flush=True)
            if (codes, block) != (([2, 2], False) if change else ([1, 0], True)):
                failures.append(label)

    def borrow(row):
        held = row["locals"]
        held["messages"][held["member_b"]["customer_id"]]["provider_idempotency_key"] = row["facts"]["failed"][0]

    def terminated(row):
        held = row["locals"]
        a, b = (held["messages_before"][held[k]["customer_id"]] for k in ("member_a", "member_b"))
        b["provider_idempotency_key"] = a["provider_idempotency_key"]

    probe("terminated", terminated, part="_a_e01_")
    probe("control")
    for lane in d.LANES:
        for group in (*d.STEPS_BEFORE[lane], *d.GROUPS[lane]):
            old = (older / lane / (group + ".log")).read_bytes()
            def check(kind, change):
                probe(f"{lane}-{group}-{kind}", change, group, lane=lane, stream=True)
            check("header", lambda raw: raw.replace(b"\n", b"\n" + old.partition(b"\n")[0] + b"\n", 1))
            if group in ("dom", "delivery", "layout", "build", "linux-install"):
                check("whole", lambda raw: raw.partition(b"\n")[0] + b"\n" + old)
                if old.partition(b"\n")[2] != (evidence / lane / (group + ".log")).read_bytes().partition(b"\n")[2]:
                    check("body", lambda raw: raw.partition(b"\n")[0] + b"\n" + old.partition(b"\n")[2])
    def borrow_duration(raw):
        prior = (older / "linux/dom.log").read_bytes()
        for line, old in zip(raw.splitlines(), prior.splitlines()):
            if line.startswith(b"  duration_ms:") and old.startswith(b"  duration_ms:") and old != line:
                return raw.replace(line, old, 1)
        raise AssertionError("need different DOM durations")

    probe("single-duration", borrow_duration, "dom", stream=True)
    probe("bail", lambda raw: raw.replace(b"\n", b"\nBail out!\n", 1), "dom", stream=True)
    probe("short-green", lambda raw: raw.replace(b"not ok 2", b"ok 2").replace(b"# pass 0", b"# pass 1").replace(b"# fail 3", b"# fail 2"),
          "layout", lane="msedge", stream=True)
    chrome, edge = (d.read(evidence / lane / "browser.json")["version"].encode() for lane in ("chrome", "msedge"))
    probe("other-version", lambda raw: raw.replace(edge, chrome), "layout", lane="msedge", stream=True)
    probe("other-lane", lambda raw: raw.partition(b"\n")[0] + b"\n" +
          (evidence / "chrome/delivery.log").read_bytes().partition(b"\n")[2], "delivery", lane="msedge", stream=True)


    def send_wrong(row):
        held = row["locals"]
        key = held["messages_before"][held["member_a"]["customer_id"]]["provider_idempotency_key"]
        row["effects"][0]["key"] = row["traffic"][0]["key"] = key

    def expired(row):
        recipient = sample(older, "M09", "_b_e01_")["effects"][0]["key"].split(":")[1]
        for event in row["effects"][:5] + row["traffic"][:5]:
            event["key"] = event["key"].replace(row["locals"]["message"]["recipient_id"], recipient)

    probe("terminated-send", send_wrong, part="_a_e01_")
    probe("expired-send", expired, part="_b_e01_")
    prior = sample(older, "M09", "_b_n01_")
    probe("redrive-missing", lambda r: [request(r, n)["response"].pop("receipt_id") for n in (624, 627)])
    probe("redrive-old", lambda r: [request(r, n).update(response=request(prior, n)["response"]) for n in (624, 627)])

    def wrong_ref(row):
        refs = {i["id"]: i for i in request(row, 642)["response"]["items"]}
        refs[row["facts"]["unknown"][1]]["provider_message_ref"] = refs[row["facts"]["failed"][1]]["provider_message_ref"]

    probe("wrong-ref", wrong_ref)
    probe("expired-post", lambda r: request(r, 686).update(request(sample(older, "M09", "_b_e01_"), 686)), part="_b_e01_")
    probe("denied-get", lambda r: request(r, 570).update(request(prior, 570)))
    for group, part in (("M08", "test_pg16_outbox_takeover"), ("M09", "test_routed_two_members_recover_original_without_resend"),
                        ("M09", "_d_n01_"), ("gaps", "_g8_")):
        old = sample(older, group, part)
        fields = ("traffic",) if part.startswith("test_") else ("requests", "effects", "traffic", "locals", "contents")
        probe(part, lambda r: r.update({k: old[k] for k in fields if k in old}), group, part)

    for lane in ("chrome", "msedge"):
        previous = d.read(older / lane / "browser.json")

        def replace_key(data):
            def key(row):
                return re.search(r"reconcile_delivery:[0-9a-f-]{36}", json.dumps(row))[0]
            row = data["rows"][1]
            row.update(json.loads(json.dumps(row).replace(key(row), key(previous["rows"][1]))))

        probe(lane + "-key", replace_key, "browser", lane=lane)
        probe(lane + "-short", lambda data: data["samples"][1].update(requests=previous["samples"][1]["requests"]), "browser", lane=lane)

    probe("member_b", borrow)

    def swap(row):
        left, right = row["facts"]["unknown"], row["facts"]["failed"]
        keys = {left[0]: right[0], right[0]: left[0]}
        left[0], right[0] = right[0], left[0]
        for event in row["effects"] + row["traffic"]:
            event["key"] = keys.get(event["key"], event["key"])

    probe("swap", swap)
    probe("count", lambda r: request(r, 590)["response"].pop("attempt_count"))
    probe("actions", lambda r: request(r, 590)["response"].update(attempt_count=999, allowed_actions=["redrive_delivery_event"]))
    probe("missing", lambda r: request(r, 553)["response"].pop("receipt_id"))
    probe("old", lambda r: request(r, 553).update(request(sample(older, "M09", "_b_n01_"), 553)))
    probe("other", lambda r: request(r, 553).update(response=request(sample(evidence, "M09", "_b_e02_"), 729)["response"]))
    for variant in ("original", "unknown", "wrong_key", "wrong_reference"):
        part = f"[{variant}]"
        probe(variant, lambda r: r.update(facts=sample(older, "restore", part)["facts"]), "restore", part)
    for line in (190, 195, 201):
        probe(str(line), lambda r: request(r, line)["response"].update(report_version_id=r["locals"]["pub_info"]["report_version_id"]), "gaps", "_g8_")
    assert not failures, failures


if __name__ == "__main__":
    hosted(*sys.argv[1:])
