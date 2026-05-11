# /publish skill

Publish Claude OS dashboard and work log to your static site.

## What this does

1. Runs `python3 scripts/publish.py` from your workspace:
   - Reads `memory/sessions/` — extracts `## Public Summary` from each session
   - Generates log pages in `~/work-log/content/log/`
   - Syncs `content/sprints/`, `content/learnings/`, `content/org-context/`
   - Captures Claude OS snapshot (MCPs, hooks, usage stats)
   - Updates home page with latest sprint progress and recent entries
2. Show a summary of what was generated
3. Stage, commit, and push `~/work-log` → GitHub Actions auto-deploys

## Steps to execute

```bash
# Step 1: Build content
python3 scripts/publish.py

# Step 2: Review generated content
ls ~/work-log/content/log/ 2>/dev/null

# Step 3: Commit and push work-log
cd ~/work-log && git add . && git commit -m "publish: $(date +%F)" && git push

# Step 4: Confirm
echo "Check your GitHub Pages URL for the live site"
```

## Options

- `--dry-run` — preview without writing files: `python3 scripts/publish.py --dry-run`
- `--since YYYY-MM-DD` — only process sessions after a date
- `--no-claude-os` — skip usage snapshot (faster)

## Workflow

After `/publish`, GitHub Actions workflow `deploy.yml` automatically:
1. Runs `npm ci` + `npx quartz build`
2. Deploys built site to `gh-pages` branch via GitHub Pages

## Notes

- Session files in `memory/sessions/` are PRIVATE — never committed to work-log
- Only `## Public Summary` sections are published
- If no `## Public Summary` → entry shows as "Work session — details private."
- Add sprint in `content/sprints/sprint-YYYY-WW.md` with `status: active`
