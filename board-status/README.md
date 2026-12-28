# Board status

Sets the Status of tickets on the board [Atafolio](https://github.com/orgs/atafolio/projects/9) from what happens to them, so that nobody has to move a card. The workflow [Board](../.github/workflows/board.yml) in this repo goes over the tickets of all repos every ten minutes, also puts missing ones on the board, and needs nothing in the other repos. It runs here because GitHub's machines are free for a public repo. Each run starts the next one after the wait timer of the environment `ten-minutes` (Settings, Environments), because GitHub starts scheduled runs hours late; the schedule only begins the chain again when it broke.

A repo can call this Action itself as well (`.github/workflows/board-status.yml`): with the secret `BOARD_ADD_TOKEN` its tickets move at once, without it the Action only writes the reminder described below.

| Status | Meaning | Set by |
|---|---|---|
| Backlog | not planned yet | a new or reopened ticket |
| Todo | ready to start | comment `Stopped: <where it stands>`; its pull request closed without a merge. Otherwise only the owner plans a ticket into Todo |
| In Progress | claimed by one chat | comment `Claim: <branch>`; a pull request with `Closes #<n>` opened |
| Waiting | waiting on the owner, a customer, partner or third party | comment `Waiting: <for whom and what>`, also when it is the owner. The claim stays valid; back with a new `Claim:` |
| Done | merged or accepted | the ticket is closed (workflow of the board) |

- The word stands at the start of the comment. Only comments and pull requests of members of the organization count.
- The newest event wins. A Status set by hand on the board stays until the next event.
- A new pull request that names no ticket gets one comment asking for it. `Part of #<n>` or `No ticket: <reason>` in the description is an answer too.
- Comment and pull request text is foreign input: `status.py` reads it from the API or the event file, the workflows never put it into a command.

- This repo is public, and so are its logs: the scheduled run prints numbers only, never a repo, a ticket or an answer of GitHub (`PUBLIC_LOG`). To see names, run `status.py all` with `DRY_RUN=true` elsewhere.
- The token is the secret `BOARD_ADD_TOKEN` (Issues: read, Projects: read and write). Pull requests from forks do not get it, and the workflow runs only the code on `main`.

Test: `python3 board-status/test_status.py` (no GitHub calls).
