# Claude OS Dashboard

A self-contained dashboard generator for [Claude Code](https://docs.anthropic.com/en/docs/claude-code) power users. One Python script reads your local `~/.claude/` data and workspace, produces a single `dashboard.html`, and publishes it anywhere you host static files.

![Dashboard screenshot placeholder](docs/screenshot.png)

---

## Features

- **Live token stats** — input, output, cache write/read totals with 30-day activity chart
- **Hourly usage heatmap** — see which hours you're most active
- **Model usage breakdown** — which Claude models you've used most
- **MCP panel** — all active MCP servers with configuration details
- **Hook events panel** — configured Claude hooks at a glance
- **Activity feed** — recent workspace sessions with public summaries
- **Prompt history** — last N prompts from `~/.claude/history.jsonl`
- **Cheatsheet footer** — searchable reference for Claude CLI flags, slash commands, hooks, key paths, and your custom skills
- **Resizable 3-column layout** — drag handles, persisted in `localStorage`
- **Search everything** — global filter across all panels

---

## Prerequisites

- Python 3.11+
- [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) installed and used (so `~/.claude/` has data)
- A static host for `dashboard.html` (GitHub Pages + [Quartz](https://quartz.jzhao.xyz/) recommended, but any static host works)
- Optional: `pyyaml` (`pip install pyyaml`) for full YAML config support

---

## Quick start

```bash
# 1. Clone
git clone https://github.com/your-username/claude-os-dashboard
cd claude-os-dashboard

# 2. Configure
cp config.example.yaml config.yaml
# Edit config.yaml — set your name, work_log path, and dashboard subtitle

# 3. Preview (no files written)
python3 scripts/publish.py --dry-run

# 4. Generate
python3 scripts/publish.py
# → writes dashboard.html to your configured output path
```

---

## Configuration

Copy `config.example.yaml` to `config.yaml` (gitignored) and fill in your values:

```yaml
dashboard:
  title: "Claude OS"           # Browser tab title
  subtitle: "My Dashboard"     # Header subtitle

author:
  name: "Your Name"            # Used in work log index page

paths:
  work_log: "~/work-log"       # Root of your static site repo
  output: "quartz/static/dashboard.html"  # Relative to work_log

# Optional: describe your custom MCP servers
# mcps:
#   - id: "my-mcp"
#     description: "What it does"
```

If `config.yaml` is missing, the script uses built-in defaults and still runs.

---

## Claude Code project setup

1. Copy `.claude/settings.example.json` → `.claude/settings.json`
2. Add your MCP servers and hook paths
3. The `Stop` hook auto-writes session logs; the `UserPromptSubmit` hook injects context

See `CLAUDE.md` for architecture notes and the setup template.

---

## How to extend

### Add a custom panel

All panels are generated in `generate_dashboard()` inside `scripts/publish.py`. Each panel is an HTML `<div class="panel">` with a `<div class="panel-header">` title. Add yours alongside the existing panels.

### Add your MCP servers to the cheatsheet

Add entries to the `mcps` list in `config.yaml`:

```yaml
mcps:
  - id: "my-custom-server"
    description: "Talks to my internal API"
```

### Add custom skills

Drop `.md` files in `hooks/skills/`. Each becomes a `/skill-name` slash command in Claude Code and appears in the cheatsheet panel automatically.

---

## Session log pipeline

1. Claude's `Stop` hook runs `hooks/save-session.sh`
2. Hook writes `memory/sessions/YYYY-MM-DD-HH-MM-<topic>.md`
3. `publish.py` reads all session files, extracts `## Public Summary` sections
4. Writes `work-log/content/log/YYYY/MM/DD.md` daily pages + weekly rollups

---

## License

MIT — see [LICENSE](LICENSE).
