#!/usr/bin/env python3
"""Sets the Status of tickets on the Atafolio board from what happens to them. Rules: README.md here.

    status.py event   the ticket(s) of the GitHub event that started the workflow (GITHUB_EVENT_PATH)
    status.py all     every ticket of every repo, also one that has no card yet; with DRY_RUN=true it changes nothing

With PUBLIC_LOG=true the output holds numbers only: no repository, no ticket, no answer of GitHub.

BOARD_TOKEN reads issues and writes the board. REPO_TOKEN (event only) reads the pull requests of the own repo.
Comment and pull request text is foreign input: it is only matched here, never handed to a shell.
Standard library only, so the Action installs nothing.
"""

import datetime as dt
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

ORG, BOARD = "atafolio", 9
BOARD_TOKEN, REPO_TOKEN = os.environ.get("BOARD_TOKEN", ""), os.environ.get("REPO_TOKEN", "")
PUBLIC_LOG = os.environ.get("PUBLIC_LOG", "") == "true"
MEMBERS = ("OWNER", "MEMBER", "COLLABORATOR")
WORDS = {"claim": "In Progress", "waiting": "Waiting", "stopped": "Todo"}
SIGNAL = re.compile(r"\s*(claim|waiting|stopped):", re.I)
TARGET = rf"(?:https://github\.com/{ORG}/([\w.-]+)/issues/|(?:{ORG}/([\w.-]+))?#)(\d+)\b"
CLOSES = re.compile(rf"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+{TARGET}", re.I)
NAMES_TICKET = re.compile(rf"\b(?:part of|refs?):?\s+{TARGET}|\bno ticket:", re.I)
NOT_TEXT = re.compile(r"<!--.*?-->|```.*?```|`[^`\n]*`", re.S)
AUTOMATIC = dt.timedelta(seconds=60)  # Backlog set this soon after the card was made is the board's own workflow
RECENT = dt.timedelta(days=14)  # how far back the safety net looks for closed pull requests
REMINDER = """This pull request names no ticket, so the work on it is not visible on the board.

Add `Closes #<n>` to the description, or `Part of #<n>` when the ticket stays open. If it needs no ticket, write `No ticket: <reason>` there.

---
_Written by the Action Board status_"""


class Refused(Exception):
    pass


def detail(text):
    """Prints what names a repository or a ticket, unless anybody can read the log."""
    if not PUBLIC_LOG:
        print(text)


def problem(where, error):
    kind = re.search(r"HTTP \d+|GraphQL|no answer", str(error))
    print(f"::error::{kind[0] if kind else 'refused'}" if PUBLIC_LOG else f"::error::{where}: {error}")


def api(path, body=None, token=None):
    request = urllib.request.Request(
        f"https://api.github.com/{path}", data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token or BOARD_TOKEN}", "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json", "User-Agent": "atafolio-board-status"})
    # Everything but a written comment can be asked again: the board's own changes set the same value a second time.
    tries = 3 if body is None or path == "graphql" else 1
    for left in reversed(range(tries)):
        try:
            with urllib.request.urlopen(request, timeout=30) as r:
                return json.loads(r.read().decode() or "null")
        except urllib.error.HTTPError as e:
            if e.code < 500 or not left:
                raise Refused(f"{path.split('?')[0]}: HTTP {e.code} {e.read().decode(errors='replace')[:300]}") from None
        except (OSError, http.client.HTTPException) as e:  # the connection broke, also in the middle of an answer
            if not left:
                raise Refused(f"{path.split('?')[0]}: no answer ({type(e).__name__})") from None
        time.sleep(5)


def gql(query, **variables):
    answer = api("graphql", {"query": query, "variables": variables})
    if answer.get("errors"):
        raise Refused("GraphQL: " + "; ".join(e.get("message", "") for e in answer["errors"]))
    return answer["data"]


def pages(path, token=None):
    found, page = [], 1
    while True:
        part = api(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}", token=token)
        found += part
        if len(part) < 100:
            return found
        page += 1


def when(text):
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


# What happened to a ticket

def closes(pull, repo):
    """The tickets a pull request closes when it is merged, as (repo, number)."""
    text = NOT_TEXT.sub(" ", pull.get("body") or "")
    return {((m[1] or m[2] or repo).lower(), int(m[3])) for m in CLOSES.finditer(text)}


def names_ticket(pull, repo):
    return bool(closes(pull, repo) or NAMES_TICKET.search(NOT_TEXT.sub(" ", pull.get("body") or "")))


