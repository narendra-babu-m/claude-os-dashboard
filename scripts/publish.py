#!/usr/bin/env python3
"""
publish.py — Generate and publish the Claude OS dashboard.

What it does:
1. Reads memory/sessions/YYYY-MM-DD-*.md → extracts ## Public Summary sections
2. Groups by date → writes content/log/YYYY/MM/DD.md in work-log
3. Generates weekly rollup content/log/YYYY-WW.md
4. Syncs content/sprints/, content/learnings/, content/org-context/ → work-log
5. Captures Claude OS snapshot (token stats, MCP panel, hooks panel)
6. Updates content/index.md with latest sprint progress and recent entries

Usage:
    python3 scripts/publish.py [--dry-run] [--since YYYY-MM-DD]

Config:
    Copy config.example.yaml → config.yaml and fill in your values.
    If config.yaml is missing, sensible defaults are used.
"""

import argparse
import json
import re
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from collections import defaultdict

# ── Config loading ─────────────────────────────────────────────────────────────

def _load_config() -> dict:
    """Load config.yaml if present; fall back to built-in defaults."""
    config_path = Path(__file__).parent.parent / "config.yaml"
    cfg: dict = {}
    if config_path.exists():
        try:
            import importlib.util
            # Use PyYAML if available, else minimal key: value parser
            spec = importlib.util.find_spec("yaml")
            if spec is not None:
                import yaml  # type: ignore
                with config_path.open(encoding="utf-8") as f:
                    cfg = yaml.safe_load(f) or {}
            else:
                # Minimal fallback: parse top-level "key: value" lines
                for line in config_path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line and not line.startswith("#") and ":" in line:
                        k, _, v = line.partition(":")
                        cfg[k.strip()] = v.strip()
        except Exception:
            pass

    # Apply defaults for missing keys
    cfg.setdefault("dashboard", {})
    cfg.setdefault("author", {})
    cfg.setdefault("paths", {})
    cfg["dashboard"].setdefault("title", "Claude OS")
    cfg["dashboard"].setdefault("subtitle", "My Workspace Dashboard")
    cfg["author"].setdefault("name", "Claude OS User")
    cfg["paths"].setdefault("work_log", "~/work-log")
    cfg["paths"].setdefault("output", "quartz/static/dashboard.html")
    return cfg


CONFIG = _load_config()

# ── Paths ─────────────────────────────────────────────────────────────────────

WORKSPACE = Path(__file__).parent.parent
SESSIONS_DIR = WORKSPACE / "memory" / "sessions"
CONTENT_DIR = WORKSPACE / "content"

WORK_LOG = Path(CONFIG["paths"]["work_log"]).expanduser()
WL_CONTENT = WORK_LOG / "content"
WL_LOG = WL_CONTENT / "log"
WL_LEARNINGS = WL_CONTENT / "learnings"
WL_ORG = WL_CONTENT / "org"
WL_CLAUDE_OS = WL_CONTENT / "claude-os"
# Output path: work_log / config output (default: quartz/static/dashboard.html)
_output_rel = CONFIG["paths"]["output"]
WL_STATIC = (WORK_LOG / Path(_output_rel)).parent


# ── Session parsing ────────────────────────────────────────────────────────────

SESSION_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-")


def parse_session_date(filename: str) -> date | None:
    m = SESSION_DATE_RE.match(filename)
    if m:
        try:
            return date.fromisoformat(m.group(1))
        except ValueError:
            return None
    return None


def extract_public_summary(session_path: Path) -> dict | None:
    """Extract ## Public Summary section from a session file."""
    text = session_path.read_text(encoding="utf-8")

    # Try to get the topic from the filename
    fname = session_path.stem
    parts = fname.split("-", 3)
    topic = parts[3].replace("-", " ").strip() if len(parts) >= 4 else "Work session"

    # Look for ## Public Summary section
    summary_match = re.search(
        r"^##\s+Public Summary\s*\n(.*?)(?=^##\s|\Z)",
        text,
        re.MULTILINE | re.DOTALL,
    )

    if summary_match:
        summary = summary_match.group(1).strip()
    else:
        # Fallback: generate minimal entry
        summary = None

    # Try to extract session header date/topic
    header_match = re.search(r"^#\s+Session:\s+(\S+)", text, re.MULTILINE)
    session_id = header_match.group(1) if header_match else fname

    return {
        "session_id": session_id,
        "topic": topic,
        "summary": summary,
        "filename": fname,
    }


def load_sessions(since: date | None = None) -> dict[date, list[dict]]:
    """Load all sessions, grouped by date."""
    by_date: dict[date, list[dict]] = defaultdict(list)

    if not SESSIONS_DIR.exists():
        print(f"  [warn] Sessions dir not found: {SESSIONS_DIR}")
        return by_date

    for f in sorted(SESSIONS_DIR.glob("*.md")):
        d = parse_session_date(f.name)
        if d is None:
            continue
        if since and d < since:
            continue
        data = extract_public_summary(f)
        if data:
            by_date[d].append(data)

    return by_date


# ── Log page generation ────────────────────────────────────────────────────────

def write_daily_log(log_date: date, sessions: list[dict], dry_run: bool) -> Path:
    """Write one log entry per day."""
    dest = WL_LOG / str(log_date.year) / f"{log_date.month:02d}" / f"{log_date.day:02d}.md"

    lines = [
        f"---",
        f"title: {log_date.strftime('%Y-%m-%d')}",
        f"date: {log_date.isoformat()}",
        f"tags: [log, {log_date.strftime('%Y')}, {log_date.strftime('%Y-%m')}]",
        f"---",
        f"",
        f"# {log_date.strftime('%A, %B %-d %Y')}",
        f"",
    ]

    for s in sessions:
        topic_display = s["topic"].title() if s["topic"] else "Work Session"
        lines.append(f"## {topic_display}")
        lines.append("")
        if s["summary"]:
            lines.append(s["summary"])
        else:
            lines.append("*Work session — details private.*")
        lines.append("")

    content = "\n".join(lines)

    if not dry_run:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")

    return dest


def week_key(d: date) -> str:
    """ISO week key like 2026-W19."""
    iso = d.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def write_weekly_rollup(week: str, days: list[tuple[date, list[dict]]], dry_run: bool) -> Path:
    """Write a weekly summary page."""
    year, w = week.split("-W")
    dest = WL_LOG / year / f"{week}.md"

    # Collect all topics across the week
    all_topics = []
    for d, sessions in sorted(days):
        for s in sessions:
            if s["topic"]:
                all_topics.append(s["topic"])

    topic_summary = ", ".join(dict.fromkeys(all_topics)) if all_topics else "Various work"

    lines = [
        f"---",
        f"title: Week {w}, {year}",
        f"week: {week}",
        f"tags: [log, weekly, {year}]",
        f"---",
        f"",
        f"# Week {w}, {year}",
        f"",
        f"**Topics:** {topic_summary}",
        f"",
        f"## Daily Entries",
        f"",
    ]

    for d, sessions in sorted(days):
        daily_path = f"{d.year}/{d.month:02d}/{d.day:02d}"
        lines.append(f"- [[{daily_path}|{d.strftime('%A %b %-d')}]] — {len(sessions)} session(s)")

    lines.append("")

    content = "\n".join(lines)

    if not dry_run:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")

    return dest


# ── Content sync ───────────────────────────────────────────────────────────────

def sync_content_dir(src: Path, dest: Path, dry_run: bool):
    """Copy markdown files from src to dest, skipping templates."""
    if not src.exists():
        return

    dest.mkdir(parents=True, exist_ok=True)

    for f in src.glob("*.md"):
        if f.name == "sprint-template.md":
            continue
        if dry_run:
            print(f"  [dry] copy {f.name} → {dest.relative_to(WORK_LOG)}")
        else:
            shutil.copy2(f, dest / f.name)



# ── Claude OS dashboard ────────────────────────────────────────────────────────

def _load_settings() -> dict:
    settings_path = Path.home() / ".claude" / "settings.json"
    if settings_path.exists():
        try:
            return json.loads(settings_path.read_text())
        except json.JSONDecodeError:
            pass
    return {}


