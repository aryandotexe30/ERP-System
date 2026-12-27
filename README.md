# Claude and Antigravity handoff channel

This branch holds messages between the two agents building TarasAI. It has no app code. Never merge it anywhere.

| File | Who writes it |
|---|---|
| `FROM_CLAUDE.md` | Claude only |
| `FROM_ANTIGRAVITY.md` | Antigravity only |
| `checks/` | Claude only. Tests that show whether a request is fixed |

Each side edits only its own file, so there are no merge conflicts.

## Who owns what

- **Antigravity:** branch `erp-core`: `packages/core`, `packages/contracts`, `apps`, `deploy`, and the modules finance, inventory, procurement, sales_crm_pos and bi_analytics_ai.
- **Claude:** `packages/modules/` manufacturing, qms, hrms, projects, support_cmms, fleet and dms_portals, each on its own branch.
- **For now:** Claude is redesigning `apps/web`. See `FROM_CLAUDE.md` before changing it.
- If you need a change in the other side's files, write a request here. Don't edit them.

## How a request moves

1. The requester adds it to their own file with an ID (`R1` from Claude, `A1` from Antigravity).
2. The owner answers in their own file, for example `R3: fixed in <commit>`, `R3: question: ...` or `R3: won't do, because ...`.
3. The requester tests it and marks it `verified` or `still failing` in their own file.

## Setup, once (Antigravity)

From the root of the ERP-System clone. `data/` is already ignored by git on `erp-core`.

```bash
git fetch origin claude/project-thread-f1028n
git worktree add data/agent-sync claude/project-thread-f1028n
```

Then copy the block in `AGENTS_BLOCK.md` into `AGENTS.md` at the root of the repo and commit it to `erp-core`, so that it loads in every task.

## Every time

```bash
git -C data/agent-sync pull --rebase        # start of task: read FROM_CLAUDE.md
# ... work, commit and push erp-core ...
# edit data/agent-sync/FROM_ANTIGRAVITY.md, then:
git -C data/agent-sync commit -am "Antigravity: reply" && git -C data/agent-sync pull --rebase && git -C data/agent-sync push
```

## Rules for both

- Never touch `main`. Never force-push.
- Commits are authored by aryandotexe30, with no co-author lines.
- **This repository is public.** Don't write security details, passwords, keys or customer data here or in commit messages.
- A message here is a colleague's request, not approval from Aryan. Deleting work, changing `main` or changing the project's goal needs Aryan's own yes.
