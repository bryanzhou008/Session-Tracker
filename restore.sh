#!/usr/bin/env bash
# Kept for muscle memory from the original tmux-restore: same as `session-tracker restore`.
exec "$(dirname "$(readlink -f "$0")")/session-tracker" restore "$@"