def _load_usage_data() -> dict:
    """Read ~/.claude/projects/*.jsonl → aggregate token/session stats."""
    projects_dir = Path.home() / ".claude" / "projects"
    total_sessions = 0
    total_input = 0
    total_output = 0
    total_cache_write = 0
    total_cache_read = 0
    daily: dict[str, int] = defaultdict(int)
    models: dict[str, int] = defaultdict(int)
    hourly: dict[int, int] = defaultdict(int)
    project_activity: dict[str, str] = {}  # project_dir → latest timestamp

    if not projects_dir.exists():
        return {}

    for jsonl_file in projects_dir.rglob("*.jsonl"):
        proj_dir = str(jsonl_file.parent.name)
        try:
            for line in jsonl_file.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    e = json.loads(line)
                    if e.get("type") == "summary":
                        total_sessions += 1
                    # usage lives on assistant messages
                    msg = e.get("message", {})
                    usage = msg.get("usage", e.get("usage", {}))
                    total_input += usage.get("input_tokens", 0)
                    total_output += usage.get("output_tokens", 0)
                    total_cache_write += usage.get("cache_creation_input_tokens", 0)
                    total_cache_read  += usage.get("cache_read_input_tokens", 0)
                    ts = e.get("timestamp", "")
                    if ts:
                        daily[ts[:10]] += 1
                        try:
                            hourly[int(ts[11:13])] += 1
                        except (ValueError, IndexError):
                            pass
                        # track most recent activity per project
                        if proj_dir not in project_activity or ts > project_activity[proj_dir]:
                            project_activity[proj_dir] = ts
                    # model is inside message.model for assistant entries
                    m = msg.get("model", e.get("model", ""))
                    if m:
                        models[m] += 1
                except (json.JSONDecodeError, KeyError):
                    pass
        except (OSError, UnicodeDecodeError):
            pass

    today = date.today()
    last30_labels = []
    last30_values = []
    for i in range(29, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        last30_labels.append(d[5:])
        last30_values.append(daily.get(d, 0))

    hourly_labels = [f"{h:02d}h" for h in range(24)]
    hourly_values = [hourly.get(h, 0) for h in range(24)]

    top_models = sorted(models.items(), key=lambda x: x[1], reverse=True)[:5]

    # Cache ROI: what % of input tokens were served from cache
    cacheable = total_input + total_cache_read
    cache_roi = round(total_cache_read / cacheable * 100) if cacheable else 0

    # Today's events
    today_events = daily.get(today.isoformat(), 0)

    # Peak day in last 30
    peak_day = max(zip(last30_labels, last30_values), key=lambda x: x[1], default=("—", 0))

    # Most recently active project (human-readable slug from dir name)
    top_project = "—"
    if project_activity:
        recent_proj = max(project_activity, key=lambda k: project_activity[k])
        # dir name is URL-encoded path like -Users-foo-myproject → myproject
        parts = recent_proj.replace("-", "/").strip("/").split("/")
        top_project = parts[-1] if parts else recent_proj

    active_days_30 = sum(1 for v in last30_values if v > 0)
    avg_per_active = round(sum(last30_values) / active_days_30) if active_days_30 else 0

    return {
        "total_sessions": total_sessions,
        "total_input": total_input,
        "total_output": total_output,
        "total_cache_write": total_cache_write,
        "total_cache_read": total_cache_read,
        "cache_roi": cache_roi,
        "today_events": today_events,
        "last30_labels": last30_labels,
        "last30_values": last30_values,
        "hourly_labels": hourly_labels,
        "hourly_values": hourly_values,
        "top_models": top_models,
        "active_days": active_days_30,
        "peak_day": peak_day,
        "top_project": top_project,
        "avg_per_active": avg_per_active,
    }


def _load_recent_sessions(sessions_by_date: dict, n: int = 20) -> list[dict]:
    """Flatten sessions into a flat list for the activity feed."""
    items = []
    for d, sessions in sorted(sessions_by_date.items(), reverse=True):
        for s in sessions:
            items.append({
                "date": d.strftime("%b %-d"),
                "day": d.isoformat(),
                "topic": s["topic"] or "work session",
                "has_summary": bool(s["summary"]),
                "summary": (s["summary"] or "")[:200],
            })
        if len(items) >= n:
            break
    return items[:n]


def _load_history(n: int = 20) -> list[dict]:
    """Read ~/.claude/history.jsonl → recent prompts."""
    hist_path = Path.home() / ".claude" / "history.jsonl"
    if not hist_path.exists():
        return []
    entries = []
    try:
        for line in hist_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                e = json.loads(line)
                display = e.get("display", "").strip()
                if not display:
                    continue
                proj = e.get("project", "")
                proj_short = proj.rstrip("/").split("/")[-1] if proj else "—"
                ts_ms = e.get("timestamp", 0)
                ts = datetime.fromtimestamp(ts_ms / 1000) if ts_ms else None
                entries.append({
                    "display": display[:120],
                    "project": proj_short[:24],
                    "ts": ts.strftime("%m-%d %H:%M") if ts else "—",
                    "ts_full": ts.isoformat() if ts else "",
                })
            except (json.JSONDecodeError, OSError, ValueError):
                pass
    except (OSError, UnicodeDecodeError):
        pass
    # Sort newest first
    entries.sort(key=lambda x: x["ts_full"], reverse=True)
    return entries[:n]


def _load_plugins() -> list[dict]:
    """Read ~/.claude/plugins/installed_plugins.json → plugin list."""
    plugins_path = Path.home() / ".claude" / "plugins" / "installed_plugins.json"
    if not plugins_path.exists():
        return []
    try:
        data = json.loads(plugins_path.read_text(encoding="utf-8"))
        plugins_map = data.get("plugins", {})
        result = []
        for plugin_key, installs in plugins_map.items():
            # plugin_key = "name@registry"
            name = plugin_key.split("@")[0] if "@" in plugin_key else plugin_key
            if isinstance(installs, list) and installs:
                latest = max(installs, key=lambda x: x.get("installedAt", ""))
                version = latest.get("version", "?")
                scope = latest.get("scope", "?")
                proj = latest.get("projectPath", "")
                proj_short = proj.rstrip("/").split("/")[-1] if proj else "global"
                result.append({
                    "name": name,
                    "version": version,
                    "scope": scope,
                    "project": proj_short[:24],
                    "key": plugin_key,
                })
        result.sort(key=lambda x: x["name"])
        return result
    except (json.JSONDecodeError, OSError):
        return []


# ── Cheatsheet builder ────────────────────────────────────────────────────────

def _cs_section(icon: str, title: str, rows: list[tuple], cs_data: list[dict]) -> str:
    """Render one cheatsheet column. rows = [(key, css_class, desc)] or [(key, css_class, desc, detail)]
    Appends {section, icon, key, cls, desc, detail} to cs_data list."""
    inner = ""
    for row in rows:
        key, cls, desc = row[0], row[1], row[2]
        detail = row[3] if len(row) > 3 else ""
        idx = len(cs_data)
        cs_data.append({"section": title, "icon": icon, "key": key, "cls": cls, "desc": desc, "detail": detail})
        filter_text = f"{key.lower()} {desc.lower()} {title.lower()}"
        inner += (f'<div class="cs-row" data-cs-idx="{idx}" data-filter-text="{filter_text}" onclick="showCsModal({idx})">'
                  f'<span class="cs-key {cls}">{key}</span>'
                  f'<span class="cs-desc">{desc}</span>'
                  f'</div>')
    return f"""<div class="cs-section">
  <div class="cs-section-head"><span class="cs-icon">{icon}</span>{title}</div>
  <div class="cs-rows">{inner}</div>
</div>"""


def _build_cheatsheet(mcps: dict, hooks: dict, skill_data: list[dict]) -> tuple[str, list[dict]]:
    sections = ""
    cs_data: list[dict] = []

    # 1 — Keyboard shortcuts
    sections += _cs_section("⌨", "Keyboard", [
        ("Esc",          "shortcut", "Cancel / close modal",
         "Closes any open modal overlay. Also cancels in-progress Claude responses."),
        ("Cmd+K",        "shortcut", "Focus global search",
         "Focuses the global search bar at the top of the dashboard. Type to filter across all panels."),
        ("↑ / ↓",        "shortcut", "Command history",
         "Navigate previous prompts in the current session. Like shell history but for Claude."),
        ("Tab",          "shortcut", "Autocomplete",
         "Autocomplete slash commands, file paths (@file), and tool names."),
        ("Shift+Enter",  "shortcut", "New line (no send)",
         "Insert a newline in the prompt input without sending it. Useful for multi-line prompts."),
        ("Cmd+Esc",      "shortcut", "Toggle editor / Claude",
         "Switch focus between the editor pane and the Claude chat pane in split view."),
        ("Ctrl+O",       "shortcut", "Expand thinking blocks",
         "Toggle display of Claude's extended thinking / reasoning blocks in the response."),
        ("Ctrl+D",       "shortcut", "Exit session",
         "Gracefully end the current Claude Code session (equivalent to /exit)."),
    ], cs_data)

    # 2 — Start / context commands
    sections += _cs_section("🚀", "Start", [
        ("/init",        "cmd", "Generate CLAUDE.md",
         "Analyses the current repo and generates a CLAUDE.md with project instructions, conventions, and context for future sessions."),
        ("/clear",       "cmd", "Fresh task, keep memory",
         "Clears conversation history and starts a fresh task, but preserves CLAUDE.md and memory. Use between unrelated tasks."),
        ("/resume",      "cmd", "Resume session by ID",
         "Resume a previous session by its UUID. Find session IDs in ~/.claude/projects/ or via /sessions."),
        ("/branch",      "cmd", "Fork session checkpoint",
         "Creates a branch point in the current session so you can explore an approach and return to this checkpoint if it fails."),
        ("/compact",     "cmd", "Summarise history",
         "Compresses the current conversation history into a summary, freeing up context window space while preserving key facts."),
        ("/memory",      "cmd", "View / edit CLAUDE.md",
         "Opens the active CLAUDE.md files for review and editing. Shows global, project, and local memory layers."),
        ("/permissions", "cmd", "Set approval mode",
         "Set the current permission mode: default (ask), plan (plan-then-execute), acceptEdits (auto-accept), bypassPermissions (sandbox)."),
        ("/model",       "cmd", "Switch model",
         "Switch Claude model mid-session: sonnet (claude-sonnet-4-6), opus (claude-opus-4-6), haiku (claude-haiku-4-5)."),
    ], cs_data)

    # 3 — During work
    sections += _cs_section("⚡", "During", [
        ("/plan",        "cmd", "Plan before execute",
         "Puts Claude into plan mode — it will produce a plan and wait for approval before making any changes."),
        ("/effort",      "cmd", "Set reasoning level",
         "Set reasoning depth: low (fast), medium (default), high, max (extended thinking). Affects token usage and latency."),
        ("/context",     "cmd", "Check window usage",
         "Display current context window usage as percentage. Useful before deciding whether to /compact."),
        ("/tasks",       "cmd", "Manage task list",
         "View and manage the current session task list. Claude uses this to track multi-step work items."),
        ("/diff",        "cmd", "Show all changes",
         "Show a unified diff of all file changes made in the current session."),
        ("/btw",         "cmd", "Aside (no history bloat)",
         "Send an aside message to Claude that is not added to conversation history. For quick clarifications without polluting context."),
        ("/agents",      "cmd", "Manage sub-agents",
         "View and manage sub-agents spawned in the current session (parallel workstreams)."),
        ("/mcp",         "cmd", "Configure MCP servers",
         "View, add, and configure MCP (Model Context Protocol) servers for the current project or globally."),
    ], cs_data)

    # 4 — Finishing
    sections += _cs_section("✅", "Finish", [
        ("/simplify",       "cmd", "Quality pass on changed files",
         "Review all files changed in the session for opportunities to simplify, remove duplication, and improve quality. Then apply fixes."),
        ("/review",         "cmd", "Code review",
         "Perform a code review on staged changes or the current diff. Checks for bugs, style issues, and potential improvements."),
        ("/security-review","cmd", "Security audit",
         "Audit the codebase or staged changes for security vulnerabilities (OWASP Top 10, injection, auth issues, etc.)."),
        ("/ultrareview",    "cmd", "Deep PR review",
         "Thorough multi-pass PR review covering correctness, performance, security, test coverage, and documentation."),
        ("/export",         "cmd", "Export conversation",
         "Export the current conversation to a file (Markdown or JSON). Useful for archiving or sharing session context."),
        ("/cost",           "cmd", "Show USD cost",
         "Display the estimated USD cost of the current session based on token usage and current Anthropic pricing."),
        ("/usage",          "cmd", "Token stats",
         "Show token statistics for the current session: input, output, cache hits, cache writes, and totals."),
    ], cs_data)

    # 5 — CLI flags (most used)
    sections += _cs_section("🔧", "CLI flags", [
        ("-p",              "flag", "Print & exit (SDK mode)",
         "Non-interactive mode. Reads prompt from stdin or argument, prints response to stdout, then exits. Ideal for scripting:\n  echo 'fix this' | claude -p\n  claude -p 'summarise README.md'"),
        ("-c",              "flag", "Continue last session",
         "Resume the most recent session automatically. No need to copy a session ID."),
        ("-r <id>",         "flag", "Resume by session ID",
         "Resume a specific session by its UUID:\n  claude -r 9d6996af-8399-4477-a4fa-aae912573572"),
        ("-w <name>",       "flag", "New git worktree",
         "Create a new git worktree with an isolated branch. Claude works in isolation; changes can be merged or discarded:\n  claude -w feature/my-branch"),
        ("--model",         "flag", "Override model",
         "Set the model for this session:\n  claude --model claude-opus-4-6\n  claude --model claude-haiku-4-5-20251001"),
        ("--effort",        "flag", "low / medium / high / max",
         "Set reasoning depth at startup:\n  claude --effort max   # extended thinking\n  claude --effort low   # fast, minimal reasoning"),
        ("--permission-mode","flag","bypass / plan / acceptEdits",
         "Set permission mode at startup:\n  claude --permission-mode acceptEdits   # auto-accept file edits\n  claude --permission-mode bypassPermissions   # skip all checks (use in sandboxes only)"),
        ("--add-dir",       "flag", "Allow extra directory",
         "Grant Claude read/write access to a directory outside the current working directory:\n  claude --add-dir /tmp/workspace --add-dir ~/shared-libs"),
        ("--max-budget-usd","flag", "Spending cap",
         "Set a hard USD spending cap for the session. Claude stops when the limit is reached:\n  claude --max-budget-usd 2.00"),
        ("--allowed-tools", "flag", "Whitelist tools",
         "Restrict which tools Claude may use (comma-separated):\n  claude --allowed-tools Read,Write,Bash\nAll other tools will be blocked for the session."),
    ], cs_data)

    # 6 — Pipe patterns
    sections += _cs_section("⎇", "Pipe patterns", [
        ("cat f | claude -p",   "", "Process file content",
         "Pipe any file's content as Claude's prompt input:\n  cat error.log | claude -p 'what caused this error?'\n  cat schema.sql | claude -p 'generate TypeScript types'"),
        ("git diff | claude -p","", "Review changes",
         "Pipe a git diff for review or explanation:\n  git diff | claude -p 'review these changes'\n  git diff HEAD~3 | claude -p 'summarise what changed'"),
        ("tail -200 log | …",   "", "Analyse logs",
         "Stream log output to Claude for analysis:\n  tail -200 server.log | claude -p 'find errors and their root causes'\n  kubectl logs pod/api | claude -p 'is anything wrong?'"),
        ("@file.ts",            "", "Include file in prompt",
         "Reference a file inline in your prompt. Claude reads it automatically:\n  'refactor @src/auth/middleware.ts to use async/await'"),
        ("@file.ts#5-10",       "", "Include line range",
         "Include only specific lines from a file:\n  'explain @src/parser.ts#42-67'"),
        ("@src/",               "", "Include directory",
         "Include all files in a directory as context:\n  'find dead code in @src/utils/'"),
        ("@browser",            "", "Reference browser",
         "Attach the current browser tab's content to your prompt. Claude sees the DOM/page text."),
        ("@terminal:name",      "", "Include terminal output",
         "Include the output from a named terminal pane:\n  'fix the error in @terminal:server'"),
    ], cs_data)

    # 7 — Permission modes
    sections += _cs_section("🔒", "Permission modes", [
        ("default",           "", "Ask per action",
         "Claude asks for approval before each tool call (file edit, bash command, etc.). Safest for sensitive codebases."),
        ("plan",              "", "Plan first, then execute",
         "Claude produces a complete plan and waits for explicit approval before making any changes. Good for complex multi-step tasks."),
        ("acceptEdits",       "", "Auto-accept file edits",
         "File reads and edits are auto-approved. Bash commands and destructive operations still require confirmation."),
        ("bypassPermissions", "", "Skip all checks (sandbox only)",
         "ALL permission checks are bypassed — no approval prompts for any tool.\n\n⚠ ONLY use inside an isolated sandbox (Docker, CI, worktree). Never use on your main machine with real credentials or production data."),
    ], cs_data)

    # 8 — Model aliases
    sections += _cs_section("🤖", "Models", [
        ("sonnet",        "flag", "claude-sonnet-4-6 (default)",
         "Model ID: claude-sonnet-4-6\nContext: 200K tokens\nBest for: everyday coding, analysis, writing.\nDefault model for Claude Code."),
        ("opus",          "flag", "claude-opus-4-6 (best)",
         "Model ID: claude-opus-4-6\nContext: 200K tokens\nBest for: hard reasoning, architecture, complex refactors.\nSlowest and most expensive — use for tasks where quality matters most."),
        ("haiku",         "flag", "claude-haiku-4-5 (fast)",
         "Model ID: claude-haiku-4-5-20251001\nContext: 200K tokens\nBest for: quick lookups, simple edits, CI pipelines.\nFastest and cheapest."),
        ("--effort low",  "flag", "Fast, less reasoning",
         "Minimal reasoning depth. Fastest response, lower token usage. Use for simple, well-defined tasks."),
        ("--effort max",  "flag", "Extended thinking",
         "Enables extended thinking (chain-of-thought reasoning). Claude thinks longer before responding.\nBest for: hard algorithms, proofs, complex architecture decisions.\nSignificantly higher token cost."),
        ("/fast",         "cmd",  "Toggle fast mode",
         "Toggles Claude Code's fast output mode for the current session. Does NOT change the model — still uses your configured model with faster streaming."),
    ], cs_data)

    # 9 — Active MCPs
    MCP_PURPOSE = {
        "basic-memory":     "Obsidian vault search",
        "mcp-obsidian":     "Read/write Obsidian",
        "vidlens-mcp":      "YouTube transcripts",
        "filesystem":       "Local file access",
        "github":           "GitHub API",
    }
    # Merge user-defined MCP descriptions from config
    for entry in CONFIG.get("mcps") or []:
        if isinstance(entry, dict) and entry.get("id"):
            MCP_PURPOSE[entry["id"]] = entry.get("description", "MCP server")
    mcp_rows = [(name, "", MCP_PURPOSE.get(name, "MCP server")) for name in list(mcps.keys())[:8]]
    if mcp_rows:
        sections += _cs_section("⬡", "Active MCPs", mcp_rows, cs_data)

    # 10 — Hook events
    all_hook_events_cs = [
        ("SessionStart",    "", "Session begins / resumes",
         "Fires when a Claude Code session starts or is resumed.\nUse to: inject context, display banners, reset state, load memory files."),
        ("UserPromptSubmit","", "User sends a prompt",
         "Fires after the user submits a prompt, before Claude processes it.\nUse to: validate input, append context, block certain prompts, log activity."),
        ("Stop",            "", "Claude finishes responding",
         "Fires when Claude finishes generating a response.\nUse to: save session logs, trigger notifications, run post-response analysis."),
        ("PreToolUse",      "", "Before tool call",
         "Fires before Claude executes any tool (Read, Write, Bash, etc.).\nUse to: block dangerous commands, log tool usage, inject safety checks."),
        ("PostToolUse",     "", "After tool succeeds",
         "Fires after a tool call completes successfully.\nUse to: audit changes, trigger follow-up actions, update state."),
        ("PostToolUseFail", "", "After tool fails",
         "Fires when a tool call returns an error or is denied.\nUse to: log failures, alert on repeated errors, adjust permissions."),
        ("SessionEnd",      "", "Session terminates",
         "Fires when a session ends (user exits or session times out).\nUse to: save final state, write session summaries, clean up temp files."),
    ]
    active_events = set(hooks.keys())
    hook_rows_cs = [(ev + (" ●" if ev in active_events else ""), "", desc, detail)
                    for ev, _, desc, detail in all_hook_events_cs]
    sections += _cs_section("⚙", "Hook events", hook_rows_cs, cs_data)

    # 11 — Key paths
    ws_str = str(WORKSPACE)
    sections += _cs_section("📁", "Key paths", [
        ("CLAUDE.md",         "", "Project instructions",
         f"Full path: {ws_str}/CLAUDE.md\nContains project-specific instructions that Claude reads at session start. Controls behaviour, coding standards, and context loading."),
        ("~/.claude/settings.json", "", "Global config",
         "Full path: ~/.claude/settings.json\nGlobal Claude Code configuration: MCP servers, hooks, permission defaults, model preference. Applies to all projects."),
        ("memory/MEMORY.md",  "", "Stable workspace context",
         f"Full path: {ws_str}/memory/MEMORY.md\nPersistent memory loaded at each session start. Contains stable facts about tools, patterns, and preferences."),
        ("memory/sessions/",  "", "Session logs",
         f"Full path: {ws_str}/memory/sessions/\nAuto-generated session log files (YYYY-MM-DD-HH-MM-topic.md). Written by the Stop hook after each session."),
        ("hooks/skills/",     "", "Custom skills",
         f"Full path: {ws_str}/hooks/skills/\nProject-level custom slash commands. Each .md file becomes a /skill-name command."),
        ("~/.claude/skills/", "", "User-level skills",
         "Full path: ~/.claude/skills/\nUser-global custom skills available in all projects. Structured as ~/.claude/skills/<name>/SKILL.md."),
        ("scripts/publish.py","", "Build & publish pipeline",
         f"Full path: {ws_str}/scripts/publish.py\nGenerates this dashboard from live data and publishes to GitHub Pages via git push."),
    ], cs_data)

    # 12 — Your custom skills (first 10)
    if skill_data:
        my_skills = [(f"/{s['name']}", "cmd", s["desc"][:40] or "—", s["desc"]) for s in skill_data[:10]]
        sections += _cs_section("✨", "Your skills", my_skills, cs_data)

    return sections, cs_data


def generate_dashboard(
    sessions_by_date: dict,
    dry_run: bool,
):
    """Generate a single-page split dashboard at quartz/static/dashboard.html."""
    settings = _load_settings()
    usage = _load_usage_data()
    history = _load_history()
    plugins = _load_plugins()

    mcps = settings.get("mcpServers", {})
    hooks = settings.get("hooks", {})

    # Data for JS
    last30_labels_js = json.dumps(usage.get("last30_labels", []))
    last30_values_js = json.dumps(usage.get("last30_values", []))
    hourly_labels_js = json.dumps(usage.get("hourly_labels", []))
    hourly_values_js = json.dumps(usage.get("hourly_values", []))
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    total_days = len(sessions_by_date)
    total_session_files = sum(len(v) for v in sessions_by_date.values())

    # MCP purpose map (short human descriptions)
    MCP_PURPOSE = {
        "basic-memory":     "Semantic search over Obsidian vault",
        "mcp-obsidian":     "Read / write Obsidian notes",
        "vidlens-mcp":      "YouTube transcript extraction",
        "filesystem":       "Local file system access",
        "github":           "GitHub API integration",
        "brave-search":     "Web search via Brave",
        "puppeteer":        "Browser automation",
        "postgres":         "PostgreSQL database access",
        "sqlite":           "SQLite database access",
        "fetch":            "HTTP fetch tool",
    }
    # Merge user-defined MCP descriptions from config
    for entry in CONFIG.get("mcps") or []:
        if isinstance(entry, dict) and entry.get("id"):
            MCP_PURPOSE[entry["id"]] = entry.get("description", "MCP server")

    # Serialise MCP data for JS modal
    mcp_data_js = json.dumps({
        name: {
            "command": cfg.get("command", ""),
            "args": cfg.get("args", []),
            "env": list(cfg.get("env", {}).keys()),
            "purpose": MCP_PURPOSE.get(name, "MCP server"),
        }
        for name, cfg in mcps.items()
    })

    # MCP cards — name + purpose only, click for details
    mcp_cards = ""
    for name in mcps:
        purpose = MCP_PURPOSE.get(name, "MCP server")
        mcp_cards += f"""
        <div class="card mcp-card" data-filter-text="{name.lower()} {purpose.lower()}" onclick="showMcpModal('{name}')">
          <div class="card-icon">⬡</div>
          <div class="card-body">
            <div class="card-title">{name}</div>
            <div class="card-sub">{purpose}</div>
          </div>
          <div class="card-badge active">active</div>
        </div>"""

    # Hooks — all 7 events, active ones show script name + clickable for details
    ALL_HOOK_EVENTS = [
        ("SessionStart",      "Session begins or resumes"),
        ("UserPromptSubmit",  "User sends a prompt"),
        ("Stop",              "Claude finishes responding"),
        ("PreToolUse",        "Before any tool call"),
        ("PostToolUse",       "After tool succeeds"),
        ("PostToolUseFail",   "After tool fails"),
        ("SessionEnd",        "Session terminates"),
    ]
    hook_data: list[dict] = []
    hook_rows = ""

    # Parse nested structure: hooks[event] = {hooks: [{type, command, ...}]}
    def _extract_commands(val) -> list[str]:
        if isinstance(val, dict) and "hooks" in val:
            return [h.get("command", "") for h in val["hooks"] if isinstance(h, dict)]
        if isinstance(val, list):
            out = []
            for item in val:
                out.extend(_extract_commands(item))
            return out
        if isinstance(val, str):
            return [val]
        return []

    for event, desc in ALL_HOOK_EVENTS:
        raw = hooks.get(event)
        cmds = _extract_commands(raw) if raw is not None else []
        active = bool(cmds)
        if active:
            for cmd in cmds:
                script = cmd.split('"')[-2].split("/")[-1] if '"' in cmd else cmd.split()[-1].split("/")[-1]
                script = script[:32]
                idx = len(hook_data)
                hook_data.append({"event": event, "command": cmd, "desc": desc})
                hook_rows += f"""
          <div class="hook-row hook-active" data-filter-text="{event.lower()} {script.lower()}" onclick="showHookModal({idx})">
            <div class="hook-event-wrap">
              <span class="hook-dot active"></span>
              <span class="hook-event">{event}</span>
            </div>
            <span class="hook-script">{script}</span>
          </div>"""
        else:
            hook_rows += f"""
          <div class="hook-row hook-inactive" data-filter-text="{event.lower()}">
            <div class="hook-event-wrap">
              <span class="hook-dot"></span>
              <span class="hook-event inactive">{event}</span>
            </div>
            <span class="hook-script inactive">—</span>
          </div>"""
    hook_data_js = json.dumps(hook_data)

    # Skills — categorized rows with description, click shows full skill content
    skill_data: list[dict] = []
    seen_skills: set[str] = set()

    # Category rules (order matters — first match wins)
    SKILL_CATEGORIES: list[tuple[str, list[str]]] = [
        ("Workflow",   ["brainstorm", "writing-plan", "executing-plan", "finishing", "writing-skill"]),
        ("Dev",        ["test-driven", "systematic-debug", "using-git", "subagent-driven",
                        "dispatching-parallel", "verification", "using-superpowers"]),
        ("Review",     ["requesting-code-review", "receiving-code-review"]),
        ("Style",      ["caveman", "cavecrew", "compress", "caveman-"]),
        ("Workspace",  ["apply", "publish", "update-config", "claude-api", "youtube",
                        "loop", "simplify"]),
    ]

    def _skill_category(name: str) -> str:
        nl = name.lower()
        for cat, keywords in SKILL_CATEGORIES:
            if any(nl == kw or nl.startswith(kw) or kw in nl for kw in keywords):
                return cat
        return "Other"

    def _add_skill(name: str, f: Path, source: str):
        if name in seen_skills:
            return
        seen_skills.add(name)
        try:
            text = f.read_text(encoding="utf-8")
            lines = text.splitlines()
        except OSError:
            return
        # Parse frontmatter description
        desc = ""
        in_fm = False
        for line in lines:
            if line.strip() == "---":
                in_fm = not in_fm
                continue
            if in_fm and line.startswith("description:"):
                desc = line[len("description:"):].strip().strip('"').strip("'")[:100]
                break
        # Fallback: first non-empty non-# non--- body line
        if not desc:
            past_fm = False
            fm_count = 0
            for line in lines:
                if line.strip() == "---":
                    fm_count += 1
                    if fm_count >= 2:
                        past_fm = True
                    continue
                if past_fm and line.strip() and not line.startswith("#"):
                    desc = line.strip()[:100]
                    break
        skill_data.append({
            "name": name,
            "desc": desc,
            "source": source,
            "category": _skill_category(name),
            "content": "\n".join(lines[:60]),
        })

    # Project skills (hooks/skills/*.md)
    proj_skills = WORKSPACE / "hooks" / "skills"
    if proj_skills.exists():
        for f in sorted(proj_skills.glob("*.md")):
            _add_skill(f.stem, f, "project")

    # .claude/skills/*/SKILL.md
    dot_claude_skills = Path.home() / ".claude" / "skills"
    if dot_claude_skills.exists():
        for f in sorted(dot_claude_skills.glob("*/SKILL.md")):
            _add_skill(f.parent.name, f, "user")

    # Plugin skills — dedupe by skill folder name
    plugins_cache = Path.home() / ".claude" / "plugins" / "cache"
    if plugins_cache.exists():
        for f in sorted(plugins_cache.glob("**/SKILL.md")):
            parts = f.parts
            if ".cursor" in parts or ".windsurf" in parts:
                continue
            # Derive plugin name from cache path: …/cache/<registry>/<plugin>/<ver>/skills/<skill-name>/SKILL.md
            try:
                plugin_name = f.parts[f.parts.index("cache") + 2]
            except (ValueError, IndexError):
                plugin_name = "plugin"
            _add_skill(f.parent.name, f, plugin_name)

    # Group by category for HTML
    cat_order = ["Workflow", "Dev", "Review", "Style", "Workspace", "Other"]
    cats: dict[str, list] = {c: [] for c in cat_order}
    for idx, s in enumerate(skill_data):
        c = s["category"]
        if c not in cats:
            cats[c] = []
        cats[c].append((idx, s))

    # Category accent colours
    CAT_COLORS = {
        "Workflow":  "#d97757",  # coral
        "Dev":       "#4ec9b0",  # teal
        "Review":    "#8b7cf6",  # purple
        "Style":     "#f5c842",  # yellow
        "Workspace": "#4ade80",  # green
        "Other":     "#8b8d94",  # dim
    }

    skill_rows_html = ""
    for cat in cat_order:
        items = cats.get(cat, [])
        if not items:
            continue
        color = CAT_COLORS.get(cat, "#8b8d94")
        skill_rows_html += f'<div class="skill-cat-header" style="color:{color}">{cat} <span class="skill-cat-count">{len(items)}</span></div>'
        for idx, s in items:
            src_badge = f'<span class="skill-src skill-src-{s["source"].replace("-","_")}">{s["source"]}</span>' if s["source"] != "project" else ""
            skill_rows_html += f"""<div class="skill-row" data-filter-text="{s['name'].lower()} {s['desc'].lower()} {cat.lower()}" onclick="showSkillModal({idx})">
  <span class="skill-name">/{s['name']}</span>{src_badge}
</div>"""

    skill_data_js = json.dumps(skill_data)

    # Recent prompts HTML (from history.jsonl)
    prompt_rows = ""
    for item in history:
        prompt_rows += f"""
          <div class="prompt-row" data-filter-text="{item['display'].lower()} {item['project'].lower()}">
            <div class="prompt-meta">
              <span class="prompt-time">{item['ts']}</span>
              <span class="prompt-proj">{item['project']}</span>
            </div>
            <div class="prompt-text">{item['display']}</div>
          </div>"""

    # Plugin cards HTML — name + scope badge, click opens modal with details
    plugin_data_js_list = json.dumps(plugins)
    plugin_cards = ""
    for idx, p in enumerate(plugins):
        scope_cls = "badge-pub" if p["scope"] == "global" else "badge-event"
        plugin_cards += f"""
          <div class="plugin-card" data-filter-text="{p['name'].lower()} {p['project'].lower()} {p['scope']}" onclick="showPluginModal({idx})">
            <div class="plugin-name">{p['name']}</div>
            <span class="badge {scope_cls}">{p['scope']}</span>
          </div>"""

    # Model usage rows (table for top-right) + compact badges
    model_rows = ""
    model_badges = ""
    MODEL_COLORS = {"opus": "var(--accent)", "sonnet": "var(--teal)", "haiku": "var(--purple)"}
    for model_name, count in usage.get("top_models", []):
        short = model_name.replace("anthropic--", "").replace("claude-", "")
        # strip version suffix for display: sonnet-4-6 → sonnet
        label = short.split("-")[0] if "-" in short else short
        color = MODEL_COLORS.get(label, "var(--text-dim)")
        pct = ""
        total_model_events = sum(c for _, c in usage.get("top_models", []))
        if total_model_events:
            pct = f" ({count * 100 // total_model_events}%)"
        model_rows += f"<tr><td class='mono' style='color:{color}'>{short}</td><td>{count:,}{pct}</td></tr>"
        model_badges += f'<div class="model-badge" style="--mc:{color}"><span class="model-badge-name">{label}</span><span class="model-badge-count">{count:,}</span></div>'
    if not model_rows:
        model_rows = "<tr><td colspan='2' class='empty-state'>No data yet</td></tr>"
        model_badges = '<div class="empty-state">No data yet</div>'

    # Derived insight values for middle panel
    peak_label, peak_val = usage.get("peak_day", ("—", 0))
    today_events   = usage.get("today_events", 0)
    cache_roi      = usage.get("cache_roi", 0)
    top_project    = usage.get("top_project", "—")
    avg_per_active = usage.get("avg_per_active", 0)
    cache_read_k   = usage.get("total_cache_read", 0) // 1000
    cache_write_k  = usage.get("total_cache_write", 0) // 1000

    # Cheatsheet HTML
    cheatsheet_html, cs_data = _build_cheatsheet(mcps, hooks, skill_data)
    cs_data_js = json.dumps(cs_data)

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{CONFIG["dashboard"]["title"]} Dashboard</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js"></script>
<style>
/* ─── Claude Palette ─────────────────────────────────── */
:root {{
  --bg:        #1a1b1e;
  --surface:   #242528;
  --surface2:  #2d2e32;
  --border:    #3a3b3f;
  --border2:   #4a4b50;
  --text:      #ececec;
  --text-dim:  #8b8d94;
  --text-faint:#555760;
  --accent:    #d97757;   /* Claude coral/orange */
  --accent2:   #c96f46;
  --purple:    #8b7cf6;
  --teal:      #4ec9b0;
  --green:     #4ade80;
  --yellow:    #f5c842;
  --red:       #f87171;
  --radius:    8px;
  --radius-lg: 12px;
  --font:      'Inter', 'SF Pro Display', system-ui, -apple-system, sans-serif;
  --mono:      'JetBrains Mono', 'Fira Code', 'Cascadia Code', monospace;
}}

/* ─── Reset + Base ───────────────────────────────────── */
*, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
html, body {{ height: 100%; overflow: hidden; }}
body {{
  font-family: var(--font);
  background: var(--bg);
  color: var(--text);
  font-size: 13px;
  line-height: 1.5;
}}

/* ─── Layout: Header + Grid ──────────────────────────── */
#header {{
  height: 48px;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  display: flex;
  align-items: center;
  padding: 0 20px;
  gap: 16px;
  position: fixed;
  top: 0; left: 0; right: 0;
  z-index: 100;
}}

