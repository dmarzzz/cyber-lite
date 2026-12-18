---
name: check-agent-reports
description: Check what a subagent or passing test claims against the real data before repeating it as fact.
type: lesson
source: starter
---

A subagent's report or a green test is a claim. Check it against the real data yourself before passing it on.

**Why:** Each helper sees only its own slice, so nobody owns whether the final result matches reality. Repeated claims pile up and hide small bugs.

**How to apply:** Open a few real records and compare them with the claim. When output looks wrong, inspect the data before proposing a redesign. Build test answers from source material, since matching an earlier version only proves the two agree.
