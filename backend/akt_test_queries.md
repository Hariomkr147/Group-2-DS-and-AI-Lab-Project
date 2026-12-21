# AKT test queries

SQL for testing AKT on NCERT answers by hand. Run it in the Supabase SQL editor.

## Why an answer gets no AKT skill

`answer_predictions.akt_skill` is filled only when all three hold:

1. AKT is loaded (`KT_MODEL=akt` and torch present). `model` is NULL on rows written without it.
2. The topic links to learning-graph concepts (`ncert.topic_concepts`). Many topics have none.
3. One of those concepts has a usable skill in `concept_skill_map` (`akt.load_map`).

## Topics whose concepts have an AKT skill

Same filter as `akt.load_map`. Add `AND u.mapping_type = 'exact'` to the final query for strong links only.
The release and course key match `RELEASE` and `GRAPH_COURSE_KEY` in `app/services/ncert.py`; update them if those change.

```sql
WITH run AS (
    SELECT g.run_id FROM learning_graph.graph_runs g
    WHERE g.course_key = 'ncert-class-6-10-maths-science'
      AND g.metadata->'source_scope'->>'release' = '3371af5f8052352316dad173'
      AND EXISTS (SELECT 1 FROM learning_graph.prerequisite_edges e
                  WHERE e.run_id = g.run_id AND e.review_status = 'approved')
    ORDER BY g.created_at DESC LIMIT 1
), topic_concept AS (
    SELECT DISTINCT p.grade, p.subject, p.book_code, p.chapter, p.heading, n.concept_id, n.name AS concept
    FROM run
    JOIN learning_graph.graph_nodes n ON n.run_id = run.run_id
    CROSS JOIN LATERAL jsonb_array_elements(n.evidence) ev
    JOIN ncert_research.passages p ON p.release_id = '3371af5f8052352316dad173' AND p.passage_id = ev->>'source_id'
), usable AS (
    SELECT DISTINCT ON (m.concept_id) m.concept_id, m.skill_index, m.mapping_type, k.name AS skill
    FROM public.concept_skill_map m
    JOIN public.kt_skills k ON k.checkpoint_index = m.skill_index
    WHERE m.mapping_type IN ('exact', 'partial') AND m.review_status <> 'rejected'
      AND k.eligible_for_exact AND (k.reliability_ok IS NULL OR k.reliability_ok)
    ORDER BY m.concept_id, (m.mapping_type <> 'exact'), k.n_rows DESC, m.skill_index
)
SELECT t.grade AS class, t.subject, t.book_code, t.chapter, t.heading,
       string_agg(DISTINCT t.concept || ' -> ' || u.skill || ' (' || u.skill_index || ', ' || u.mapping_type || ')', '; ') AS concept_skills
FROM topic_concept t JOIN usable u ON u.concept_id = t.concept_id
GROUP BY 1, 2, 3, 4, 5
ORDER BY 1, 2, 3, 4, 5;
```

Good topics to test with (exact links, one skill each; checked 19 Dec 2026):

| Class | Chapter | Topic | AKT skill |
|---|---|---|---|
| 10 | jemh1-13 | 13.2 Mean of Grouped Data | Mean (8) |
| 10 | jemh1-13 | 13.4 Median of Grouped Data | Median (9) |
| 9 | iemh1-7 | 7.2 Measuring Probability Objectively | Probability of a Single Event (14) |
| 8 | hegp2-8 | Expressing Fractions as Percentages | Finding Percents (48) |
| 8 | hegp1-5 | A Shortcut for Divisibility by 3 | Divisibility Rules (53) |
| 8 | hegp1-1 | Square Roots | Square Root (46) |
| 7 | gegp2-11 | Prime Factorisation | Prime Number (54) |
| 6 | fegp1-6 | Perimeter of a triangle | Perimeter of a Polygon (27) |

Avoid Pattern Finding (58): it is a catch-all that even some science topics land on.

## Check what was logged

```sql
SELECT p.answer_id, split_part(p.chapter_id, '-', 1)::int AS class, p.chapter_id, p.akt_concept, p.akt_skill, p.p_akt, p.p_accuracy, p.p_chapter,
       p.chapter_source, p.correct, p.model, string_agg(ac.concept_id, ', ') AS linked_concepts
FROM public.answer_predictions p
LEFT JOIN public.answer_concepts ac ON ac.answer_id = p.answer_id
GROUP BY p.answer_id ORDER BY p.answer_id DESC;
```

## Clear test answers

`answer_concepts`, `answer_turns` and `answer_predictions` cascade from `answers`. The database is shared, so
prefer clearing one learner:

```sql
DELETE FROM public.answers WHERE learner_id = 'admin';
```

Everything, for all learners, ids restarting at 1:

```sql
TRUNCATE public.answers RESTART IDENTITY CASCADE;
```