#header .logo {{
  display: flex; align-items: center; gap: 8px;
  font-weight: 700; font-size: 14px; color: var(--text);
  letter-spacing: -0.3px;
}}
#header .logo-icon {{
  width: 24px; height: 24px;
  background: linear-gradient(135deg, var(--accent), var(--purple));
  border-radius: 6px;
  display: flex; align-items: center; justify-content: center;
  font-size: 12px;
}}
#header .subtitle {{
  color: var(--text-dim); font-size: 12px;
}}
#header .spacer {{ flex: 1; }}
#header .timestamp {{
  color: var(--text-faint); font-size: 11px; font-family: var(--mono);
}}
#header .refresh-btn {{
  background: var(--surface2); border: 1px solid var(--border);
  color: var(--text-dim); padding: 4px 10px; border-radius: 6px;
  cursor: pointer; font-size: 11px; transition: all 0.15s;
}}
#header .refresh-btn:hover {{ background: var(--border); color: var(--text); }}

/* Global search */
#global-search {{
  background: var(--surface2); border: 1px solid var(--border);
  color: var(--text); padding: 5px 10px; border-radius: 6px;
  font-size: 12px; width: 200px; outline: none;
  font-family: var(--font);
}}
#global-search:focus {{ border-color: var(--accent); box-shadow: 0 0 0 2px rgba(217,119,87,0.15); }}
#global-search::placeholder {{ color: var(--text-faint); }}

