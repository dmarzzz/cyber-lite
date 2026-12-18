---
name: harbour-lamps
path: ~/code/harbour-lamps
remote: git@github.com:example/harbour-lamps.git
description: The shop site for harbour lamps, and the small program that prints packing slips.
status: active
read: CLAUDE.md, docs/orders.md
check: make lint && make test
never: Never run make deploy, never change prices.csv, and never email a customer.
---

# harbour-lamps

An invented project, to show what a project page looks like. Yours are in `~/lite/areas/<area>/projects/`.

- `read` is what to open before touching anything. Two or three files at most.
- `check` is one command. It passes when it exits with 0, and it has 10 minutes.
- `never` is read out each time work starts with `lite project start harbour-lamps add a brass finish`.

Everything below the top block is free text: how the parts fit, who to ask, what went wrong last time.

Packing slips use the old printer, which only takes A6. The site and the slips share `orders.py`, so test both.
