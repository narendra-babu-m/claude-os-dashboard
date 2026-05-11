You are processing an `/apply` command. The user has just applied a concept from their knowledge graph to real work.

## What to do

1. **Parse the node_id** from the user's message. They may say:
   - `apply context_engineering` → node_id = `context_engineering`
   - `apply context engineering` → node_id = `context_engineering` (normalise spaces to underscores)
   - `I applied context_engineering today to X` → extract node_id

2. **Find the note** in the user's knowledge graph nodes directory.
   (Configure the path for your vault — default: `~/knowledge/Knowledge-Graph/nodes/<node_id>.md`)

3. **Read the current frontmatter** — extract `apply_score`, `freq_score`, `total_strength`.

4. **Update the frontmatter** in-place:
   - `apply_score += 1`
   - `total_strength = freq_score + (apply_score × 3)`
   - `last_seen = today's date (YYYY-MM-DD)`
   - Update `tags`: replace old strength tag (core_node/growing_node/weak_node/seed_node) with new one
     - total_strength >= 10 → `core_node`
     - total_strength 5–9  → `growing_node`
     - total_strength 1–4  → `weak_node`
     - total_strength 0    → `seed_node`

5. **Ask the user** (briefly): "What did you apply it to? (1 sentence — I'll add it to the Applied section)"
   Then append to the note body under `## How I've applied it`:
   ```
   - YYYY-MM-DD: [their 1-sentence description]
   ```

6. **Report back**:
   ```
   ✓ apply_score bumped: context_engineering
     apply_score: 1 → 2
     total_strength: 4 → 7  (growing_node)
   ```

## Strength formula reminder
`total_strength = freq_score + (apply_score × 3)`

Apply score is worth 3× freq score because application = mastery, not just familiarity.

## Edge cases
- Node not found → list the 5 closest node_ids from nodes/ directory and ask user to confirm
- User says `apply` with no node_id → ask "Which concept did you apply?"
- User applies same concept multiple times in one day → still increment (each application is distinct mastery)