/* ─── Dashboard Grid ─────────────────────────────────── */
#dashboard {{
  position: fixed;
  top: 48px; left: 0; right: 0; bottom: 180px;
  display: grid;
  grid-template-columns: var(--col1, 280px) 1fr var(--col3, 300px);
  gap: 1px;
  background: var(--border);
  overflow: hidden;
}}

/* Each column is an independent flex container */
.col-wrap {{
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: var(--bg);
  min-width: 0;
}}

/* ─── Resize handles ─────────────────────────────────── */
.resize-handle {{
  position: absolute;
  z-index: 200;
  background: transparent;
  transition: background 0.15s;
}}
.resize-handle:hover, .resize-handle.dragging {{
  background: rgba(217,119,87,0.35);
}}
.resize-handle.col-handle {{
  top: 0; bottom: 0;
  width: 8px;
  cursor: col-resize;
  transform: translateX(-4px);
}}
/* Row handles sit inside col-wrap, between panels — relative positioning */
.resize-handle.row-handle {{
  position: relative;
  left: 0; right: 0;
  width: 100%;
  height: 5px;
  cursor: row-resize;
  transform: none;
  flex-shrink: 0;
  z-index: 200;
}}

/* ─── Cheatsheet footer ───────────────────────────────── */
#footer-cheatsheet {{
  position: fixed;
  left: 0; right: 0; bottom: 0;
  height: var(--footer-h, 180px);
  min-height: 36px;
  background: var(--surface);
  border-top: 2px solid var(--border);
  display: flex;
  flex-direction: column;
  z-index: 50;
  transition: none;
}}
/* Drag handle on top edge of footer */
#footer-drag {{
  position: absolute;
  top: -5px; left: 0; right: 0;
  height: 10px;
  cursor: row-resize;
  z-index: 60;
  background: transparent;
  transition: background 0.15s;
}}
#footer-drag:hover, #footer-drag.dragging {{
  background: rgba(217,119,87,0.35);
}}
/* Collapsed state: only header bar visible */
#footer-cheatsheet.collapsed #footer-cs-scroll {{
  display: none;
}}
#footer-cheatsheet .panel-header {{
  flex-shrink: 0;
  user-select: none;
}}
#footer-cs-scroll {{
  display: flex;
  flex-direction: row;
  gap: 1px;
  overflow-x: auto;
  overflow-y: hidden;
  flex: 1;
  background: var(--border);
  scrollbar-width: thin;
  scrollbar-color: var(--border2) transparent;
}}
#footer-cs-scroll::-webkit-scrollbar {{ height: 3px; }}
#footer-cs-scroll::-webkit-scrollbar-thumb {{ background: var(--border2); }}

/* ─── Panels ─────────────────────────────────────────── */
.panel {{
  background: var(--bg);
  overflow: hidden;
  display: flex;
  flex-direction: column;
}}
.panel-scroll {{
  overflow-y: auto;
  flex: 1;
  padding: 16px;
  scrollbar-width: thin;
  scrollbar-color: var(--border2) transparent;
}}
.panel-scroll::-webkit-scrollbar {{ width: 4px; }}
.panel-scroll::-webkit-scrollbar-thumb {{ background: var(--border2); border-radius: 2px; }}

.panel-header {{
  padding: 12px 16px 8px;
  border-bottom: 1px solid var(--border);
  display: flex; align-items: center; gap: 8px;
  flex-shrink: 0;
}}
.panel-header[data-collapsible] {{
  cursor: pointer; user-select: none;
}}
.panel-header[data-collapsible]:hover {{ background: var(--surface2); }}
.panel-header[data-collapsible]::after {{
  content: '▾';
  margin-left: auto;
  font-size: 10px;
  color: var(--text-faint);
  transition: transform 0.15s;
  flex-shrink: 0;
}}
.panel-header[data-collapsible].collapsed::after {{
  transform: rotate(-90deg);
}}
/* Hide content within a collapsed section — scoped to wrapper */
.collapsible-section > .panel-header.collapsed ~ * {{
  display: none !important;
}}
.panel-title {{
  font-size: 11px; font-weight: 600; text-transform: uppercase;
  letter-spacing: 0.8px; color: var(--text-dim);
}}
.panel-count {{
  background: var(--surface2); color: var(--text-faint);
  padding: 1px 6px; border-radius: 10px; font-size: 10px;
  font-family: var(--mono);
}}
.panel-spacer {{ flex: 1; }}

/* Panel filter */
.panel-filter {{
  background: var(--surface2); border: 1px solid var(--border);
  color: var(--text); padding: 4px 8px; border-radius: 5px;
  font-size: 11px; width: 110px; outline: none;
  font-family: var(--font);
}}
.panel-filter:focus {{ border-color: var(--accent); }}
.panel-filter::placeholder {{ color: var(--text-faint); }}

/* ─── Grid Areas ─────────────────────────────────────── */
/* Panels use flex sizing within their col-wrap.
   Default heights set here; JS overrides with per-column stored values. */
/* Col 1 */
#panel-models  {{ flex: 0 0 var(--c1r0, 120px); }}
#panel-mcps    {{ flex: 1 1 0; }}         /* fills remaining */
#panel-skills  {{ flex: 0 0 var(--c1r1, 200px); }}

/* Col 2 */
#panel-stats   {{ flex: 0 0 var(--c2r0, 120px); }}
#panel-charts  {{ flex: 1 1 0; }}

/* Col 3 */
#panel-plugins {{ flex: 0 0 var(--c3r0, 160px); }}
#panel-hooks   {{ flex: 1 1 0; }}
#panel-prompts {{ flex: 0 0 var(--c3r1, 180px); }}

/* ─── Stat Cards ─────────────────────────────────────── */
.stat-grid {{
  display: grid; grid-template-columns: repeat(6, 1fr);
  gap: 8px; padding: 10px 14px;
}}
.stat-card {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 10px 10px;
}}
.stat-val {{
  font-size: 18px; font-weight: 700;
  font-family: var(--mono);
  color: var(--text); line-height: 1.1;
}}
.stat-label {{
  font-size: 9px; color: var(--text-dim);
  text-transform: uppercase; letter-spacing: 0.5px;
  margin-top: 3px;
}}
.stat-card.accent .stat-val {{ color: var(--accent); }}
.stat-card.purple .stat-val {{ color: var(--purple); }}
.stat-card.teal .stat-val {{ color: var(--teal); }}
.stat-card.green .stat-val {{ color: var(--green); }}

