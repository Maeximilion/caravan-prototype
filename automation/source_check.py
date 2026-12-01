"""Reject private key material, credential paths and machine-specific private files."""

from fnmatch import fnmatch
from pathlib import PurePosixPath
import re
import subprocess
import sys

BLOCKED_NAMES = (".env", ".env.*", "*.pem", "*.key", "*.pfx", "*.p12", "credentials*.json", "*.dmp", "*.sqlite*", "*.db", "*.db-*")
KEY = re.compile(rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|sk-ant-[a-zA-Z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}")


def prohibited(path, contents):
    p = PurePosixPath(path.lower())
    if ".secrets" in p.parts or (p.name != ".env.example" and any(fnmatch(p.name, pattern) for pattern in BLOCKED_NAMES)):
        return True
    return KEY.search(contents) is not None


def main(args):
    ref = ":" if not args else args[0] + ":"
    names = (["git", "diff", "--cached", "--name-only", "--diff-filter=ACMRT", "-z"] if not args
             else ["git", "ls-tree", "-r", "--name-only", "-z", args[0]])
    for encoded in subprocess.check_output(names).split(b"\0"):
        if not encoded:
            continue
        name = encoded.decode()
        blob = subprocess.check_output(["git", "show", ref + name])
        if prohibited(name, blob):
            print("Publication check rejected a credential-shaped value or excluded path. Inspect staged changes locally.", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
