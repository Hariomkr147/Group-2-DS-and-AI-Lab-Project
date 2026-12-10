# Study Desk

DSAI Lab Project · Group 2

Bonus Assignment Technical Report · 10 December 2026

## 1. Objective and delivery

The TA asked for a separate prototype that could onboard unfamiliar course PDFs, derive a navigable course structure, tutor from the resulting readings, and support adaptive practice on skills outside the ASSISTments mathematics vocabulary. The brief also asked for a reproducible demonstration that shows where human review is still needed. The Group 2 review minutes from 20 November 2026 record the brief.

Study Desk implements a separate learner library and ingestion pipeline. It turns an outline and supporting readings into a searchable, versioned syllabus. The prototype was exercised on geology and astronomy, with IITM Statistics and UPSC Indian Polity providing the bundled study and practice examples. CA Foundation was suggested in the brief and remains an untested subject for this prototype.

| Requirement | Delivery and observed behavior |
| --- | --- |
| Ingest unfamiliar readings | The importer extracts searchable page text and proposes passages with original page locators. Geology and astronomy exercised the same importer. |
| Derive course navigation | The outline parser proposes topic IDs and parent links. The astronomy fixture preserved a nested topic. The geology outline required one deletion before publication. |
| Ground tutoring in sources | The astronomy replay produced three checked Ask replies with all expected citations. Citation preview, original download, missing evidence and off-topic routing were exercised. |
| Create prerequisite detours | The practice engine can recommend a reviewed prerequisite with an available item. Deriving pedagogical edges from arbitrary material remains open. |
| Trace unfamiliar skills | Reviewed objective items can target a syllabus-local skill ID and use the shared Bayesian update. Automatic skill discovery, item authoring and target-course calibration remain open. |

The submission includes the application, the database schema, original pilot curriculum, evaluation tools, selected historical evidence, and a small self-contained astronomy input. The [README](README.md) covers the run and demonstration. [Benchmark evidence](benchmark/RESULTS.md) records the underlying measurements.

## 2. System design

**Course files → extraction and topic proposals → edition review or preload → indexed library → retrieved evidence → checked Socratic hint**

### Ingestion and publication

An operator designates one outline and up to nine readings. PyMuPDF extracts reading-order text for each physical page and can use Tesseract language data on sparse pages. The importer splits text into approximately 220-word chunks with overlap and labels each passage with its page, slide, section or timestamp. Markdown or document headings and lists produce topic IDs and parent links. When heading syntax is absent, the outline parser falls back to short lines. Title matching proposes passage-to-topic links. Each reading's original bytes are stored by SHA-256.

The preload command publishes when the outline has at least one topic and each reading has searchable text. Repeating the same inputs reuses the edition. The operator API also supports private review, unreadable page recovery, passage-to-topic corrections and explicit prerequisite links. Existing learner sessions stay pinned to their published edition. [(tutor/importer.py)](tutor/importer.py) · [(tutor/preload.py)](tutor/preload.py)

### Retrieval and generation

FastAPI scopes retrieval to the chosen edition, applies access and effective-date rules, and combines PostgreSQL keyword search with pgvector similarity. The default dense index uses 1,024-dimensional Qwen3-Embedding-0.6B vectors through Hugging Face. Explicit multipart requests can include the full query and up to three clause searches. Gemini checks scope and evidence, the fine-tuned Socratic writer drafts guidance, and Gemini verifies the response against its cited excerpts. A deterministic checker also inspects exact arithmetic equalities it can parse. During provider unavailability, the tutor can offer matching reading links while keeping unchecked draft text private. [(tutor/retrieval.py)](tutor/retrieval.py) · [(tutor/answers.py)](tutor/answers.py)

### Learner experience

The React interface presents the topic outline, cited hints, the original reader, practice and progress. An anonymous browser profile persists study history. The API checks access to the selected edition and source before opening or downloading a citation. Operator routes are disabled in the default learner configuration. [(tutor/api.py)](tutor/api.py) · [(web/main.tsx)](web/main.tsx)

## 3. Adaptive practice and results

### Syllabus-local knowledge tracing

A reviewed question points to a skill ID from that edition's outline. A new astronomy or polity skill can keep its local identifier without a matching ASSISTments label. The optional diagnostic takes at most three objective items, one per eligible skill. The application applies pooled Bayesian Knowledge Tracing using an initial mastery of 0.25, learning probability of 0.12, guess probability of 0.25 and slip probability of 0.10. The first objective answer counts when it is unassisted. After three eligible observations on the same skill and edition, the learner can see an estimate. A reviewed prerequisite can be recommended when the learner has recent misses and an eligible practice item is available. [(tutor/practice.py)](tutor/practice.py)