/* ─── Cards (MCP, etc.) ──────────────────────────────── */
.card {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 10px 12px;
  margin-bottom: 8px;
  display: flex; align-items: center; gap: 10px;
  transition: border-color 0.15s, background 0.15s;
}}
.card:hover {{ border-color: var(--border2); background: var(--surface2); }}
.card[onclick] {{ cursor: pointer; }}
.card-icon {{
  width: 32px; height: 32px;
  background: linear-gradient(135deg, rgba(217,119,87,0.15), rgba(139,124,246,0.15));
  border-radius: 8px;
  display: flex; align-items: center; justify-content: center;
  font-size: 14px; flex-shrink: 0;
  border: 1px solid rgba(217,119,87,0.2);
}}
.card-body {{ flex: 1; min-width: 0; }}
.card-title {{ font-size: 12px; font-weight: 600; color: var(--text); }}
.card-sub {{
  font-size: 10px; color: var(--text-faint);
  font-family: var(--mono);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}}
.card-badge {{
  font-size: 10px; padding: 2px 7px; border-radius: 10px;
  font-weight: 500; flex-shrink: 0;
}}
.card-badge.active {{
  background: rgba(74,222,128,0.12);
  color: var(--green);
  border: 1px solid rgba(74,222,128,0.25);
}}

/* ─── Charts Panel ───────────────────────────────────── */
.chart-wrap {{
  padding: 14px 16px;
}}
.chart-title {{
  font-size: 11px; color: var(--text-dim); margin-bottom: 8px;
  text-transform: uppercase; letter-spacing: 0.5px;
}}
.charts-row {{
  display: grid; grid-template-columns: 1fr 1fr;
  gap: 16px;
}}

/* ─── Activity Feed (kept for internal use) ──────────── */
.activity-row {{
  padding: 9px 0;
  border-bottom: 1px solid var(--border);
  cursor: default;
  transition: background 0.1s;
}}
.activity-row:last-child {{ border-bottom: none; }}
.activity-row:hover {{ background: var(--surface); border-radius: var(--radius); padding: 9px 8px; margin: 0 -8px; }}
.activity-meta {{
  display: flex; align-items: center; gap: 6px; margin-bottom: 2px;
}}

/* ─── Recent Prompts ─────────────────────────────────── */
.prompt-row {{
  padding: 8px 0;
  border-bottom: 1px solid var(--border);
}}
.prompt-row:last-child {{ border-bottom: none; }}
.prompt-row:hover {{ background: var(--surface); border-radius: var(--radius); padding: 8px 6px; margin: 0 -6px; }}
.prompt-meta {{
  display: flex; align-items: center; gap: 8px; margin-bottom: 3px;
}}
.prompt-time {{
  font-size: 10px; color: var(--text-faint); font-family: var(--mono);
  min-width: 72px;
}}
.prompt-proj {{
  font-size: 10px; color: var(--purple); font-family: var(--mono);
  background: rgba(139,124,246,0.08); border: 1px solid rgba(139,124,246,0.2);
  padding: 1px 6px; border-radius: 8px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 120px;
}}
.prompt-text {{
  font-size: 11px; color: var(--text); line-height: 1.4;
  overflow: hidden; display: -webkit-box;
  -webkit-line-clamp: 2; -webkit-box-orient: vertical;
}}
.activity-date {{
  font-size: 10px; color: var(--text-faint); font-family: var(--mono);
  min-width: 38px;
}}
.activity-topic {{
  font-size: 12px; color: var(--text);
}}
.activity-preview {{
  font-size: 11px; color: var(--text-dim);
  margin-top: 3px; line-height: 1.4;
}}

/* ─── Hooks ──────────────────────────────────────────── */
.hook-row {{
  display: flex; align-items: center; justify-content: space-between;
  padding: 7px 0;
  border-bottom: 1px solid rgba(58,59,63,0.5);
}}
.hook-row:last-child {{ border-bottom: none; }}
.hook-active {{ cursor: pointer; }}
.hook-active:hover {{ background: var(--surface); border-radius: var(--radius); padding: 7px 6px; margin: 0 -6px; }}
.hook-event-wrap {{ display: flex; align-items: center; gap: 7px; }}
.hook-dot {{
  width: 6px; height: 6px; border-radius: 50%; flex-shrink: 0;
  background: var(--border2);
}}
.hook-dot.active {{ background: var(--green); box-shadow: 0 0 4px rgba(74,222,128,0.5); }}
.hook-event {{ font-size: 11px; font-weight: 500; color: var(--text); }}
.hook-event.inactive {{ color: var(--text-faint); }}
.hook-script {{ font-size: 10px; font-family: var(--mono); color: var(--teal); }}
.hook-script.inactive {{ color: var(--text-faint); }}

/* ─── Hooks Table (kept for compatibility) ───────────── */
.data-table {{
  width: 100%; border-collapse: collapse;
}}
.data-table th {{
  font-size: 10px; font-weight: 600; text-transform: uppercase;
  letter-spacing: 0.5px; color: var(--text-faint);
  padding: 0 8px 8px; text-align: left;
  border-bottom: 1px solid var(--border);
}}
.data-table td {{
  padding: 7px 8px; border-bottom: 1px solid var(--border);
  font-size: 11px; color: var(--text);
  vertical-align: top;
}}
.data-table tr:last-child td {{ border-bottom: none; }}
.data-table tr:hover td {{ background: var(--surface); }}

/* ─── Badges + Chips ─────────────────────────────────── */
.badge {{
  font-size: 9px; padding: 2px 6px; border-radius: 8px;
  font-weight: 600; text-transform: uppercase; letter-spacing: 0.3px;
}}
.badge-event {{
  background: rgba(139,124,246,0.12); color: var(--purple);
  border: 1px solid rgba(139,124,246,0.25);
}}
.badge-pub {{
  background: rgba(74,222,128,0.1); color: var(--green);
  border: 1px solid rgba(74,222,128,0.2);
}}
.badge-priv {{
  background: rgba(139,141,148,0.1); color: var(--text-faint);
  border: 1px solid rgba(139,141,148,0.2);
}}

/* ─── Skills ─────────────────────────────────────────── */
.skill-cat-header {{
  font-size: 9px; font-weight: 700; text-transform: uppercase;
  letter-spacing: 0.8px; padding: 10px 14px 4px;
  display: flex; align-items: center; gap: 6px;
  border-bottom: 1px solid var(--border);
  margin-top: 2px;
}}
.skill-cat-header:first-child {{ margin-top: 0; }}
.skill-cat-count {{
  background: var(--surface2); color: var(--text-faint);
  padding: 1px 5px; border-radius: 8px; font-size: 9px;
  font-family: var(--mono);
}}
.skill-row {{
  display: flex; align-items: center; gap: 8px;
  padding: 4px 14px;
  border-bottom: 1px solid rgba(58,59,63,0.5);
  cursor: pointer; transition: background 0.1s;
  flex-wrap: wrap;
}}
.skill-row:hover {{ background: var(--surface); }}
.skill-row:last-child {{ border-bottom: none; }}
.skill-name {{
  font-family: var(--mono); font-size: 11px;
  color: var(--accent); white-space: nowrap; flex-shrink: 0;
  min-width: 140px;
}}
.skill-desc {{
  font-size: 10px; color: var(--text-faint);
  line-height: 1.3; flex: 1;
  overflow: hidden; white-space: nowrap; text-overflow: ellipsis;
}}
.skill-src {{
  font-size: 9px; padding: 1px 5px; border-radius: 6px;
  font-weight: 600; flex-shrink: 0; white-space: nowrap;
}}
.skill-src-superpowers {{
  background: rgba(217,119,87,0.12); color: var(--accent);
  border: 1px solid rgba(217,119,87,0.25);
}}
.skill-src-user {{
  background: rgba(139,124,246,0.1); color: var(--purple);
  border: 1px solid rgba(139,124,246,0.2);
}}
.skill-src-plugin {{
  background: rgba(78,201,176,0.1); color: var(--teal);
  border: 1px solid rgba(78,201,176,0.2);
}}

/* ─── Plugin Cards ───────────────────────────────────── */
.plugin-card {{
  display: flex; align-items: center; justify-content: space-between;
  padding: 7px 10px;
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius); margin-bottom: 6px;
  cursor: pointer; transition: border-color 0.15s, background 0.15s;
}}
.plugin-card:hover {{ border-color: var(--purple); background: var(--surface2); }}
.plugin-name {{
  font-size: 12px; font-weight: 500; color: var(--text);
  font-family: var(--mono);
}}

/* ─── Cheatsheet ─────────────────────────────────────── */
.cs-section {{
  background: var(--bg);
  min-width: 190px;
  max-width: 220px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}}
.cs-section-head {{
  padding: 8px 12px 6px;
  border-bottom: 1px solid var(--border);
  font-size: 9px; font-weight: 700;
  text-transform: uppercase; letter-spacing: 0.8px;
  color: var(--text-faint);
  display: flex; align-items: center; gap: 6px;
  flex-shrink: 0;
}}
.cs-section-head .cs-icon {{
  font-size: 11px;
}}
.cs-rows {{
  overflow-y: auto;
  flex: 1;
  padding: 4px 0;
  scrollbar-width: thin;
  scrollbar-color: var(--border2) transparent;
}}
.cs-row {{
  display: flex;
  align-items: baseline;
  gap: 6px;
  padding: 3px 12px;
  transition: background 0.1s;
  cursor: pointer;
}}
.cs-row:hover {{ background: var(--surface2); }}
.cs-key {{
  font-family: var(--mono);
  font-size: 10px;
  color: var(--accent);
  white-space: nowrap;
  flex-shrink: 0;
  min-width: 72px;
}}
.cs-key.cmd {{ color: var(--purple); }}
.cs-key.flag {{ color: var(--teal); }}
.cs-key.shortcut {{
  background: var(--surface2);
  border: 1px solid var(--border2);
  border-radius: 3px;
  padding: 1px 5px;
  font-size: 9px;
  color: var(--text-dim);
  min-width: unset;
}}
.cs-desc {{
  font-size: 10px;
  color: var(--text-faint);
  line-height: 1.3;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}}

/* ─── Responsive ─────────────────────────────────────── */

/* ── Tablet: 600–900px ──────────────────────────────── */
@media (max-width: 900px) {{
  html, body {{ height: auto; overflow: auto; }}

  #header {{
    position: relative;
    top: auto; left: auto; right: auto;
    height: auto; min-height: 48px;
    flex-wrap: wrap; gap: 8px; padding: 10px 14px;
  }}
  #header .subtitle, #header .timestamp {{ display: none; }}
  #header #global-search {{ width: 100%; order: 10; }}
  .resize-handle {{ display: none !important; }}

  /* Dashboard: 2-col grid, col-2 spans full height on left */
  /* !important beats JS-stamped inline styles on resize */
  #dashboard {{
    position: relative !important;
    top: auto !important; left: auto !important; right: auto !important; bottom: auto !important;
    height: auto !important; overflow: visible !important;
    display: grid !important;
    grid-template-columns: 55fr 45fr !important;
    grid-template-rows: auto auto !important;
    gap: 1px;
    background: var(--border);
  }}
  #col-1 {{ grid-column: 2 !important; grid-row: 1 !important; }}
  #col-2 {{ grid-column: 1 !important; grid-row: 1 / 3 !important; min-height: 100svh; }}
  #col-3 {{ grid-column: 2 !important; grid-row: 2 !important; }}

  /* col-wraps: natural height, scroll inside */
  .col-wrap {{
    height: auto !important;
    flex: none !important;
    overflow-y: auto;
    overflow-x: hidden;
    background: var(--bg);
  }}
  .panel {{ flex: none !important; height: auto !important; min-height: unset !important; }}
  .panel-scroll {{ overflow: visible; flex: none; height: auto; max-height: none; }}

  /* Stat/chart layout */
  .stat-grid {{ grid-template-columns: repeat(3, 1fr); }}
  .charts-row {{ grid-template-columns: 1fr; }}
  .insight-grid {{ grid-template-columns: 1fr 1fr; }}

  /* Footer: inline below dashboard, stacked sections */
  #footer-cheatsheet {{
    position: relative !important; left: auto !important; right: auto !important; bottom: auto !important;
    height: auto !important; min-height: unset;
    border-top: 2px solid var(--border);
  }}
  #footer-drag {{ display: none; }}
  #footer-toggle {{ display: none; }}
  #footer-cs-scroll {{
    display: grid !important;
    grid-template-columns: 1fr 1fr;
    overflow: visible; height: auto;
    background: var(--border); gap: 1px;
  }}
  .cs-section {{
    min-width: 0; max-width: none; width: 100%;
    background: var(--bg);
    border-bottom: none;
  }}
  .cs-section:last-child:nth-child(odd) {{ grid-column: 1 / -1; }}
  .cs-rows {{ overflow: visible; max-height: none; flex: none; }}
}}

