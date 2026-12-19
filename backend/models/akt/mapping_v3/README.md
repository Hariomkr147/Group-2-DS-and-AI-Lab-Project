# Wiring AKT to our NCERT project (step by step)

> **Note: how the app differs from this handover.** Below is Mrityunjay's v3 handover, kept as written.
> The app follows it with these changes:
>
> - **Database:** the app only reads `learning_graph` and `ncert_research`. `scripts/load_passage_skill_map.py --write`
>   stores the links in our own `concept_skill_map` table.
> - **Passages to concepts:** the loader rolls passage links up to learning-graph concepts. A concept is `exact` for a
>   skill if any of its passages maps to it exactly, otherwise `partial`.
> - **Filtering:** `load_map` in `app/services/akt.py` drops links a reviewer rejected, skills not marked
>   `eligible_for_exact` and skills that failed the reliability check.
> - **One skill per concept:** the app keeps one skill per concept: exact before partial, then the skill with more
>   ASSISTments data. Each answer gives AKT one event, not up to 3.
> - **File names:** the checkpoint is `../akt_best.pt` with `../model_info.json`.

Written for someone new to this project. Read the **Golden rules** first, then follow the steps in order.

---

## Golden rules

1. **The database is untouchable.** Do not change the schema. Do not add, update or delete anything (no `ALTER`, `CREATE`, `DROP`, `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`). Only read-only `SELECT` queries are allowed.
2. **Everything we add lives outside the database**: CSV files and application code only.
3. **AKT never understands topics.** It only sees a number (a *skill index*, 0 to 122). Our mapping file is the only thing that turns an NCERT item into that number.
4. **We keep all mappings.** Every mapped row (`exact` and `partial`) is used. Nothing is filtered out. `mapping_type` and `review_status` stay in the data so the app can show how strong each link is.

---

## What you have

| File | What it is |
|---|---|
| `passages.csv` | NCERT text, one row per passage. Key column: `passage_id`. |
| `passage_skill_map.csv` | Our suggested link from each `passage_id` to an AKT skill. |
| `skill_vocabulary.csv` | The 123 skills the checkpoint knows, with their index numbers. |
| `best_weights.pt`, `best_model_info.json` | The trained AKT checkpoint and its settings. |
| `skill_to_idx.json` | Maps original ASSISTments skill id to the model's skill index. |
| `question_to_idx.json` | Maps ASSISTments problem id to a model question index. |

### Columns in `passage_skill_map.csv`

| Column | Meaning |
|---|---|
| `passage_id` | **The join key** to `passages.csv`. |
| `release_id`, `subject`, `grade`, `book_code`, `chapter`, `heading` | Copied from `passages.csv` for readability. Do not join on these. |
| `original_assistments_skill_id` | The ASSISTments skill id. |
| `checkpoint_skill_index` | **The number AKT understands (0 to 122).** |
| `skill_name` | Human-readable skill name. |
| `mapping_type` | `exact`, `partial` or `unmapped`. |
| `evidence` | Why the match was suggested. |
| `review_status` | `suggested` now. Kept for tracking; it does not block use. |

A passage can have up to 3 rows (up to 3 candidate skills). Unmapped passages have empty skill columns.

---

## The big picture

```
learner answers NCERT question
        -> question knows its passage_id (or concept_id)
        -> passage_skill_map.csv gives checkpoint_skill_index
        -> event (skill_index, correct 0/1) goes to AKT
        -> AKT returns probability of answering the next item correctly
        -> app shows it as "estimated readiness" for that skill
```

If the item has no mapped skill, it skips AKT and gets a plain attempts/correct history instead.

---

## Step 0: Confirm three things before writing code

Ask the project owner or check the code. Do not guess these.

1. **Where are learner attempts stored, and what does each attempt reference?** You need each attempt to lead to a `passage_id` or a `concept_id`. If it only has a question text and no link, the mapping cannot be applied yet. Stop and report this.
2. **How does a concept lead to passages?** Our existing read-only query does it:
   `learning_graph.graph_nodes` has an `evidence` JSON list, and each item's `source_id` equals `ncert_research.passages.passage_id`.
3. **How did the training notebook encode inputs for AKT?** Open `kt-models-comparision.ipynb` and note (a) how multi-skill questions were turned into events, (b) what question index is used, (c) the maximum sequence length, (d) the exact forward-pass call. Your inference code must copy this exactly.

---

## Step 1: Load the mapping

```python
import pandas as pd

m = pd.read_csv("passage_skill_map.csv", dtype={"passage_id": str})
```

---

## Step 2: Use all mappings

We keep every mapped row. The only rows left out are `unmapped` ones, because they have no skill number to send.

