#!/bin/sh
# Claude Code runs this before each shell command. Only a worker start needs modelier.
input=$(cat)
case $input in
  *worker-start*) ;;
  *) exit 0 ;;
esac
if command -v modelier >/dev/null 2>&1; then
  printf '%s\n' "$input" | modelier hook claude-code && exit 0
  reason='the check failed'
else
  reason='the command modelier is not installed'
fi
# An error never stops the command, but it must not stay hidden.
printf '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "modelier: not checked: %s"}}\n' "$reason"
