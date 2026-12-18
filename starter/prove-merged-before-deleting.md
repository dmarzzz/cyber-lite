---
name: prove-merged-before-deleting
description: Before deleting a branch or local changes, prove the content is on main and save a way back.
type: lesson
source: starter
---

Confirm that the actual content has reached the main branch before cleaning up a repository.

**Why:** Squash merges can make finished work look unmerged, and a casual cleanup request can cover work that exists nowhere else.

**How to apply:** Replay the changes onto a fresh copy of main and see whether any difference remains. Save a stash, tag or copy first, including untracked files. Ask before deleting remote branches.
