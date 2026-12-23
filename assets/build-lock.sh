#!/usr/bin/env bash
# Serialize memory-heavy builds across all worktrees of one repository.
# The lock file lives in the shared git dir, so every worktree sees the same lock.
# Usage: .coordination/build-lock.sh <command...>
set -euo pipefail
lock="$(git rev-parse --git-common-dir)/build.lock"
exec python3 -c 'import fcntl, os, sys
f = open(sys.argv[1], "w")
fcntl.flock(f, fcntl.LOCK_EX)  # released automatically when the process exits
os.execvp(sys.argv[2], sys.argv[2:])' "$lock" "$@"
