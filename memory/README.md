# memory/ directory

This directory holds Claude's persistent workspace memory. All files here are gitignored
(except this README) — they contain personal context, session logs, and status notes
that are local to your machine.

## Files generated automatically

- `MEMORY.md` — stable context (tools, patterns, decisions); Claude updates this
- `STATUS.md` — compact "where we left off" note; written by the Stop hook each session
- `sessions/` — full session journals (YYYY-MM-DD-HH-MM-topic.md)
- `prompt-diary/` — reusable prompt templates by topic
