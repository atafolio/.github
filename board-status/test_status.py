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

# A broken connection is tried again, a comment is never written twice.
class Answer(io.BytesIO):
    def read(self, *a):
        tried.append(1)
        if len(tried) < 3:
            raise s.http.client.IncompleteRead(b"")
        return b"[1]"


tried, real = [], s.urllib.request.urlopen
s.time.sleep = lambda _: None
s.urllib.request.urlopen = lambda *a, **k: Answer()
assert s.api("repos/x") == [1] and len(tried) == 3
for path, body in (("repos/x/comments", {}), ("repos/x", None)):
    tried = []
    s.urllib.request.urlopen = lambda *a, **k: (_ for _ in ()).throw(tried.append(1) or ConnectionResetError())
    try:
        s.api(path, body)
        raise AssertionError("not refused")
    except s.Refused as e:
        assert "no answer" in str(e) and len(tried) == (1 if body is not None else 3)
s.urllib.request.urlopen = real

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

# The scheduled run over all tickets.
assert s.settled({"updated_at": at(5)}, card("Todo", 5)) and not s.settled({"updated_at": at(6)}, card("Todo", 5))
assert not s.settled({"updated_at": at(1)}, card("Backlog", 9, 9)) and not s.settled({"updated_at": at(1)}, card(None))


def sweep(items, comments, has_card, public=False, dry=False, broken=()):
    """Runs over repo "secret-repo"; items: its issues, has_card: {number: card}. Gives (exit code, output, set, added)."""
    done, put = [], []

    def api(path, body=None, token=None):
        name = path.split("?")[0]
        if name.endswith("/repos"):
            return [{"name": "secret-repo", "has_issues": True}, {"name": "old", "has_issues": True, "archived": True}]
        if name.endswith("/comments"):
            number = int(name.split("/")[-2])
            if number in broken:
                raise s.Refused(f"{name}: HTTP 404 secret answer")
            return comments[number]
        assert name == "repos/atafolio/secret-repo/issues", name
        return items if "state=open" in path else []

    def add(b, issue_id):
        put.append(issue_id)
        has_card[int(issue_id[1:])] = card("Backlog", 9, 9)

    keep = s.api, s.board, s.cards, s.add_card, s.set_status, s.PUBLIC_LOG, s.BOARD_TOKEN
    s.api, s.board = api, lambda: {"workflows": ["w"]}
    s.cards = lambda q: [("secret-repo", n, c) for n, c in has_card.items()] if "is:open" in q else []
    s.add_card, s.set_status, s.PUBLIC_LOG, s.BOARD_TOKEN = add, lambda b, c, to: done.append(to), public, "board"
    os.environ["DRY_RUN"] = "true" if dry else ""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = s.run_all()
    s.api, s.board, s.cards, s.add_card, s.set_status, s.PUBLIC_LOG, s.BOARD_TOKEN = keep
    return code, out.getvalue(), done, put


def issue(number, updated, comments=1):
    return {"number": number, "node_id": f"I{number}", "state": "open", "comments": comments, "updated_at": at(updated)}


two = [issue(1, 8), issue(2, 3)]
said = {1: [comment("Waiting: the owner", 8)], 2: [comment("Claim: x", 3)]}
code, text, done, put = sweep(two, said, {1: card("In Progress", 5)})
assert (code, done, put) == (0, ["Waiting", "In Progress"], ["I2"]), "a new comment moves the card, a ticket without card gets one"
assert "secret-repo#1: In Progress -> Waiting" in text
code, text, done, put = sweep(two, said, {1: card("In Progress", 5)}, dry=True)
assert (code, done, put) == (0, [], []) and "1 to add, 1 to change" in text
code, text, done, put = sweep(two, said, {1: card("In Progress", 5), 2: card("Todo", 5)}, public=True, broken=(1,))
assert (code, done, put) == (1, [], []) and "::error::HTTP 404" in text and "secret" not in text and "#" not in text
print("ok")