/* ── Mobile: <600px — single column stack ────────────── */
@media (max-width: 600px) {{
  #dashboard {{
    display: flex !important;
    flex-direction: column;
    height: auto;
  }}
  #col-1 {{ order: 2; grid-column: unset; grid-row: unset; }}
  #col-2 {{ order: 1; grid-column: unset; grid-row: unset; min-height: unset; }}
  #col-3 {{ order: 3; grid-column: unset; grid-row: unset; }}
  .col-wrap {{ width: 100%; }}

  /* Quick Reference: 2-per-row grid */
  #footer-cs-scroll {{
    display: grid !important;
    grid-template-columns: 1fr 1fr;
    gap: 0; background: var(--border);
  }}
  .cs-section {{
    border-right: 1px solid var(--border);
    border-bottom: 1px solid var(--border);
  }}
  .cs-section:last-child:nth-child(odd) {{ grid-column: 1 / -1; }}

  .stat-grid {{ grid-template-columns: repeat(2, 1fr); }}
  .insight-grid {{ grid-template-columns: 1fr; }}
  #header .refresh-btn {{ display: none; }}
}}

/* ─── Utilities ──────────────────────────────────────── */
.mono {{ font-family: var(--mono); }}
.truncate {{ overflow: hidden; white-space: nowrap; text-overflow: ellipsis; max-width: 200px; }}
.empty-state {{
  color: var(--text-faint); font-size: 12px;
  padding: 20px 0; text-align: center; line-height: 1.6;
}}
.hidden {{ display: none !important; }}

/* Model usage */
.model-table-wrap {{ padding: 0 16px 14px; }}
.model-mini-wrap {{
  padding: 8px 14px 10px;
  border-bottom: 1px solid var(--border);
  flex-shrink: 0;
}}
.model-badges {{
  display: flex; flex-wrap: wrap; gap: 6px;
  padding: 6px 0 0;
}}
.model-badge {{
  display: flex; align-items: center; gap: 6px;
  background: var(--surface2); border: 1px solid var(--border);
  border-radius: var(--radius); padding: 5px 10px;
  border-left: 3px solid var(--mc, var(--border2));
}}
.model-badge-name {{
  font-family: var(--mono); font-size: 11px;
  color: var(--mc, var(--text));
}}
.model-badge-count {{
  font-size: 10px; color: var(--text-dim);
}}

/* Insight cards */
.insight-grid {{
  display: grid; grid-template-columns: 1fr 1fr;
  gap: 8px; padding: 12px 16px 4px;
}}
.insight-card {{
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius); padding: 10px 12px;
  display: flex; align-items: center; gap: 10px;
}}
.insight-icon {{ font-size: 18px; flex-shrink: 0; }}
.insight-val {{
  font-size: 20px; font-weight: 700; font-family: var(--mono);
  color: var(--text); line-height: 1.1;
}}
.insight-val-sm {{ font-size: 13px; }}
.insight-label {{
  font-size: 9px; color: var(--text-dim);
  text-transform: uppercase; letter-spacing: 0.4px; margin-top: 2px;
}}

/* ─── Scrollbar (webkit) ─────────────────────────────── */
::-webkit-scrollbar {{ width: 4px; }}
::-webkit-scrollbar-track {{ background: transparent; }}
::-webkit-scrollbar-thumb {{ background: var(--border2); border-radius: 2px; }}

/* ─── Modal ──────────────────────────────────────────── */
#modal-overlay {{
  display: none;
  position: fixed; inset: 0;
  background: rgba(0,0,0,0.65);
  backdrop-filter: blur(4px);
  z-index: 1000;
  align-items: center;
  justify-content: center;
}}
#modal-overlay.open {{ display: flex; }}
#modal-box {{
  background: var(--surface);
  border: 1px solid var(--border2);
  border-radius: var(--radius-lg);
  width: min(520px, 92vw);
  max-height: 80vh;
  overflow: hidden;
  display: flex; flex-direction: column;
  box-shadow: 0 24px 60px rgba(0,0,0,0.6);
  animation: modal-in 0.15s ease;
}}
@keyframes modal-in {{
  from {{ transform: scale(0.95) translateY(8px); opacity: 0; }}
  to   {{ transform: scale(1) translateY(0); opacity: 1; }}
}}
#modal-header {{
  padding: 16px 20px 12px;
  border-bottom: 1px solid var(--border);
  display: flex; align-items: flex-start; gap: 12px;
}}
#modal-icon {{
  width: 36px; height: 36px; flex-shrink: 0;
  background: linear-gradient(135deg, rgba(217,119,87,0.2), rgba(139,124,246,0.2));
  border: 1px solid rgba(217,119,87,0.3);
  border-radius: 9px;
  display: flex; align-items: center; justify-content: center;
  font-size: 16px;
}}
#modal-title {{
  font-size: 15px; font-weight: 700; color: var(--text);
  line-height: 1.2;
}}
#modal-subtitle {{
  font-size: 12px; color: var(--text-dim); margin-top: 2px;
}}
#modal-close {{
  margin-left: auto; background: none; border: none;
  color: var(--text-faint); font-size: 18px; cursor: pointer;
  padding: 0 0 0 12px; line-height: 1;
  transition: color 0.15s;
}}
#modal-close:hover {{ color: var(--text); }}
#modal-body {{
  padding: 16px 20px;
  overflow-y: auto;
  flex: 1;
  scrollbar-width: thin;
  scrollbar-color: var(--border2) transparent;
}}
.modal-row {{
  display: flex; gap: 10px; margin-bottom: 10px;
  align-items: flex-start;
}}
.modal-label {{
  font-size: 10px; text-transform: uppercase; letter-spacing: 0.6px;
  color: var(--text-faint); padding-top: 2px;
  width: 72px; flex-shrink: 0;
}}
.modal-value {{
  font-size: 12px; color: var(--text);
  font-family: var(--mono);
  background: var(--surface2); border: 1px solid var(--border);
  padding: 5px 9px; border-radius: 5px;
  flex: 1; word-break: break-all; line-height: 1.5;
}}
.modal-pre {{
  font-size: 11px; font-family: var(--mono); color: var(--text-dim);
  background: var(--surface2); border: 1px solid var(--border);
  border-radius: var(--radius); padding: 12px;
  white-space: pre-wrap; word-break: break-word;
  max-height: 300px; overflow-y: auto; line-height: 1.5;
  width: 100%;
}}
</style>
</head>
<body>

<!-- ─── Modal ───────────────────────────────────────────── -->
<div id="modal-overlay" onclick="closeModal(event)">
  <div id="modal-box">
    <div id="modal-header">
      <div id="modal-icon">⬡</div>
      <div>
        <div id="modal-title"></div>
        <div id="modal-subtitle"></div>
      </div>
      <button id="modal-close" onclick="closeModalNow()">✕</button>
    </div>
    <div id="modal-body"></div>
  </div>
</div>

<!-- ─── Header ──────────────────────────────────────────── -->
<div id="header">
  <div class="logo">
    <div class="logo-icon">⬡</div>
    Claude OS
  </div>
  <span class="subtitle">{CONFIG["dashboard"]["subtitle"]}</span>
  <div class="spacer"></div>
  <input id="global-search" type="text" placeholder="Search everything…" oninput="globalSearch(this.value)">
  <span class="timestamp">Generated {now_str}</span>
  <button class="refresh-btn" onclick="resetLayout()" title="Reset panel sizes to default" style="margin-right:4px">⊞ Reset</button>
  <button class="refresh-btn" onclick="window.location.reload()">↺ Refresh</button>
</div>

