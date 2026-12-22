"""python3 board-status/test_status.py: the rules, and an event from start to end against a fake GitHub."""

import contextlib
import io
import json
import os
import tempfile

import status as s

T = ("ops", 1)


def at(minute):
    return f"2026-12-22T10:{minute:02}:00Z"


def comment(body, minute, who="MEMBER"):
    return {"body": body, "created_at": at(minute), "author_association": who}


def pull(body, minute, state="open", closed=None, merged=None, who="MEMBER", number=9):
    return ("ops", {"number": number, "body": body, "state": state, "created_at": at(minute), "updated_at": at(minute),
                    "closed_at": closed and at(closed), "author_association": who, "pull_request": {"merged_at": merged and at(merged)}})


def card(status, updated=0, created=0):
    return {"id": "C", "status": status, "created": s.when(at(created)), "updated": status and s.when(at(updated))}


def last(comments=(), pulls=()):
    found = s.signals(T, comments, pulls)
    return found[-1][1] if found else None


# Which tickets a pull request closes, as GitHub reads it.
for text, wanted in (("Closes #1", {T}), ("fixes: atafolio/engine#7", {("engine", 7)}), ("Resolved https://github.com/atafolio/ops/issues/1", {T}),
                     ("closes #1, #2", {T}), ("Closes #1\nCloses #2", {T, ("ops", 2)}), ("see #1", set()), ("discloses #1", set()),
                     ("`Closes #1`", set()), ("<!-- Closes #1 -->", set()), ("Closes other/ops#1", set()), (None, set())):
    assert s.closes({"body": text}, "ops") == wanted, text
assert s.names_ticket({"body": "Part of #3"}, "ops") and s.names_ticket({"body": "No ticket: typo"}, "ops")
assert not s.names_ticket({"body": "Since #779 it fails"}, "ops")

# The newest event counts, and only members count.
assert last([comment("Claim: x", 1)]) == "In Progress"
assert last([comment("Claim: x", 1), comment("Waiting: customer", 2)]) == "Waiting"
assert last([comment("claim: x", 1), comment("Stopped: half", 2)]) == "Todo"
assert last([comment("Claim: x", 1), comment("Done, see Claim: x", 2)]) == "In Progress"
assert last([comment("Claim: x", 1, "NONE"), comment("Waiting: x", 1, "CONTRIBUTOR")]) is None
assert last(pulls=[pull("Closes #1", 1)]) == "In Progress" and last(pulls=[pull("Closes #1", 1, who="NONE")]) is None
assert last([comment("Waiting: customer", 2)], [pull("Closes #1", 1)]) == "Waiting"
assert last(pulls=[pull("Closes #1", 1, "closed", 3)]) == "Todo"
assert last(pulls=[pull("Closes #1", 1, "closed", 3, 3)]) is None
assert last(pulls=[pull("Closes #1", 1, "closed", 3), pull("Closes #1", 2, number=10)]) == "In Progress"

# What becomes of the card.
claim = s.signals(T, [comment("Claim: x", 5)], [])
to = lambda *a, **k: (s.decide(*a, **k) or [None])[0]
assert to(False, claim, card("In Progress")) == "Done" and to(False, claim, card("Done")) is None
assert to(True, claim, card("Backlog", 0)) == "In Progress" and to(True, claim, card("In Progress", 1)) is None
assert to(True, claim, card("Todo", 9)) is None, "set by hand after the claim"
assert to(True, claim, card("Todo", 9), live=True) == "In Progress"
assert to(True, claim, card("Backlog", 9, 9)) == "In Progress", "Backlog of the board's own workflow"
assert to(True, claim, card("Backlog", 9, 0)) is None, "Backlog by hand"
assert to(True, [], card(None)) == "Backlog" and to(True, claim, card(None)) == "In Progress"
assert to(True, [], card("Done", 9)) == "Backlog" and to(True, claim, card("Done", 9)) == "Backlog"
assert to(True, claim, card("Done", 1)) == "In Progress" and to(True, [], card("Todo")) is None

# An event from start to end.
world = {}
ISSUE = {"node_id": "I1", "number": 1, "state": "open", "comments": 1}


def fake_api(path, body=None, token=None):
    if path == "graphql":
        q, v = body["query"], body["variables"]
        if "updateProjectV2ItemFieldValue" in q:
            world["set"].append(v["o"])
            return {"data": {}}
        if "addProjectV2ItemById" in q:
            world["card"] += 1
            status = {"name": world["status"], "updatedAt": at(world["status"] == "Done" and 9)} if world["card"] > world["slow"] else None
            return {"data": {"addProjectV2ItemById": {"item": {"id": "C", "createdAt": at(0), "status": status}}}}
        return {"data": {"organization": {"projectV2": {"id": "P", "workflows": {"nodes": []}, "field": {
            "id": "F", "options": [{"id": n, "name": n} for n in ("Backlog", "Todo", "In Progress", "Waiting", "Done")]}}}}}
    if body is not None:
        world["posted"].append((path, token))
        return {}
    if "/comments?" in path:
        return world["comments"]
    if "issues?" in path:
        assert token == "repo"
        return [p for _, p in world["pulls"]]
    return ISSUE


s.api, s.BOARD_TOKEN, s.REPO_TOKEN = fake_api, "board", "repo"
s.time.sleep = lambda _: None


def fire(name, event, comments=(), pulls=(), slow=0, status="Backlog"):
    world.update(status=status, set=[], posted=[], card=0, slow=slow, comments=list(comments), pulls=list(pulls))
    with tempfile.NamedTemporaryFile("w", suffix=".json") as f, contextlib.redirect_stdout(io.StringIO()):
        json.dump(event, f)
        f.flush()
        os.environ.update(GITHUB_EVENT_NAME=name, GITHUB_REPOSITORY="atafolio/ops", GITHUB_EVENT_PATH=f.name)
        assert s.run_event() == 0
    return world["set"]


assert fire("issues", {"action": "opened", "issue": ISSUE}, slow=2) == [] and world["card"] == 3
assert fire("issues", {"action": "opened", "issue": ISSUE}, slow=99) == ["Backlog"]
assert fire("issues", {"action": "reopened", "issue": ISSUE}, [comment("Claim: x", 1)], status="Done") == ["Backlog"]
nasty = 'Claim: "; $(touch /tmp/x) `id`'
assert fire("issue_comment", {"action": "created", "issue": ISSUE}, [comment(nasty, 1)]) == ["In Progress"]
opened = pull("Closes #1", 1)
assert fire("pull_request", {"action": "opened", "pull_request": opened[1]}, pulls=[opened]) == ["In Progress"] and not world["posted"]
bare = pull("Small fix", 1)
assert fire("pull_request", {"action": "opened", "pull_request": bare[1]}, pulls=[bare]) == []
assert world["posted"] == [("repos/atafolio/ops/issues/9/comments", "repo")]
# An edit that names no new ticket leaves a Waiting alone; one that names it counts from now.
assert s.event_tickets("pull_request", {"action": "edited", "pull_request": opened[1], "changes": {"body": {"from": "Closes #1."}}}, "ops") == set()
late = pull("Closes #1", 1)
late[1]["updated_at"] = at(8)
assert fire("pull_request", {"action": "edited", "pull_request": late[1], "changes": {"body": {"from": ""}}},
            [comment("Stopped: x", 5)], [late]) == ["In Progress"]
s.BOARD_TOKEN = ""
assert fire("issues", {"action": "opened", "issue": ISSUE}) == []
print("ok")
