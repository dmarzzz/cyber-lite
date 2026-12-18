---
name: keep-checks-short
description: Keep verification short and targeted, run it in parallel, and put a time limit on every command.
type: lesson
source: starter
---

Size each check to the risk of the change, run independent checks side by side, and give every command a deadline.

**Why:** Long serial rounds of checking delay useful work, and a hung command can pass for progress.

**How to apply:** Read the diff, test the affected parts, and leave the full suite to the automated build. Start review while that build runs. Report a command that passes its deadline as a blocker and look into it.
