#!/usr/bin/env bash
# UserPromptSubmit hook — injects STATUS.md into first message of each session.
# This makes Claude resume where it left off with zero manual effort.
#
# Setup: set WORKSPACE to the absolute path of your claude-os-dashboard clone.
# Then add this hook to .claude/settings.json under "UserPromptSubmit".
set -euo pipefail

WORKSPACE="${CLAUDE_OS_WORKSPACE:-$(cd "$(dirname "$0")/.." && pwd)}"
STATUS_FILE="$WORKSPACE/memory/STATUS.md"

# Only inject once per session (scope by parent PID)
SESSION_FLAG="/tmp/claude-os-status-$(ps -o ppid= -p $$ | tr -d ' ')"

if [ -f "$SESSION_FLAG" ]; then
    # Already injected this session — pass through silently
    cat
    exit 0
fi

touch "$SESSION_FLAG"

INPUT=$(cat)

if [ ! -f "$STATUS_FILE" ]; then
    echo "$INPUT"
    exit 0
fi

# Inject STATUS.md content as auto-context prefix in the hook payload
python3 -c "
import json, sys

input_str = sys.stdin.read()
try:
    input_data = json.loads(input_str)
except Exception:
    sys.stdout.write(input_str)
    sys.exit(0)

try:
    with open('$STATUS_FILE', encoding='utf-8') as f:
        status = f.read()
except Exception:
    sys.stdout.write(input_str)
    sys.exit(0)

if isinstance(input_data.get('message'), dict):
    original = input_data['message'].get('content', '')
    prefix_text = f'[AUTO-CONTEXT from STATUS.md]\n{status}\n[END AUTO-CONTEXT]\n\n'
    if isinstance(original, str):
        input_data['message']['content'] = prefix_text + original
    elif isinstance(original, list):
        prefix = {'type': 'text', 'text': prefix_text}
        input_data['message']['content'] = [prefix] + original

print(json.dumps(input_data))
" <<< "\$INPUT" 2>/dev/null || echo "\$INPUT"
