"""Fetch origin and fast-forward the clean checkout of main. Never change a work branch."""

from pathlib import Path
import subprocess
import sys


def git(*args, cwd=None):
    return subprocess.check_output(["git", *args], cwd=cwd).decode("utf-8").strip()


def main():
    git("fetch", "--prune", "origin")
    worktrees = git("worktree", "list", "--porcelain", "-z")
    for record in worktrees.split("\0\0"):
        fields = record.split("\0")
        if "branch refs/heads/main" not in fields:
            continue
        path = Path(fields[0].removeprefix("worktree "))
        if git("status", "--porcelain", cwd=path):
            raise ValueError(f"Local changes in {path}. Fetch completed; resolve them before pulling.")
        existing = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "HEAD"],
                                  cwd=path, stdout=subprocess.DEVNULL, check=False)
        if existing.returncode not in (0, 1):
            raise ValueError(f"Unable to resolve HEAD in {path}.")
        ahead = int(git("rev-list", "--count", "origin/main..HEAD", cwd=path)) if existing.returncode == 0 else 0
        if ahead:
            raise ValueError(f"Local main has {ahead} unpublished commit(s). Inspect them before syncing.")
        git("pull", "--ff-only", "origin", "main", cwd=path)
        print(f"main at {git('rev-parse', 'HEAD', cwd=path)} in {path}")
        return
    raise ValueError("No checkout of main was found. Fetch completed.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