<!-- ─── Dashboard Grid ──────────────────────────────────── -->
<div id="dashboard">

  <!-- ─── Col 1 ────────────────────────────────────────── -->
  <div class="col-wrap" id="col-1">
    <!-- Models Used -->
    <div class="panel" id="panel-models">
      <div class="collapsible-section">
        <div class="panel-header" data-collapsible>
          <span class="panel-title">Models Used</span>
        </div>
        <div class="model-mini-wrap">
          <div class="model-badges">{model_badges}</div>
        </div>
      </div>
    </div>
    <div class="resize-handle row-handle" data-col="1" data-idx="0"></div>
    <!-- MCPs -->
    <div class="panel" id="panel-mcps">
      <div class="collapsible-section">
        <div class="panel-header" data-collapsible>
          <span class="panel-title">MCP Servers</span>
          <span class="panel-count" id="mcp-count">{len(mcps)}</span>
          <div class="panel-spacer"></div>
          <input class="panel-filter" type="text" placeholder="filter…" oninput="filterPanel('panel-mcps', this.value, '.mcp-card')">
        </div>
        <div class="panel-scroll">
          {mcp_cards if mcp_cards else '<div class="empty-state">No MCP servers configured.</div>'}
        </div>
      </div>
    </div>
    <div class="resize-handle row-handle" data-col="1" data-idx="1"></div>
    <!-- Skills -->
    <div class="panel" id="panel-skills">
      <div class="collapsible-section">
        <div class="panel-header" data-collapsible>
          <span class="panel-title">Skills</span>
          <span class="panel-count">{len(skill_data)}</span>
          <div class="panel-spacer"></div>
          <input class="panel-filter" type="text" placeholder="filter…" oninput="filterPanel('panel-skills', this.value, '.skill-row')">
        </div>
        <div class="panel-scroll">
          {skill_rows_html if skill_rows_html else '<div class="empty-state">No skills found.</div>'}
        </div>
      </div>
    </div>
  </div><!-- /#col-1 -->

  <!-- ─── Col 2 ────────────────────────────────────────── -->
  <div class="col-wrap" id="col-2">
    <!-- Stats -->
    <div class="panel" id="panel-stats">
      <div class="collapsible-section">
        <div class="panel-header" data-collapsible>
          <span class="panel-title">Stats</span>
        </div>
        <div class="stat-grid">
        <div class="stat-card accent">
          <div class="stat-val">{usage.get('total_sessions', 0):,}</div>
          <div class="stat-label">Sessions</div>
        </div>
        <div class="stat-card purple">
          <div class="stat-val">{usage.get('active_days', 0)}</div>
          <div class="stat-label">Active Days (30d)</div>
        </div>
        <div class="stat-card teal">
          <div class="stat-val">{usage.get('total_input', 0) // 1000}k</div>
          <div class="stat-label">Input Tokens</div>
        </div>
        <div class="stat-card green">
          <div class="stat-val">{usage.get('total_output', 0) // 1000}k</div>
          <div class="stat-label">Output Tokens</div>
        </div>
        <div class="stat-card accent">
          <div class="stat-val">{today_events}</div>
          <div class="stat-label">Today</div>
        </div>
        <div class="stat-card teal">
          <div class="stat-val">{cache_roi}%</div>
          <div class="stat-label">Cache ROI</div>
        </div>
      </div>
      </div><!-- /collapsible-section -->
    </div>
    <div class="resize-handle row-handle" data-col="2" data-idx="0"></div>
    <!-- Charts -->
    <div class="panel" id="panel-charts">
      <div class="collapsible-section">
        <div class="panel-header" data-collapsible>
          <span class="panel-title">Activity</span>
        </div>
      <div class="panel-scroll">
        <div class="chart-wrap">
          <div class="charts-row">
            <div>
              <div class="chart-title">Last 30 Days</div>
              <canvas id="chart-daily" height="130"></canvas>
            </div>
            <div>
              <div class="chart-title">By Hour of Day</div>
              <canvas id="chart-hourly" height="130"></canvas>
            </div>
          </div>
        </div>
        <div class="insight-grid">
          <div class="insight-card">
            <div class="insight-icon">📈</div>
            <div class="insight-body">
              <div class="insight-val">{peak_val}</div>
              <div class="insight-label">Peak day ({peak_label})</div>
            </div>
          </div>
          <div class="insight-card">
            <div class="insight-icon">⚡</div>
            <div class="insight-body">
              <div class="insight-val">{avg_per_active}</div>
              <div class="insight-label">Avg events / active day</div>
            </div>
          </div>
          <div class="insight-card">
            <div class="insight-icon">💾</div>
            <div class="insight-body">
              <div class="insight-val">{cache_read_k}k</div>
              <div class="insight-label">Cache tokens read ({cache_roi}% ROI)</div>
            </div>
          </div>
          <div class="insight-card">
            <div class="insight-icon">📁</div>
            <div class="insight-body">
              <div class="insight-val insight-val-sm">{top_project}</div>
              <div class="insight-label">Most active project</div>
            </div>
          </div>
        </div>
      </div>
      </div><!-- /collapsible-section -->
    </div>
  </div><!-- /#col-2 -->

  <!-- ─── Col 3 ────────────────────────────────────────── -->
  <div class="col-wrap" id="col-3">
    <!-- Plugins -->
    <div class="panel" id="panel-plugins">
      <div class="collapsible-section">
        <div class="panel-header" data-collapsible>
          <span class="panel-title">Plugins</span>
          <span class="panel-count">{len(plugins)}</span>
          <div class="panel-spacer"></div>
          <input class="panel-filter" type="text" placeholder="filter…" oninput="filterPanel('panel-plugins', this.value, '.plugin-card')">
        </div>
        <div class="panel-scroll" style="padding:8px 12px">
          {plugin_cards if plugin_cards else '<div class="empty-state">No plugins installed.</div>'}
        </div>
      </div>
    </div>
    <div class="resize-handle row-handle" data-col="3" data-idx="0"></div>
    <!-- Hooks -->
    <div class="panel" id="panel-hooks">
      <div class="collapsible-section">
        <div class="panel-header" data-collapsible>
          <span class="panel-title">Hooks</span>
          <span class="panel-count">{len(hook_data)} active / 7</span>
          <div class="panel-spacer"></div>
          <input class="panel-filter" type="text" placeholder="filter…" oninput="filterPanel('panel-hooks', this.value, '.hook-row')">
        </div>
        <div class="panel-scroll" style="padding:6px 14px">
          {hook_rows}
        </div>
      </div>
    </div>
    <div class="resize-handle row-handle" data-col="3" data-idx="1"></div>
    <!-- Recent Prompts -->
    <div class="panel" id="panel-prompts">
      <div class="collapsible-section">
        <div class="panel-header" data-collapsible>
          <span class="panel-title">Recent Prompts</span>
          <span class="panel-count">{len(history)}</span>
          <div class="panel-spacer"></div>
          <input class="panel-filter" type="text" placeholder="filter…" oninput="filterPanel('panel-prompts', this.value, '.prompt-row')">
        </div>
        <div class="panel-scroll" style="padding:10px 14px">
          {prompt_rows if prompt_rows else '<div class="empty-state">No history yet.</div>'}
        </div>
      </div>
    </div>
  </div><!-- /#col-3 -->

  <!-- Col resize handles (positioned by JS) -->
  <div class="resize-handle col-handle" id="handle-col1" title="Drag to resize column"></div>
  <div class="resize-handle col-handle" id="handle-col3" title="Drag to resize column"></div>

</div><!-- /#dashboard -->

<!-- ─── Cheatsheet: fixed footer ────────────────────────── -->
<div id="footer-cheatsheet">
  <div id="footer-drag" title="Drag to resize · Double-click to collapse/expand"></div>
  <div class="panel-header">
    <span class="panel-title">Quick Reference</span>
    <span class="panel-count">⌨ shortcuts · / commands · --flags · workflow</span>
    <div class="panel-spacer"></div>
    <button class="refresh-btn" id="footer-toggle" onclick="toggleFooter()" title="Collapse/expand" style="font-size:12px;padding:2px 8px">▾</button>
  </div>
  <div id="footer-cs-scroll">
    {cheatsheet_html}
  </div>
</div>

<script>
// ─── Charts ─────────────────────────────────────────────────────────────────
const chartDefaults = {{
  plugins: {{
    legend: {{ display: false }},
    tooltip: {{
      backgroundColor: '#242528',
      titleColor: '#ececec',
      bodyColor: '#8b8d94',
      borderColor: '#3a3b3f',
      borderWidth: 1,
    }}
  }},
  scales: {{
    x: {{ ticks: {{ color: '#555760', font: {{ size: 9 }} }}, grid: {{ color: '#2d2e32' }} }},
    y: {{ ticks: {{ color: '#555760', font: {{ size: 9 }} }}, grid: {{ color: '#2d2e32' }}, beginAtZero: true }}
  }}
}};

new Chart(document.getElementById('chart-daily'), {{
  type: 'bar',
  data: {{
    labels: {last30_labels_js},
    datasets: [{{
      data: {last30_values_js},
      backgroundColor: 'rgba(217,119,87,0.5)',
      borderColor: 'rgba(217,119,87,0.8)',
      borderWidth: 1,
      borderRadius: 2,
    }}]
  }},
  options: {{ ...chartDefaults, animation: {{ duration: 400 }} }}
}});

new Chart(document.getElementById('chart-hourly'), {{
  type: 'line',
  data: {{
    labels: {hourly_labels_js},
    datasets: [{{
      data: {hourly_values_js},
      borderColor: '#8b7cf6',
      backgroundColor: 'rgba(139,124,246,0.1)',
      borderWidth: 2,
      pointRadius: 2,
      pointBackgroundColor: '#8b7cf6',
      fill: true,
      tension: 0.4,
    }}]
  }},
  options: {{ ...chartDefaults, animation: {{ duration: 400 }} }}
}});

// ─── Filter ──────────────────────────────────────────────────────────────────
function filterPanel(panelId, query, selector) {{
  const panel = document.getElementById(panelId);
  const items = panel.querySelectorAll(selector);
  const q = query.toLowerCase().trim();
  let shown = 0;
  items.forEach(el => {{
    const text = el.getAttribute('data-filter-text') || el.textContent;
    const match = !q || text.toLowerCase().includes(q);
    el.classList.toggle('hidden', !match);
    if (match) shown++;
  }});
  // update count badge if present
  const countEl = panel.querySelector('.panel-count');
  if (countEl) countEl.textContent = q ? shown : items.length;
}}

// ─── Global search ───────────────────────────────────────────────────────────
function globalSearch(query) {{
  const q = query.toLowerCase().trim();
  filterPanel('panel-mcps', q, '.mcp-card');
  filterPanel('panel-hooks', q, '.hook-row');
  filterPanel('panel-prompts', q, '.prompt-row');
  filterPanel('panel-plugins', q, '.plugin-card');
  filterPanel('panel-skills', q, '.skill-row');
  filterPanel('footer-cheatsheet', q, '.cs-row');
}}

// ─── Collapsible panel headers ───────────────────────────────────────────────
(function() {{
  const STORE_KEY = 'claude-os-collapsed-v1';

  function loadCollapsed() {{
    try {{ return new Set(JSON.parse(localStorage.getItem(STORE_KEY) || '[]')); }}
    catch {{ return new Set(); }}
  }}
  function saveCollapsed(set) {{
    try {{ localStorage.setItem(STORE_KEY, JSON.stringify([...set])); }} catch {{}}
  }}

  const collapsed = loadCollapsed();

  // Each collapsible header gets a stable key from its panel-title text
  document.querySelectorAll('.panel-header[data-collapsible]').forEach(hdr => {{
    const key = (hdr.querySelector('.panel-title') || hdr).textContent.trim();
    if (collapsed.has(key)) hdr.classList.add('collapsed');

    hdr.addEventListener('click', e => {{
      // Don't collapse when clicking the filter input inside the header
      if (e.target.closest('input')) return;
      hdr.classList.toggle('collapsed');
      if (hdr.classList.contains('collapsed')) collapsed.add(key);
      else collapsed.delete(key);
      saveCollapsed(collapsed);
    }});
  }});
}})();

// ─── Keyboard shortcut ───────────────────────────────────────────────────────
document.addEventListener('keydown', e => {{
  if ((e.metaKey || e.ctrlKey) && e.key === 'k') {{
    e.preventDefault();
    document.getElementById('global-search').focus();
    document.getElementById('global-search').select();
  }}
  if (e.key === 'Escape') {{
    if (document.getElementById('modal-overlay').classList.contains('open')) {{
      closeModalNow();
      return;
    }}
    const gs = document.getElementById('global-search');
    gs.value = '';
    globalSearch('');
    gs.blur();
  }}
}});

// ─── Modal data ──────────────────────────────────────────────────────────────
const MCP_DATA = {mcp_data_js};
const HOOK_DATA = {hook_data_js};
const SKILL_DATA = {skill_data_js};
const PLUGIN_DATA = {plugin_data_js_list};
const CS_DATA = {cs_data_js};

function openModal(icon, title, subtitle, bodyHtml) {{
  document.getElementById('modal-icon').textContent = icon;
  document.getElementById('modal-title').textContent = title;
  document.getElementById('modal-subtitle').textContent = subtitle;
  document.getElementById('modal-body').innerHTML = bodyHtml;
  document.getElementById('modal-overlay').classList.add('open');
}}

function closeModal(e) {{
  if (e.target === document.getElementById('modal-overlay')) closeModalNow();
}}
function closeModalNow() {{
  document.getElementById('modal-overlay').classList.remove('open');
}}

function row(label, value) {{
  return `<div class="modal-row"><span class="modal-label">${{label}}</span><span class="modal-value">${{value}}</span></div>`;
}}

function showMcpModal(name) {{
  const d = MCP_DATA[name];
  if (!d) return;
  const args = d.args.length ? d.args.join(' ') : '—';
  const env = d.env.length ? d.env.join(', ') : '—';
  const body = row('Purpose', d.purpose)
             + row('Command', d.command)
             + row('Args', args)
             + row('Env keys', env);
  openModal('⬡', name, 'MCP Server', body);
}}

function showHookModal(idx) {{
  const d = HOOK_DATA[idx];
  if (!d) return;
  const body = row('Event', d.event)
             + row('Trigger', d.desc || '—')
             + `<div class="modal-row"><span class="modal-label">Script</span><pre class="modal-pre">${{d.command}}</pre></div>`;
  openModal('⚙', d.event, 'Active Hook', body);
}}

function showSkillModal(idx) {{
  const d = SKILL_DATA[idx];
  if (!d) return;
  const body = `<div class="modal-row"><span class="modal-label">Desc</span><span class="modal-value">${{d.desc || '—'}}</span></div>`
             + `<div class="modal-row" style="align-items:flex-start"><span class="modal-label">Content</span><pre class="modal-pre">${{d.content}}</pre></div>`;
  openModal('/', d.name, 'Skill · ' + (d.category || ''), body);
}}

function showPluginModal(idx) {{
  const d = PLUGIN_DATA[idx];
  if (!d) return;
  const scopeLabel = d.scope === 'global' ? '🌍 global' : '📁 project';
  const body = row('Name', d.name)
             + row('Version', d.version)
             + row('Scope', scopeLabel)
             + row('Project', d.project)
             + row('Registry key', d.key);
  openModal('🔌', d.name, 'Installed Plugin · v' + d.version, body);
}}

function showCsModal(idx) {{
  const d = CS_DATA[idx];
  if (!d) return;
  const body = row('Section', d.section)
             + row('Key / Command', d.key)
             + row('Description', d.desc)
             + (d.detail ? `<div class="modal-row" style="align-items:flex-start"><span class="modal-label">Detail</span><pre class="modal-pre">${{d.detail}}</pre></div>` : '');
  openModal(d.icon, d.key, d.section, body);
}}

// ─── Grid Resize Engine ──────────────────────────────────────────────────────
(function() {{
  const STORAGE_KEY = 'claude-os-layout-v2';
  const MIN_COL = 180;
  const MIN_PANEL = 60;
  const dash = document.getElementById('dashboard');

  // ── Defaults ──────────────────────────────────────────────────────────────
  // rows[colId] = array of pixel heights for panels 0..N-2 (last panel fills)
  const defaults = {{
    col1: 280, col3: 300,
    rows: {{ '1': [120, 200], '2': [130], '3': [200, null] }}
  }};

  // ── Load / Save ────────────────────────────────────────────────────────────
  function loadLayout() {{
    try {{
      const s = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null');
      return s || JSON.parse(JSON.stringify(defaults));
    }} catch {{ return JSON.parse(JSON.stringify(defaults)); }}
  }}
  function saveLayout() {{
    try {{ localStorage.setItem(STORAGE_KEY, JSON.stringify(layout)); }} catch {{}}
  }}

  let layout = loadLayout();

  function isResponsive() {{ return window.innerWidth <= 900; }}

  // ── Apply column widths ────────────────────────────────────────────────────

  function applyColWidths() {{
    if (isResponsive()) {{
      // Clear inline style so media query CSS takes over
      dash.style.gridTemplateColumns = '';
      return;
    }}
    const w = dash.offsetWidth;
    const col1 = Math.max(MIN_COL, Math.min(layout.col1, w - MIN_COL * 2));
    const col3 = Math.max(MIN_COL, Math.min(layout.col3, w - col1 - MIN_COL));
    dash.style.gridTemplateColumns = col1 + 'px 1fr ' + col3 + 'px';
    positionColHandles(col1, col3);
  }}

  // ── Apply per-column panel heights ─────────────────────────────────────────
  // For a col with N panels: panels 0..N-2 get fixed height, panel N-1 gets flex:1
  const COL_PANELS = {{
    '1': ['panel-models', 'panel-mcps', 'panel-skills'],
    '2': ['panel-stats', 'panel-charts'],
    '3': ['panel-plugins', 'panel-hooks', 'panel-prompts'],
  }};

  function applyColRows(colId) {{
    const panelIds = COL_PANELS[colId];
    if (isResponsive()) {{
      // Clear inline styles so CSS media query takes over
      panelIds.forEach(id => {{
        const el = document.getElementById(id);
        if (el) {{ el.style.flex = ''; el.style.height = ''; el.style.minHeight = ''; }}
      }});
      return;
    }}
    const heights = (layout.rows[colId] || []);
    const colEl = document.getElementById('col-' + colId);
    if (!colEl) return;
    const colH = colEl.offsetHeight;

    panelIds.forEach((id, i) => {{
      const el = document.getElementById(id);
      if (!el) return;
      if (i === panelIds.length - 1) {{
        // Last panel fills remaining space
        el.style.flex = '1 1 0';
        el.style.minHeight = MIN_PANEL + 'px';
        el.style.height = '';
      }} else {{
        const h = heights[i] != null
          ? Math.max(MIN_PANEL, Math.min(heights[i], colH - MIN_PANEL))
          : null;
        if (h !== null) {{
          el.style.flex = '0 0 ' + h + 'px';
          el.style.height = h + 'px';
        }}
      }}
    }});
  }}

  function applyLayout() {{
    applyColWidths();
    ['1','2','3'].forEach(applyColRows);
  }}

  // ── Col handle positioning ─────────────────────────────────────────────────
  function positionColHandles(col1, col3) {{
    const rect = dash.getBoundingClientRect();
    const gap = 1;
    const h1 = document.getElementById('handle-col1');
    if (h1) {{
      h1.style.left = (col1 + gap / 2) + 'px';
      h1.style.top = '0'; h1.style.bottom = '0'; h1.style.width = '8px';
    }}
    const computed = window.getComputedStyle(dash);
    const cols = computed.gridTemplateColumns.split(' ').map(parseFloat);
    const h3 = document.getElementById('handle-col3');
    if (h3 && cols.length >= 2) {{
      const x = cols[0] + gap + cols[1] + gap / 2;
      h3.style.left = x + 'px';
      h3.style.top = '0'; h3.style.bottom = '0'; h3.style.width = '8px';
    }}
  }}

  // ── Drag helper ────────────────────────────────────────────────────────────
  function makeDraggable(el, axis, onMove) {{
    el.addEventListener('mousedown', e => {{
      if (e.target.closest('input')) return;
      e.preventDefault();
      el.classList.add('dragging');
      const startX = e.clientX, startY = e.clientY;
      const startVal = onMove.getStart();

      function move(e) {{
        onMove.drag(axis === 'col' ? e.clientX - startX : e.clientY - startY, startVal);
      }}
      function up() {{
        el.classList.remove('dragging');
        document.removeEventListener('mousemove', move);
        document.removeEventListener('mouseup', up);
        saveLayout();
      }}
      document.addEventListener('mousemove', move);
      document.addEventListener('mouseup', up);
    }});
  }}

  // ── Col handles ───────────────────────────────────────────────────────────
  const hcol1 = document.getElementById('handle-col1');
  const hcol3 = document.getElementById('handle-col3');

  if (hcol1) {{
    makeDraggable(hcol1, 'col', {{
      getStart: () => layout.col1,
      drag: (d, start) => {{ layout.col1 = Math.max(MIN_COL, start + d); applyLayout(); }},
    }});
    hcol1.addEventListener('dblclick', () => {{
      layout.col1 = defaults.col1; applyLayout(); saveLayout();
    }});
  }}
  if (hcol3) {{
    makeDraggable(hcol3, 'col', {{
      getStart: () => layout.col3,
      drag: (d, start) => {{ layout.col3 = Math.max(MIN_COL, start - d); applyLayout(); }},
    }});
    hcol3.addEventListener('dblclick', () => {{
      layout.col3 = defaults.col3; applyLayout(); saveLayout();
    }});
  }}

  // ── Per-column row handles ─────────────────────────────────────────────────
  document.querySelectorAll('.resize-handle.row-handle[data-col]').forEach(handle => {{
    const colId = handle.getAttribute('data-col');
    const idx   = parseInt(handle.getAttribute('data-idx'), 10);

    makeDraggable(handle, 'row', {{
      getStart: () => {{
        // Measure current rendered height of the panel above this handle
        const panelId = COL_PANELS[colId][idx];
        const el = document.getElementById(panelId);
        return el ? el.offsetHeight : 120;
      }},
      drag: (dy, startH) => {{
        if (!layout.rows[colId]) layout.rows[colId] = [];
        layout.rows[colId][idx] = Math.max(MIN_PANEL, startH + dy);
        applyColRows(colId);
      }},
    }});

    handle.addEventListener('dblclick', () => {{
      if (layout.rows[colId]) layout.rows[colId][idx] = defaults.rows[colId]?.[idx] ?? null;
      applyColRows(colId);
      saveLayout();
    }});
  }});

  // ── Init ───────────────────────────────────────────────────────────────────
  applyLayout();
  window.addEventListener('resize', applyLayout);

  window.resetLayout = function() {{
    layout = JSON.parse(JSON.stringify(defaults));
    saveLayout();
    applyLayout();
  }};
}})();

// ─── Footer (cheatsheet) resize + collapse ───────────────────────────────────
(function() {{
  const FOOTER_KEY = 'claude-os-footer-v1';
  const HEADER_H = 36;   // collapsed height (panel-header only)
  const DEFAULT_H = 180;
  const MIN_H = HEADER_H;
  const MAX_H = () => window.innerHeight - 200;

  const footer = document.getElementById('footer-cheatsheet');
  const dash   = document.getElementById('dashboard');
  const handle = document.getElementById('footer-drag');
  const btn    = document.getElementById('footer-toggle');

  function loadFooter() {{
    try {{ return JSON.parse(localStorage.getItem(FOOTER_KEY) || 'null') || {{ h: DEFAULT_H, collapsed: false }}; }}
    catch(e) {{ return {{ h: DEFAULT_H, collapsed: false }}; }}
  }}
  function saveFooter(state) {{
    try {{ localStorage.setItem(FOOTER_KEY, JSON.stringify(state)); }} catch(e) {{}}
  }}

  let state = loadFooter();

  function applyFooter() {{
    if (window.innerWidth <= 900) {{
      footer.style.height = '';
      footer.style.setProperty('--footer-h', '');
      if (dash) dash.style.bottom = '';
      return;
    }}
    const h = state.collapsed ? HEADER_H : Math.max(MIN_H, Math.min(state.h, MAX_H()));
    footer.style.setProperty('--footer-h', h + 'px');
    footer.style.height = h + 'px';
    dash.style.bottom = h + 'px';
    footer.classList.toggle('collapsed', state.collapsed);
    btn.textContent = state.collapsed ? '▴' : '▾';
  }}

  // Drag handle
  handle.addEventListener('mousedown', e => {{
    e.preventDefault();
    handle.classList.add('dragging');
    const startY = e.clientY;
    const startH = footer.offsetHeight;

    function onMove(e) {{
      const dy = startY - e.clientY;   // drag up → increase height
      state.h = Math.max(MIN_H, Math.min(startH + dy, MAX_H()));
      state.collapsed = state.h <= HEADER_H + 10;
      applyFooter();
    }}
    function onUp() {{
      handle.classList.remove('dragging');
      saveFooter(state);
      document.removeEventListener('mousemove', onMove);
      document.removeEventListener('mouseup', onUp);
    }}
    document.addEventListener('mousemove', onMove);
    document.addEventListener('mouseup', onUp);
  }});

  // Double-click handle → toggle collapse/expand
  handle.addEventListener('dblclick', () => {{
    state.collapsed = !state.collapsed;
    if (!state.collapsed && state.h <= HEADER_H + 10) state.h = DEFAULT_H;
    applyFooter();
    saveFooter(state);
  }});

  // Toggle button
  window.toggleFooter = function() {{
    state.collapsed = !state.collapsed;
    if (!state.collapsed && state.h <= HEADER_H + 10) state.h = DEFAULT_H;
    applyFooter();
    saveFooter(state);
  }};

  applyFooter();
  window.addEventListener('resize', applyFooter);
}})();
</script>
</body>
</html>"""

    dest = WL_STATIC / "dashboard.html"
    if not dry_run:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(html, encoding="utf-8")
    print(f"  [ok] dashboard → {dest.relative_to(WORK_LOG)}")

    # Also update claude-os/index.md to link to dashboard
    _update_claude_os_index(
        mcp_count=len(mcps),
        hook_count=sum(len(v) for v in hooks.values()),
        skill_count=len(skill_data),
        dry_run=dry_run,
    )


def _update_claude_os_index(mcp_count: int, hook_count: int, skill_count: int, dry_run: bool):
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    content = f"""---
title: Claude OS
tags: [claude-os, tools]
---

# Claude OS

Auto-generated snapshot of my Claude Code setup.

→ **[Open Dashboard](/static/dashboard.html)** — full split-pane view (MCPs, hooks, usage charts)

---

| Component | Count |
|-----------|-------|
| MCP Servers | {mcp_count} |
| Hook commands | {hook_count} |
| Skills | {skill_count} |

*Last snapshot: {now}*
"""
    dest = WL_CLAUDE_OS / "index.md"
    if not dry_run:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
    print(f"  [ok] claude-os index → {dest.relative_to(WORK_LOG)}")


# ── Home page update ───────────────────────────────────────────────────────────

def update_home(
    recent_entries: list[tuple[date, list[dict]]],
    dry_run: bool,
):
    """Regenerate content/index.md with latest data."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    # Recent entries block
    recent_lines = []
    for d, sessions in sorted(recent_entries, reverse=True)[:5]:
        topics = [s["topic"] for s in sessions if s["topic"]]
        topic_str = ", ".join(dict.fromkeys(topics)) if topics else "work session"
        daily_path = f"log/{d.year}/{d.month:02d}/{d.day:02d}"
        recent_lines.append(f"- [[{daily_path}|{d.strftime('%b %-d')}]] — {topic_str}")

    recent_block = "## Recent Activity\n\n"
    if recent_lines:
        recent_block += "\n".join(recent_lines)
    else:
        recent_block += "*No entries yet.*"

    content = f"""---
title: Work Log
tags: [home]
---

# {CONFIG["author"]["name"]}'s Work Log

> Daily work, AI learnings, and Claude OS dashboard.

---

{recent_block}

---

## Sections

| Section | Description |
|---------|-------------|
| [[log/index\\|Work Log]] | Daily & weekly work entries |
| [[learnings/index\\|Learnings]] | AI and tech learnings |
| [[org/index\\|Org Context]] | Team context and people |
| [[claude-os/index\\|Claude OS]] | My Claude setup snapshot |

---

*Last published: {now}*
"""

    dest = WL_CONTENT / "index.md"
    if not dry_run:
        dest.write_text(content, encoding="utf-8")
    print(f"  [ok] home page updated")


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Generate and publish Claude OS dashboard")
    parser.add_argument("--dry-run", action="store_true", help="Preview without writing files")
    parser.add_argument("--since", type=str, help="Only process sessions since YYYY-MM-DD")
    parser.add_argument("--no-claude-os", action="store_true", help="Skip Claude OS snapshot")
    args = parser.parse_args()

    since: date | None = None
    if args.since:
        try:
            since = date.fromisoformat(args.since)
        except ValueError:
            print(f"Invalid --since date: {args.since}")
            sys.exit(1)

    dry = args.dry_run
    if dry:
        print("[DRY RUN] No files will be written.\n")

    print("=== publish.py ===")
    print(f"Workspace: {WORKSPACE}")
    print(f"Work-log:  {WORK_LOG}")
    print(f"Since:     {since or 'all time'}")
    print()

    # 1. Sessions → log pages
    print("--- Sessions ---")
    sessions_by_date = load_sessions(since)
    total_sessions = sum(len(v) for v in sessions_by_date.values())
    print(f"  Found {len(sessions_by_date)} days, {total_sessions} session files")

    for d, sessions in sorted(sessions_by_date.items()):
        path = write_daily_log(d, sessions, dry)
        print(f"  [ok] {d.isoformat()} → {path.relative_to(WORK_LOG) if not dry else path}")

    # Weekly rollups
    weeks: dict[str, list[tuple[date, list[dict]]]] = defaultdict(list)
    for d, sessions in sessions_by_date.items():
        weeks[week_key(d)].append((d, sessions))

    for week, days in sorted(weeks.items()):
        path = write_weekly_rollup(week, days, dry)
        print(f"  [ok] {week} rollup → {path.relative_to(WORK_LOG) if not dry else path}")

    # 2. Sync content dirs
    print()
    print("--- Content sync ---")
    sync_content_dir(CONTENT_DIR / "learnings", WL_LEARNINGS, dry)
    sync_content_dir(CONTENT_DIR / "org-context", WL_ORG, dry)
    if (CONTENT_DIR / "people.md").exists():
        if not dry:
            shutil.copy2(CONTENT_DIR / "people.md", WL_ORG / "people.md")
        print(f"  [ok] people.md → org/")
    print("  [ok] content dirs synced")

    # 3. Claude OS dashboard
    if not args.no_claude_os:
        print()
        print("--- Claude OS Dashboard ---")
        generate_dashboard(sessions_by_date, dry)

    # 4. Home page
    print()
    print("--- Home page ---")
    recent = list(sessions_by_date.items())
    update_home(recent, dry)

    print()
    if dry:
        print("[DRY RUN complete] Run without --dry-run to write files.")
    else:
        print("Done. Next: cd ~/work-log && git add . && git commit -m 'publish: $(date +%F)' && git push")


if __name__ == "__main__":
    main()
