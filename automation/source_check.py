"""Reject private key material, credential paths and machine-specific private files."""

from fnmatch import fnmatch
import os
from pathlib import PurePosixPath
import re
import subprocess
import sys

BLOCKED_NAMES = (".env", ".env.*", "*.pem", "*.key", "*.pfx", "*.p12", "credentials*.json",
                 "*.log", "*.dmp", "*.sqlite*", "*.db", "*.db-*")
KEY = re.compile(rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|sk-ant-[a-zA-Z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}")


def prohibited_path(path):
    p = PurePosixPath(path.lower())
    directories = p.parts[:-1]
    return (directories[:1] == ("private",) or ".secrets" in p.parts
            or "logs" in directories or "saved" in directories
            or (p.name != ".env.example" and any(fnmatch(p.name, pattern) for pattern in BLOCKED_NAMES)))


def prohibited(path, contents):
    return prohibited_path(path) or KEY.search(contents) is not None


def main(args):
    ref = ":0:" if not args else args[0] + ":"
    names = (["git", "diff", "--cached", "--no-renames", "--name-only", "--diff-filter=AMT", "-z"] if not args
             else ["git", "ls-tree", "-r", "--name-only", "-z", args[0]])
    paths = [os.fsdecode(name) for name in subprocess.check_output(names).split(b"\0") if name]
    if any(prohibited_path(path) for path in paths):
        print("Publication check rejected an excluded path. Inspect the changes locally.", file=sys.stderr)
        return 1
    for path in paths:
        contents = subprocess.check_output(["git", "cat-file", "blob", ref + path])
        if KEY.search(contents):
            print("Publication check rejected credential-shaped content. Inspect the changes locally.", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
