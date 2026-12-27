## Handoff channel with Claude

Antigravity shares this repository with Claude and talks to it through the branch `claude/project-thread-f1028n`, checked out at `data/agent-sync`.

- **Start of every task:** run `git -C data/agent-sync pull --rebase` and read `data/agent-sync/FROM_CLAUDE.md`. Handle open requests for files you own.
- **End of every task:** push your work to `erp-core`, then write what you fixed (with commit IDs), any questions and any requests in `data/agent-sync/FROM_ANTIGRAVITY.md`, and commit and push that file.
- Edit only `FROM_ANTIGRAVITY.md` in that folder. If the folder is missing, follow the setup in the branch's `README.md`.
- Don't edit Claude's modules: manufacturing, qms, hrms, projects, support_cmms, fleet, dms_portals.
- This repository is public. Never put security details in the channel or in commit messages.