def signals(ticket, comments, pulls):
    """[(time, status, reason)] of one open ticket; pulls: [(repo, pull request as the issues API returns it)]."""
    found = []
    for c in comments:
        m = SIGNAL.match(c.get("body") or "")
        if m and c.get("author_association") in MEMBERS:
            found.append((when(c["created_at"]), WORDS[m[1].lower()], f"comment {m[1]}:"))
    mine = [(r, p) for r, p in pulls if p.get("author_association") in MEMBERS and ticket in closes(p, r)]
    still_open = any(p["state"] == "open" for _, p in mine)
    for r, p in mine:
        if p["state"] == "open":
            found.append((when(p["created_at"]), "In Progress", f"open pull request {r}#{p['number']}"))
        elif not (p.get("pull_request") or {}).get("merged_at") and not still_open:
            found.append((when(p["closed_at"]), "Todo", f"pull request {r}#{p['number']} closed without merge"))
    return sorted(found)


def by_board(card):
    """Whether the board's own workflow set the Backlog when the card was made."""
    return card["status"] == "Backlog" and card["updated"] - card["created"] <= AUTOMATIC


def settled(issue, card):
    """Whether nothing happened to the ticket since its Status was set, so that its comments need no reading."""
    return bool(card["status"]) and not by_board(card) and when(issue["updated_at"]) <= card["updated"]


def decide(is_open, found, card, live=False):
    """(status, reason) the card should get, or None to leave it. A Status set by hand after the last event stays;
    live means that the last event just happened."""
    now = card["status"]
    if not is_open:
        return None if now == "Done" else ("Done", "closed")
    last = found[-1] if found else None
    if last and now and not live:
        if last[0] <= card["updated"] and not by_board(card):
            last = None
    if last:
        return None if last[1] == now else last[1:]
    if now in (None, "Done"):
        return "Backlog", "no status" if now is None else "open again"
    return None


# The board

CARD = """id createdAt status: fieldValueByName(name: "Status") { ... on ProjectV2ItemFieldSingleSelectValue { name updatedAt } }"""


def card_of(item):
    status = item.get("status") or {}
    return {"id": item["id"], "created": when(item["createdAt"]), "status": status.get("name"),
            "updated": when(status["updatedAt"]) if status.get("updatedAt") else None}


def board():
    p = gql("""query($o: String!, $n: Int!) { organization(login: $o) { projectV2(number: $n) { id
               field(name: "Status") { ... on ProjectV2SingleSelectField { id options { id name } } }
               workflows(first: 20) { nodes { name enabled } } } } }""", o=ORG, n=BOARD)["organization"]["projectV2"]
    if p is None:
        raise Refused(f"board {BOARD} not found, or the token may not read it")
    return {"id": p["id"], "field": p["field"]["id"], "options": {o["name"]: o["id"] for o in p["field"]["options"]},
            "workflows": [w["name"] for w in p["workflows"]["nodes"] if w["enabled"]]}


def add_card(b, issue_id):
    """The card of an issue; an existing card is returned unchanged."""
    return card_of(gql(f"""mutation($p: ID!, $c: ID!) {{ addProjectV2ItemById(input: {{projectId: $p, contentId: $c}}) {{
                           item {{ {CARD} }} }} }}""", p=b["id"], c=issue_id)["addProjectV2ItemById"]["item"])


def set_status(b, card, status):
    if status not in b["options"]:
        raise Refused(f"the board has no status '{status}'")
    gql("""mutation($p: ID!, $i: ID!, $f: ID!, $o: String!) { updateProjectV2ItemFieldValue(input: {projectId: $p,
           itemId: $i, fieldId: $f, value: {singleSelectOptionId: $o}}) { projectV2Item { id } } }""",
        p=b["id"], i=card["id"], f=b["field"], o=b["options"][status])


def cards(query):
    """[(repo, number, card)] of the tickets that match a board filter."""
    found, after = [], None
    while True:
        items = gql(f"""query($o: String!, $n: Int!, $q: String!, $a: String) {{ organization(login: $o) {{ projectV2(number: $n) {{
                        items(first: 100, query: $q, after: $a) {{ pageInfo {{ hasNextPage endCursor }} nodes {{ {CARD}
                        content {{ ... on Issue {{ number repository {{ name }} }} }} }} }} }} }} }}""",
                    o=ORG, n=BOARD, q=query, a=after)["organization"]["projectV2"]["items"]
        found += [(n["content"]["repository"]["name"].lower(), n["content"]["number"], card_of(n))
                  for n in items["nodes"] if (n.get("content") or {}).get("number")]
        if not items["pageInfo"]["hasNextPage"]:
            return found
        after = items["pageInfo"]["endCursor"]


# The two ways to run

def event_tickets(name, event, repo):
    """The tickets an event is about."""
    if name in ("issues", "issue_comment"):
        return {(repo, event["issue"]["number"])}
    pull = event["pull_request"]
    if pull.get("author_association") not in MEMBERS:
        return set()
    if event["action"] == "edited":  # only what the edit added or removed, else every edit would end a Waiting
        before = ((event.get("changes") or {}).get("body") or {}).get("from")
        return set() if before is None else closes(pull, repo) ^ closes({"body": before}, repo)
    return closes(pull, repo)


