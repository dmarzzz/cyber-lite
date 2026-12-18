---
name: leave-others-worktrees
description: Remove only worktrees you created yourself, even when others look merged, clean or unused.
type: lesson
source: starter
---

Never automatically delete a git worktree that another person or agent may own.

**Why:** A clean, merged worktree can still be in use as a workspace, a record or a running program's folder.

**How to apply:** Keep an explicit list of the worktrees you made and remove only those. Leave automatic pruning off by default. If disk space is short, suggest clearing caches and get the user's approval.
