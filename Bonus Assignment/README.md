# Study Desk

**DSAI Lab Project · Group 2 · Bonus Assignment**

Study Desk is a separate Universal AI Tutor prototype for onboarding a syllabus and tutoring from its own readings. Learners choose a published edition, explore its topics, ask for a Socratic hint, open a citation at its original location, and practise when reviewed questions are available. The prototype automates extraction, indexing and outline proposals. It uses reviewed prerequisite links and practice items for adaptive study.

**[Open Study Desk on Hugging Face](https://21f1006125-universal-study-desk.hf.space/)**

- [Final technical report](Report.md) · [Print-ready PDF](Report.pdf)
- [Benchmark results and evidence](benchmark/RESULTS.md)
- [Operations and deployment](docs/OPERATIONS.md)

## Run locally

Use Python 3.13, Node.js 24, npm, and PostgreSQL 18 with pgvector. The commands below use PowerShell, uv, and Docker Compose. Run them from this folder.

```powershell
uv venv --python 3.13
uv pip install --python .venv/Scripts/python.exe -r requirements.txt
npm ci
Copy-Item .env.example .env
docker compose up -d db
docker compose exec db pg_isready -U tutor -d tutor
```

Wait for PostgreSQL to accept connections. In `.env`, set `HF_TOKEN` for hosted embeddings and `HF_TUTOR_SPACE_URL` for a reachable Socratic writer endpoint. Set `HF_TUTOR_SPACE_TOKEN` if the writer is private. Set `GEMINI_API_KEY` for checked tutor replies and configure `GEMINI_REQUESTS_PER_MINUTE` to match the project budget. The sample database URL points to loopback port 55441. For an existing local PostgreSQL installation with pgvector, use a dedicated database and update `DATABASE_URL`. The underlying learner app can return reading links during a model outage.

```powershell
.venv/Scripts/python.exe -m tutor.seed
npm run build
.venv/Scripts/python.exe -m uvicorn tutor.api:app --host 127.0.0.1 --port 8041
```

Open [Study Desk](http://127.0.0.1:8041/) or [the API explorer](http://127.0.0.1:8041/docs). Select **IITM BS · Statistics**, open **Conditional probability**, and ask, “Among 30 flagged parts, 12 are defective. What is the probability a part is defective given it was flagged?” Open the cited reading and try an item under **Practice**. The seeded library also includes **UPSC · Indian Polity**.

For frontend development, keep the API running and start `npm run dev` in a second terminal. Open [the Vite development server](http://127.0.0.1:5173/).

## Demonstrate onboarding

The included mini-pack contains an original outline and two readings, including a two-page searchable PDF. With the same database and embedding settings, run this in a second terminal.

```powershell
.venv/Scripts/python.exe -m tutor.preload --title "Astronomy Demo" --edition "demo-v1" benchmark/demo/astronomy-outline.md benchmark/demo/moon-phases.md benchmark/demo/eclipse-geometry.pdf
```

1. Reload the library, choose **Astronomy Demo**, and open **Eclipse alignment**. Confirm that **Orbital tilt** and **Solar and lunar shadows** appear beneath it.
2. Ask “What Moon phase makes a lunar eclipse possible, and which body is in the middle?” A checked reply should guide the learner using **eclipse-geometry · Page 2**. Open the citation and the original PDF.
3. Ask “At what time will the next eclipse be visible from my city?” The supplied readings contain no local schedule. The tutor should seek clarification or report missing evidence. Try an unrelated prompt as a separate scope check.
4. Rerun the preload command with the same inputs. It should reuse the published edition. Open the seeded Statistics or Polity pack to demonstrate reviewed practice and progress. The Astronomy Demo contains readings and topics only.

The input limit is one outline and up to nine readings, each up to 12 MiB. Use a fresh edition name for changed files. For private review, passage corrections, prerequisite links and practice authoring, see the [operator workflow](docs/OPERATIONS.md#preload-a-syllabus). The demo readings were prepared for this prototype using [NASA Moon Phases](https://science.nasa.gov/moon/moon-phases/) and [NASA eclipse geometry](https://science.nasa.gov/eclipses/geometry/).

## Code and verification

| Path | Contents |
| --- | --- |
| `tutor/` | FastAPI, ingestion, retrieval, answer checks, practice and PostgreSQL schema |
| `web/` | React learner interface and source reader |
| `curriculum/` | Original study notes and reviewed practice data |
| `benchmark/` | Demo inputs, evaluation scripts, fixtures and selected historical evidence |
| `tests/` | Automated unit and PostgreSQL integration tests |
| `cloud/` | Supporting hosted deployment, practice seeding and PDF parsing tools |

Use a disposable PostgreSQL database with pgvector for the Python test suite. The provider-dependent test paths use test doubles. If the Windows host blocks the bundled psycopg DLL, the PostgreSQL client can provide libpq. Add its `bin` directory to `PATH` and set `PSYCOPG_IMPL=python` for that terminal.

```powershell
.venv/Scripts/python.exe -m unittest discover -s tests -v
npm run build
```

The packaged browser check requires Chromium and a running app with the seeded Statistics edition.

```powershell
npm exec -- playwright install chromium
node benchmark/browser_walkthrough.mjs http://127.0.0.1:8041
```
