#!/bin/sh
# Claude Code runs this before each shell command. Only a worker start needs modelier.
input=$(cat)
case $input in
  *orchestration*worker-start*) ;;
  *) exit 0 ;;
esac
if ! command -v modelier >/dev/null 2>&1; then
  reason='the command modelier is not installed'
elif output=$(printf '%s\n' "$input" | modelier hook claude-code 2>/dev/null); then
  [ -z "$output" ] || printf '%s\n' "$output"
  exit 0
else
  reason='the check failed'
fi
# An error never stops the command, but it must not stay hidden.
printf '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "modelier: not checked: %s"}}\n' "$reason"