def run_event():
    name = os.environ["GITHUB_EVENT_NAME"]
    repo = os.environ["GITHUB_REPOSITORY"].split("/")[1].lower()
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
        event = json.load(f)
    if name == "pull_request" and event["action"] == "opened" and not names_ticket(event["pull_request"], repo):
        api(f"repos/{ORG}/{repo}/issues/{event['pull_request']['number']}/comments", {"body": REMINDER}, REPO_TOKEN)
        print("no ticket named, reminder written")
    if not BOARD_TOKEN:
        print("no board token here, the scheduled run sets the Status")
        return 0
    tickets = event_tickets(name, event, repo)
    if not tickets:
        print("nothing to do")
        return 0
    b = board()
    pulls = [(repo, p) for p in api(f"repos/{ORG}/{repo}/issues?state=all&sort=updated&per_page=100", token=REPO_TOKEN)
             if "pull_request" in p]
    if name == "pull_request" and event["action"] in ("edited", "reopened"):
        # The ticket was named or the work taken up again now, not when the pull request was opened.
        pulls = [(r, p | {"created_at": p["updated_at"]} if p["number"] == event["pull_request"]["number"] else p) for r, p in pulls]
    failed = 0
    for r, number in sorted(tickets):
        try:
            issue = api(f"repos/{ORG}/{r}/issues/{number}")
            if "pull_request" in issue:
                continue
            card = add_card(b, issue["node_id"])
            for _ in range(5):  # a new card: let the board's own "Item added -> Backlog" run first, else it wins
                if card["status"]:
                    break
                time.sleep(3)
                card = add_card(b, issue["node_id"])
            comments = pages(f"repos/{ORG}/{r}/issues/{number}/comments") if issue["comments"] else []
            to = decide(issue["state"] == "open", signals((r, number), comments, pulls), card, live=name != "issues")
            if to:
                set_status(b, card, to[0])
            print(f"{r}#{number}: {card['status']} -> {to[0]} ({to[1]})" if to else f"{r}#{number}: stays {card['status']}")
        except Refused as e:
            print(f"::error::{r}#{number}: {e}")
            failed += 1
    return 1 if failed else 0


def run_all():
    if not BOARD_TOKEN:
        print("::error::BOARD_TOKEN is missing")
        return 1
    dry = os.environ.get("DRY_RUN", "") == "true"
    b = board()
    detail(f"workflows of the board: {', '.join(b['workflows'])}")
    since = (dt.datetime.now(dt.timezone.utc) - RECENT).strftime("%Y-%m-%dT%H:%M:%SZ")
    issues, pulls, failed = {}, [], 0
    for repo in [r["name"] for r in pages(f"orgs/{ORG}/repos") if r.get("has_issues") and not r.get("archived")]:
        try:
            for i in pages(f"repos/{ORG}/{repo}/issues?state=open") + pages(f"repos/{ORG}/{repo}/issues?state=closed&since={since}"):
                if "pull_request" in i:
                    pulls.append((repo.lower(), i))
                elif i["state"] == "open":
                    issues[(repo.lower(), i["number"])] = i
        except Refused as e:
            problem(repo, e)
            failed += 1
    print(f"{len(issues)} open tickets, {len(pulls)} pull requests read")
    changed = added = 0
    opened = cards("is:issue is:open")
    for r, number in sorted(set(issues) - {(r, n) for r, n, _ in opened}):
        detail(f"{r}#{number}: no card yet")
        added += 1
        if not dry:
            try:
                add_card(b, issues[(r, number)]["node_id"])
            except Refused as e:
                problem(f"{r}#{number}", e)
                failed += 1
    if added and not dry:
        time.sleep(10)  # the board's own "Item added -> Backlog" runs first, else it wins
        opened = cards("is:issue is:open")
    work = [(r, n, c, True) for r, n, c in opened] + \
           [(r, n, c, False) for r, n, c in cards("is:issue is:closed -status:Done")]
    for r, number, card, is_open in work:
        issue = issues.get((r, number))
        if is_open and issue is None:
            continue  # its repo could not be read, or it was closed a moment ago
        try:
            read = is_open and issue["comments"] and not settled(issue, card)
            comments = pages(f"repos/{ORG}/{r}/issues/{number}/comments") if read else []
            to = decide(is_open, signals((r, number), comments, pulls), card)
            if to:
                detail(f"{r}#{number}: {card['status']} -> {to[0]} ({to[1]})")
                changed += 1
                if not dry:
                    set_status(b, card, to[0])
        except Refused as e:
            problem(f"{r}#{number}", e)
            failed += 1
    print(f"{added} {'to add' if dry else 'added'}, {changed} {'to change' if dry else 'changed'}, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(run_all() if sys.argv[1:] == ["all"] else run_event())
    except Refused as e:
        problem("stopped", e)
        sys.exit(1)
