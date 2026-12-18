# cyber-lite

Claude Code that remembers how you work, across every project and every Claude account.

```
git clone https://github.com/dmarzzz/cyber-lite ~/cyber-lite && ~/cyber-lite/install
```

Needs a Mac, Claude Code and Apple's command line tools. If the tools are missing, the installer says how to get them.

## What happens

```
  look  ──>  match  ──>  ask  ──>  show  ──>  apply
  reads      use, read,  five      every      after
  only       link or     at most   change     one yes
             leave it                         
```

What you already run always wins. Every question has a "decide later".

## Where things live

```
  ~/cyber-lite     this kit. Code only, from GitHub
  ~/lite           your data. Stays on your Mac
     memory/       one fact per file, plus a short index Claude reads every time
     areas/        your companies and projects, with their own notes
     systems/      what you already run, and how to reach it
     open.md       questions you left for later
     private/      the scan, the search index, backups of changed files
```

It also adds a marked block to the top of each account's `CLAUDE.md`, and one session check, four permission rules and one skill beside it.

## Commands

| | |
|---|---|
| `lite search WORDS` | search memory, projects and past sessions |
| `lite search-all WORDS` | the same, including areas kept apart |
| `lite remember "RULE" --why "REASON"` | save a correction. Claude does this for you |
| `lite doctor --prove` | check it works, by asking a fresh Claude in each account |
| `lite update` | get the newest version |
| `lite undo` | put every changed file back. Run it before deleting either folder |

The command is `~/cyber-lite/bin/lite`. Mostly you just talk to Claude.

## Who can see your data

- Nobody gets a copy from this kit. It has no server and sends nothing anywhere. `~/lite` has no remote, and a check blocks `git push` there.
- **Anthropic receives whatever Claude reads**, as it already does today. No tool that uses Claude can change that.
- Things that look like keys or passwords are hidden before they reach the report or the search index. The match is by pattern, so an unusual one can slip through.
- Areas you keep apart are hidden from each other in search. This prevents mix-ups. It is not a security wall.

## What comes next

Every project on one page with an encrypted backup, then control from your phone, then Gmail and calendar, then goals and a daily review.

## Tests

```
/usr/bin/python3 -m unittest discover -s tests
```
