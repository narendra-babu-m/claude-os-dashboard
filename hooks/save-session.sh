#!/usr/bin/env bash
# Stop hook — saves timestamped session journal to memory/sessions/
# and writes a compact STATUS.md (fast next-session resume token).
#
# Setup: set WORKSPACE to the absolute path of your claude-os-dashboard clone.
# Then add this hook to .claude/settings.json under "Stop".
set -euo pipefail

WORKSPACE="${CLAUDE_OS_WORKSPACE:-$(cd "$(dirname "$0")/.." && pwd)}"
SESSIONS_DIR="$WORKSPACE/memory/sessions"
STATUS_FILE="$WORKSPACE/memory/STATUS.md"
TIMESTAMP=$(date '+%Y-%m-%d-%H-%M')

INPUT=$(cat)

# Extract transcript path from hook payload
TRANSCRIPT_PATH=$(echo "$INPUT" | python3 -c "
import json, sys
try:
    data = json.load(sys.stdin)
    print(data.get('transcript_path', ''))
except:
    print('')
" 2>/dev/null || true)

# Derive topic slug from first user message
TOPIC="session"
if [ -n "$TRANSCRIPT_PATH" ] && [ -f "$TRANSCRIPT_PATH" ]; then
    TOPIC=$(python3 -c "
import json, sys, re
try:
    with open('$TRANSCRIPT_PATH') as f:
        lines = f.readlines()
    for line in lines:
        try:
            msg = json.loads(line)
            if msg.get('type') == 'human':
                content = msg.get('message', {}).get('content', '')
                if isinstance(content, list):
                    content = ' '.join(c.get('text','') for c in content if isinstance(c,dict))
                topic = re.sub(r'[^a-z0-9\-]', '', content[:50].lower().replace(' ', '-'))
                print(topic[:40] or 'session')
                break
        except:
            continue
except:
    print('session')
" 2>/dev/null || echo "session")
fi

mkdir -p "$SESSIONS_DIR"
SESSION_FILE="$SESSIONS_DIR/${TIMESTAMP}-${TOPIC}.md"

# ── 1. Write full session journal ──────────────────────────────────────────
cat > "$SESSION_FILE" << HEADER
# Session: $TIMESTAMP
**Topic**: $TOPIC

## Summary
<!-- Claude: update this section at start of next session -->

## Key Points Discussed

## Decisions Made

## Code / Commands Used

## Follow-up Actions

---
HEADER

if [ -n "$TRANSCRIPT_PATH" ] && [ -f "$TRANSCRIPT_PATH" ]; then
    echo "" >> "$SESSION_FILE"
    echo "## Transcript Digest" >> "$SESSION_FILE"
    python3 - "$TRANSCRIPT_PATH" >> "$SESSION_FILE" 2>/dev/null << 'PYEOF'
import json, sys

path = sys.argv[1]
try:
    with open(path) as f:
        lines = f.readlines()
    entries = []
    for line in lines:
        try:
            msg = json.loads(line)
            if msg.get('type') in ('human', 'assistant'):
                role = msg['type'].upper()
                content = msg.get('message', {}).get('content', '')
                if isinstance(content, list):
                    text = ' '.join(
                        c.get('text', '') for c in content
                        if isinstance(c, dict) and c.get('type') == 'text'
                    )
                elif isinstance(content, str):
                    text = content
                else:
                    text = str(content)
                if text.strip():
                    preview = text.strip()[:500]
                    if len(text) > 500:
                        preview += f'... [{len(text)} chars total]'
                    entries.append(f'**{role}**: {preview}')
        except:
            continue
    print('\n\n'.join(entries[:40]))
except Exception as e:
    print(f'<!-- Could not parse transcript: {e} -->')
PYEOF
fi

# ── 2. Write compact STATUS.md for fast next-session resume ───────────────
LAST_ASSISTANT=""
if [ -n "$TRANSCRIPT_PATH" ] && [ -f "$TRANSCRIPT_PATH" ]; then
    LAST_ASSISTANT=$(python3 -c "
import json, sys
path = '$TRANSCRIPT_PATH'
try:
    with open(path) as f:
        lines = f.readlines()
    last = ''
    for line in lines:
        try:
            msg = json.loads(line)
            if msg.get('type') == 'assistant':
                content = msg.get('message', {}).get('content', '')
                if isinstance(content, list):
                    text = ' '.join(c.get('text','') for c in content if isinstance(c,dict) and c.get('type')=='text')
                else:
                    text = str(content)
                if text.strip():
                    last = text.strip()[:800]
        except:
            continue
    print(last)
except:
    print('')
" 2>/dev/null || true)
fi

cat > "$STATUS_FILE" << STATUSEOF
# STATUS — Last updated: $TIMESTAMP
**Session topic**: $TOPIC
**Full journal**: memory/sessions/${TIMESTAMP}-${TOPIC}.md

## Where We Left Off
${LAST_ASSISTANT:-"No transcript available — session ended without transcript."}

## Open Tasks
<!-- Claude: update this list during the session when tasks are created/completed -->

## Active Project
<!-- Claude: fill in the current project name and its CLAUDE.md location -->

## Next Step
<!-- Claude: write one clear sentence — what to do first next session -->
STATUSEOF

echo "{}"
