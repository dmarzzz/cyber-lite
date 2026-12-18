#!/usr/bin/python3
"""Look for private things in every file git would publish. Prints file:line and the kind, never the text itself.

Usage: leakcheck.py [folder]. Set LEAK_WORDS to a file outside the repo with your own words to block, one per line.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

CHECKS = [
    ("key", re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{16,}|\bgh[pousr]_[A-Za-z0-9]{20,}"
        r"|\bgithub_pat_\w{20,}|\bglpat-[\w-]{16,}|\bxox[abeprs]-[\w-]{10,}|\bAKIA[0-9A-Z]{16}\b|\bAIza[\w-]{30,}"
        r"|\bya29\.[\w.-]{20,}|\b\d{8,10}:[A-Za-z0-9_-]{35}\b|\beyJ[\w-]{10,}\.[\w-]{10,}\.|\btskey-[\w-]{10,}")),
    ("password in a URL", re.compile(r"://[^/\s:@\"']+:(?!%s@)[^/\s@\"']+@")),
    ("password", re.compile(
        r"(?i)(?:api[_-]?key|secret|token|passw(?:or)?d|passphrase)[\w-]*[\"']?\s*[:=]\s*[\"'](?!not-a-)[^\"'\s%{}\[\]$]{8,}[\"']")),
    ("email", re.compile(r"(?i)\b(?!git@)(?![\w.+-]*noreply@)[\w.+-]+@(?!users\.noreply\.)[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b")),
    ("IP address", re.compile(r"(?<![\w.])(?!127\.0\.0\.1\b|0\.0\.0\.0\b)(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}"
                              r"(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\w]|\.\d)")),
    ("home folder", re.compile(r"/Users/(?!Shared\b)\w[\w.-]*")),
    ("em dash", re.compile("\u2014")),
]


def main():
    root = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent)
    checks = list(CHECKS)
    if os.environ.get("LEAK_WORDS"):
        words = Path(os.environ["LEAK_WORDS"]).expanduser().read_text(encoding="utf-8").splitlines()
        words = [re.escape(w.strip()) for w in words if w.strip()]
        if words:
            checks.append(("private word", re.compile(r"(?i)(?<!\w)(?:%s)(?!\w)" % "|".join(words))))
    listed = subprocess.run(["git", "-C", str(root), "ls-files", "-coz", "--exclude-standard"],
                            stdout=subprocess.PIPE, check=True).stdout.decode("utf-8", "replace")
    names, hits = sorted(set(n for n in listed.split("\0") if n)), 0
    for name in names:
        path = root / name
        if path.is_symlink():
            text = os.readlink(str(path))
        elif path.is_file():
            text = path.read_bytes().decode("utf-8", "replace")
        else:
            continue  # deleted but not committed yet
        for number, line in enumerate([name] + text.split("\n")):  # line 0 is the file name
            for kind, pattern in checks:
                if pattern.search(line):
                    print("%s:%d: %s" % (name, number, kind))
                    hits += 1
    print("leakcheck: %d files, %d problems" % (len(names), hits))
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
