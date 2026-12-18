"""Runs when a Claude session starts. Broken things first, then this area's notes. Silent when there is nothing to say."""
import json
import sys


def main():
    try:
        from . import core, doctor, memory
        try:
            cwd = json.load(sys.stdin).get("cwd") or ""
        except (ValueError, AttributeError):
            cwd = ""
        lines = ["cyber-lite needs fixing: " + p for p in doctor.problems()[:3]]
        area = memory.area_for(cwd) if cwd else None
        if area:
            notes = memory.area_index(area)
            if notes:
                room = 8 - len(lines)
                lines.append("This folder is part of %s. Its notes are in %s/areas/%s/memory:"
                             % (area["name"], core.tilde(core.data()), area["slug"]))
                lines += notes[:room]
                if len(notes) > room:
                    lines.append("%d more: lite search" % (len(notes) - room))
        if lines:
            print("\n".join(l[:300] for l in lines[:10]))
    except Exception:  # a broken hook must never get in the way of a session
        pass
    return 0