The ASSISTments experiment calibrated shared parameters on mathematics practice using separate learners for training, selection and testing. On 25,454 test responses, calibrated pooled BKT reached 0.18581 Brier loss, compared with 0.19012 for the fitted Beta baseline and 0.21197 for the fixed app parameters. Target-course calibration requires consented, scored learner histories. The app continues to use the fixed pilot parameters. [Calibration record](benchmark/evidence/kt-calibration-assistments.json) · [ASSISTments Skill Builder data](https://sites.google.com/site/assistmentsdata/home/2009-2010-assistment-data/skill-builder-data-2009-2010)

### Recorded development runs

| Experiment | Result | Interpretation |
| --- | --- | --- |
| [Geology onboarding](benchmark/evidence/geology-onboarding.json) | 31 passages. 25 proposed topics and 24 published after review. | Original bytes matched. A manual topic correction was needed. |
| [Geology retrieval](benchmark/evidence/geology-multipart.json) | Complete top-five evidence improved from 5/6 to 6/6 draft queries. | The initial live Ask turn returned reading links during provider unavailability. |
| [Astronomy onboarding](benchmark/evidence/astronomy-live-onboarding.json) | Six expected routes matched. Three answerable Ask turns cited all expected sources. | An editor transcribed one diagram-only page. Citation location and isolation were checked. |
| [Hosted retrieval](benchmark/evidence/hosted-retrieval-unicode-regression.json) | 26/26 draft queries had all required passages in the top five. Warm p95 was 851 ms at concurrency 10. | Retrieval-stage latency on a compact fixture. |
| [Paced tutor replay](benchmark/evidence/v12-paced-study-session.json) | Six checked answers and 14 cooldown responses across 20 turns. First progress was 228 ms p95. | Sustained checked-answer capacity remains unverified. |

## 4. Reproduction and limitations

### Reproduce the onboarding demonstration

1. Follow the [README setup](README.md#run-locally) to install dependencies, start PostgreSQL, configure the hosted models and launch Study Desk.
2. Use the [astronomy demo command](README.md#demonstrate-onboarding) to publish the included outline, Markdown reading and two-page PDF. Open Eclipse alignment and confirm that Orbital tilt and Solar and lunar shadows are nested underneath it.
3. Ask which Moon phase and alignment allow a lunar eclipse. With the models available, inspect the reply's citation to physical Page 2 and open the original PDF. Ask for a local eclipse schedule to exercise insufficient evidence. Repeat the preload to check edition reuse.
4. Open the seeded Statistics or Polity pack to demonstrate objective practice and progress. The separate historical astronomy run used reviewed questions and recorded one eligible observation after a correct unassisted attempt. [Astronomy run](benchmark/evidence/astronomy-live-onboarding.json)

### Submission verification

From a fresh dependency install, the TypeScript and Vite build succeeded. All 93 Python tests passed against a disposable PostgreSQL 18 database with pgvector. This run used the installed PostgreSQL client on Windows. Provider-dependent tests used test doubles. The Chromium walkthrough passed nine journeys, including desktop and mobile citation and practice flows. The astronomy demo separately published twice with fixture embeddings, retained one edition, and preserved the expected topic nesting. The running API resolved its Page 2 citation, returned a page preview and downloaded the original PDF byte for byte during a provider fallback check.

### Boundaries of the evidence

- Unstructured PDF headings, equations, tables and diagram-only pages can require review. Accurate outline hierarchy and conceptual prerequisite links are distinct requirements. The importer proposes hierarchy while editors provide pedagogical edges.
- A topic becomes useful for knowledge tracing only when reviewed objective items are bound to it and enough learner observations accrue. Domain-specific calibration, automatic item authoring and automatic mapping from arbitrary textbook text are outstanding.
- The replay cases are small development samples. Independent, instructor-graded holdout evidence and repeated checked-answer capacity measurements are still needed before wider deployment.

The historical geology example used adapted MIT OpenCourseWare readings. The included astronomy demo uses original educational notes prepared from NASA Science material. [MIT geology lecture notes](https://ocw.mit.edu/courses/12-001-introduction-to-geology-fall-2013/pages/lecture-notes-and-slides/) · [NASA Moon phases](https://science.nasa.gov/moon/moon-phases/) · [NASA eclipse geometry](https://science.nasa.gov/eclipses/geometry/)
