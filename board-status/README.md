# Board status

Sets the Status of tickets on the board [Atafolio](https://github.com/orgs/atafolio/projects/9) from what happens to them, so that nobody has to move a card. Every repo with tickets calls this Action from `.github/workflows/board-status.yml` (the same file everywhere, setup in `atafolio/ops`, `.github/board/README.md`); the Board collector in `atafolio/ops` runs the same rules over all tickets as the safety net.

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

Test: `python3 board-status/test_status.py` (no GitHub calls).
