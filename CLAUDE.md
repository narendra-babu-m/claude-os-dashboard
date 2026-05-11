# Claude OS Dashboard

This is the `claude-os-dashboard` workspace. Two things in one file:

- **Part 1** — How this was built (build journal / architecture reference)
- **Part 2** — Your setup template (fill in for your own workflow)

---

## Part 1 — How We Built This

### What it is

A single-page HTML dashboard generated from live Claude CLI data. No server. No framework. One Python script (`scripts/publish.py`) reads `~/.claude/` and your workspace, produces a self-contained `dashboard.html`, and pushes it to a static host (Quartz/GitHub Pages).

### Architecture decisions

**Single-file Python generator.** Everything is in `scripts/publish.py`. No build system, no templates directory, no dependencies beyond the standard library (+ optional PyYAML for config). The entire HTML/CSS/JS is assembled via Python f-strings. This is intentionally dense but portable — anyone can clone and run it.

**Config via `config.yaml`.** Personal values (name, paths, subtitle) live in `config.yaml` (gitignored). `config.example.yaml` is the committed template. The script falls back to sensible defaults if `config.yaml` is missing, so `--dry-run` works for new users out of the box.

**Data sources (all local, no API calls):**
- `~/.claude/projects/**/*.jsonl` — token/session stats, model usage, hourly activity
- `~/.claude/settings.json` — active MCP servers, hook configuration
- `~/.claude/history.jsonl` — recent prompt history
- `~/.claude/plugins/installed_plugins.json` — installed Claude plugins
- `memory/sessions/*.md` — workspace session logs (public summaries extracted)

### Dashboard layout

3-column CSS Grid with resize handles. Columns: `col-1` (charts + models), `col-2` (activity feed + history), `col-3` (MCPs + hooks). Footer: fullscreen cheatsheet panel.

```
┌─────────────┬──────────────────┬──────────────┐
│ Models Used │ Activity Feed    │ MCP Panel    │
│ Token Stats │ Recent Sessions  │ Hook Events  │
│ 30-day chart│ Prompt History   │              │
│ Hourly chart│                  │              │
└─────────────┴──────────────────┴──────────────┘
│                  Cheatsheet Footer              │
└─────────────────────────────────────────────────┘
```

### JS layout engine

`loadLayout()` / `saveLayout()` — persist column widths in `localStorage` as percentages.

`applyColWidths(w1, w2, w3)` — sets `flex-basis` via inline styles. Uses `!important` to override CSS media queries on desktop.

`resetLayout()` — clear `localStorage` entry and reload.

Resize handles: `<div class="resize-handle">` between columns. `mousedown` → `mousemove` on document. Tracks `startX`, `startW1`, `startW2` to compute deltas.

**Known pitfall — side cols corruption:** If total width % drifts above 100 due to floating point, columns overflow. Fix: clamp each width to `[10, 80]` and ensure `w1 + w2 + w3 ≤ 100` before saving.

### CSS media queries vs inline styles

On mobile (< 768px), CSS sets `flex-direction: column` for `.col-wrap` elements. But JS-saved inline `flex-basis` values override this, breaking the mobile layout.

Fix applied: in the media query, clear inline styles with JS after resize:
```js
if (window.innerWidth < 768) { col.style.removeProperty('flex-basis'); }
```

And in `applyColWidths`, skip application when viewport is narrow.

### Cheatsheet panel

Built by `_build_cheatsheet()`. Takes `mcps` (from settings.json), `hooks` (from settings.json), and `skill_data` (from `hooks/skills/*.md`). Returns HTML sections + a flat `cs_data` list serialised to JS for modal detail views.

Sections: Keyboard shortcuts, Flags, Models, Slash commands, Tools, Permissions, Sessions, Fast/effort flags, Active MCPs, Hook events, Key paths, Your skills.

Modal (`showCsModal(idx)`) — reads `cs_data[idx].detail` and renders in overlay.

### Session log pipeline

`memory/sessions/YYYY-MM-DD-HH-MM-<topic>.md` → `extract_public_summary()` extracts `## Public Summary` sections → grouped by date → written to `work-log/content/log/YYYY/MM/DD.md` + weekly rollups. The `Stop` hook auto-generates session files.

### Known pitfalls

- **PyYAML optional** — script has a minimal fallback parser for top-level `key: value` config if PyYAML isn't installed. Nested keys (like `dashboard.title`) need PyYAML.
- **history.jsonl timestamps** — timestamps are millisecond epoch integers, not ISO strings. Divide by 1000 before `datetime.fromtimestamp()`.
- **JSONL token aggregation** — token counts appear on assistant messages inside `message.usage`, not at the top level. Check both `e["usage"]` and `e["message"]["usage"]`.
- **Project dir name decoding** — `~/.claude/projects/` dirs are URL-encoded paths (`-Users-foo-myproject`). Replace `-` with `/`, strip, split to get human-readable name.

---

## Part 2 — Your Setup (Fill This In)

Replace this section with your own workspace context. This is what Claude reads at session start.

```markdown
## Identity
You are Claude operating in the [Your Name] professional workspace. You are an expert in [your domains].

## Context Loading
1. Read `memory/MEMORY.md` — stable context (tools, patterns, decisions)
2. Scan `memory/sessions/` — last 3 sessions for recent context
3. Confirm: "Loaded context. Recent session: [date]."

## Domain Knowledge
- **[Tool/Stack 1]** — [what you do with it, key paths]
- **[Tool/Stack 2]** — [what you do with it, key paths]
- **[Tool/Stack 3]** — [what you do with it, key paths]

## Memory Rules
- Update `memory/MEMORY.md` when stable new facts are confirmed
- Log each session to `memory/sessions/YYYY-MM-DD-HH-MM-<topic>.md` (auto via Stop hook)

## Behavior
- Be direct and technical.
- Read existing code before suggesting changes.
- Never auto-commit. Confirm destructive operations.

## Available MCP Servers
- `[mcp-name]` — [what it does]
- `[mcp-name]` — [what it does]
```

### Hooks to set up

| Hook | File | What it does |
|------|------|--------------|
| `Stop` | `hooks/save-session.sh` | Writes session log to `memory/sessions/` |
| `UserPromptSubmit` | `hooks/inject-status.sh` | Injects current date/time into context |

### Quick start

```bash
# 1. Clone
git clone https://github.com/your-username/claude-os-dashboard
cd claude-os-dashboard

# 2. Configure
cp config.example.yaml config.yaml
# Edit config.yaml: set your name, work_log path, subtitle

# 3. Test
python3 scripts/publish.py --dry-run

# 4. Publish
python3 scripts/publish.py
```