```python
usable = m[m.mapping_type != "unmapped"].copy()

# passage_id -> list of (skill index, mapping_type)
passage_to_skills = {
    pid: list(zip(g.checkpoint_skill_index.astype(int), g.mapping_type))
    for pid, g in usable.groupby("passage_id")
}
```

Keep `mapping_type` next to each skill. When you show a result, `exact` links can be shown normally and `partial` links should carry a small "approximate match" label.

---

## Step 3: Get concept -> passage links (read-only SQL)

Use the same query pattern the project already uses. Only `SELECT`:

```sql
WITH run AS ( ... GRAPH_RUN ... )
SELECT DISTINCT n.concept_id, c.passage_id
FROM run
JOIN learning_graph.graph_nodes n ON n.run_id = run.run_id
CROSS JOIN LATERAL jsonb_array_elements(n.evidence) ev
JOIN ncert_research.passages c
  ON c.release_id = :release AND c.passage_id = ev->>'source_id';
```

Load the result into a Python dict `concept_to_passages` in memory. Never write results back.

---

## Step 4: Turn an attempt into model events

For each attempt, find its `passage_id`, look up the skills, and create one event per skill:

```python
def attempt_to_events(passage_id, correct):
    skills = passage_to_skills.get(passage_id)
    if not skills:
        return None          # unmapped: do NOT send to AKT
    return [(skill_idx, int(correct), mtype) for skill_idx, mtype in skills]
```

Rules:
- Keep each learner's events **in time order**.
- A passage can have up to 3 skills, so one attempt can create up to 3 events. If one question maps to several skills, follow the notebook's multi-skill rule from Step 0. Do not invent your own.
- Return `None` for unmapped items and handle them in Step 7.

---

## Step 5: Load the checkpoint (inference only, no training)

Read `best_model_info.json` for the model settings, rebuild the model class exactly as in the notebook, then:

```python
import torch
model = ...  # build AKT with the settings from best_model_info.json
model.load_state_dict(torch.load("best_weights.pt", map_location="cpu"))
model.eval()
```

Check that the number of skills the model expects is **123**. If it is not, you have the wrong checkpoint or vocabulary file.

---

## Step 6: Predict

Build the input tensors from the learner's event sequence exactly as the notebook did, then call the model under `torch.no_grad()`.

The output is the **predicted probability that the learner answers the next item on a skill correctly**.

Question index: AKT-style models usually take a question id as well as a skill id. NCERT questions are not in `question_to_idx.json`. Use whatever fallback the notebook used for unseen questions (for example an "unknown" index). Confirm this in Step 0 before you rely on predictions.

Sanity test before connecting to the app: feed a fake learner who answers every question on one skill correctly. The probability for that skill should rise. If it falls or stays flat, the encoding is wrong.

---

## Step 7: Handle unmapped items

For science passages, quarantined passages, and anything without a mapped skill:
- Do **not** call AKT.
- Show a plain, clearly labelled history per concept: attempts, correct, recent trend.
- Never show a made-up DKT score.

---

## Step 8: Show it in the app with honest wording

The prediction is evidence about the learner's state on that **skill**. It is **not** a direct measure of mastery of the whole NCERT concept. Use wording like "estimated readiness", not "mastered".

---

## Improving mappings later (optional)

Mappings are used as they are. To improve them, edit `passage_skill_map.csv` (fix a skill, change `mapping_type`, or update `review_status`) and reload it in Step 1. No code changes are needed.

---

## Common problems

| Symptom | Likely cause |
|---|---|
| `usable` is empty | The wrong file was loaded, or the filter in Step 2 was changed. |
| Many attempts return `None` | Passage is unmapped, or attempt has no `passage_id`. |
| Join gives more rows than expected | A passage has up to 3 skill rows. That is normal. |
| Join on `heading` gives wrong results | Headings repeat ("Ans.", "Page 23"). Join on `passage_id` only. |
| Predictions look random | Encoding does not match the notebook (Step 0, item 3). |
| Skill index out of range | Index must be 0 to 122. Check you used `checkpoint_skill_index`, not the original skill id. |

---

## Known limits

- The mapping was made by keyword matching, so some links will be approximate; that is why `partial` links are labelled. About 29% of maths passages got a suggestion. Science has none.
- 21 of the 123 skills have no name in the dataset and were not suggested.
- Skill `163` duplicates skill `85` ("Absolute Value"), so only `85` is suggested.
- Questions are not tagged with skills yet. Mapping is at passage level. Question-level tagging would be more precise and needs the NCERT questions file.

## Checklist

- [ ] Step 0 answers confirmed in writing
- [ ] Mapping loaded (all non-`unmapped` rows kept)
- [ ] Concept to passage query works (read-only)
- [ ] Checkpoint loads with 123 skills
- [ ] Fake-learner sanity test passes
- [ ] Unmapped path shows labelled history, not a score
- [ ] No schema change or data write anywhere in the code
