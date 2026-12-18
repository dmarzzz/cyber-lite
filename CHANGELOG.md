# Changelog

## 0.2.0

Every project in one place, and a backup.

- `lite page` shows every area, project and task on one page. It opens only on your Mac.
- Tasks with a name, the detail, and a note on where things stand. Claude reads the note when the next session starts.
- A project page says what to read first, how to check the work, and what an agent must never do.
- `lite project start` makes a fresh branch, runs the check and opens a task.
- `lite backup` keeps an encrypted copy on your drive, your Mac mini or your own bucket, once a day. It is ready only after a test restore matches.
- Areas you keep apart are now guarded for files too, not only search.

## 0.1.1

Fixes from two test runs of the first version.

- Areas you keep apart stay apart when a folder moves, when an area is renamed, and when you save something inside one.
- Text in a saved memory can no longer make Claude load another file.
- More kinds of keys and passwords are hidden.
- Undo finds its own parts even if you edited the files, moved the kit, or deleted `~/lite`.
- Setup checks your answers before it changes anything, and leaves your own edits alone.
- `lite search-all` replaces `lite search --all`, so Claude has to ask before searching across areas kept apart.

## 0.1.0

Look, import, remember.

- `lite scan` looks at what is already on your Mac and changes nothing.
- The setup conversation decides what to use, read, link or leave alone, then shows every change before making it.
- A correction you give Claude in one folder holds in every folder and every Claude account.
- `lite search` covers your memory, projects and past Claude sessions.
- 25 starter lessons. Delete any you disagree with.
- `lite undo` puts every changed file back.
