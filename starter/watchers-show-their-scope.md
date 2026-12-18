---
name: watchers-show-their-scope
description: Make every monitor print what it is watching on its first pass, and report errors and empty matches.
type: lesson
source: starter
---

A background watcher must say at the start what it found to watch, and must speak up when its query fails or matches nothing.

**Why:** A broken watcher and a quiet system look the same from outside, so silence proves nothing.

**How to apply:** Run the query once in the foreground and read the result before relying on it. Keep its error output visible. Tell the user something is being watched only after seeing the watcher find it.
