# Socratic AI Tutor

A tutor for NCERT Maths and Science, Classes 6 to 10, that **guides a learner to the answer through questions** instead of giving it away. Every reply cites the textbook page it draws on, and when a learner is stuck on something basic, the tutor steps back to the missing earlier idea.

Group 2 project for the **Data Science and AI Lab**, IIT Madras BS.

**[Live app](https://socratic-ai-tutor-z2s0.onrender.com/)** (sign-in details from the team) · **[Models on Hugging Face](https://huggingface.co/IITM-2026T3-DSAI-GROUP2)** · **[Final reports](docs/milestone-6/)**

![The tutor workspace: class, subject and chapter at the top; chapter topics on the left; a tutor reply with an NCERT page citation and a check question in the centre; mastery and study suggestions on the right.](docs/milestone-6/app_screenshot.jpg)

## What it does

A learner picks a class, subject and chapter, then types a question, an answer or their working. The tutor:

1. Asks one guiding question at a time and keeps the final answer back, even when asked twice.
2. Checks the learner's answer (numeric answers are judged in code), names the likely mistake and links the NCERT page that explains it.
3. Steps back to a weaker prerequisite after two help requests or two wrong answers in a row, then returns to the original question.
4. Tracks readiness per concept with a knowledge-tracing model and suggests what to study next.
5. Shows "How this reply was made" under every reply: the steps the pipeline took for that turn.

The interface also has hints, textbook search, maths tools, previous chats, a dark theme and a phone layout.

## How it works

```mermaid
flowchart LR
  L["Learner message"] --> C["1. Classify<br/>Gemini Decision 2<br/>intent, move & exercise flags"]
  C --> P["2. Check<br/>exact keys, 5-step hint ladder,<br/>step-backs & critic grading"]
  P --> R["3. Respond<br/>final-socratic-llm (up to 3 drafts)<br/>+ Gemini Flash-Lite recovery"]
  R --> G["4. Guard<br/>local checks + Gemini Decision 2 critic<br/>(escalates low confidence to Flash-Lite)"]
  G --> S["5. Save<br/>turns, state, AKT predictions"]
  K["kt-model-m5 (AKT)<br/>readiness per skill"] --> P
  GR["Prerequisite graph<br/>840 concepts, 741 links"] --> P
  N["NCERT retrieval<br/>7,221 page-cited passages"] --> R
```

| Component | What it is | Result |
|---|---|---|
| Reply model | [`final-socratic-llm`](https://huggingface.co/IITM-2026T3-DSAI-GROUP2/final-socratic-llm): Qwen3.5-4B + LoRA (rank 32), trained on 30,245 tutoring dialogues with loss only on tutor turns that do not reveal the answer | Answer leaks under repeated pressure 26.7% → 3.3% (8 → 1 of 30); 180 behaviour probes 79% → 94%; replies 27.5 → 15.8 words (real tutors 17.3); ROUGE-L +7.15 on 460 test dialogues |
| Learner model | [`kt-model-m5`](https://huggingface.co/IITM-2026T3-DSAI-GROUP2/kt-model-m5): AKT with Rasch difficulty, trained on ASSISTments 2009–2010 | Test AUC 0.779, best of ten architectures and above six baselines; calibration error 1% after isotonic scaling |
| Retrieval | 130 NCERT PDFs → 7,221 passages, Qwen3-Embedding-0.6B in PostgreSQL pgvector | Right chapter in the top five for 20 of 20 test questions; 10 of 10 off-topic questions turned away |
| Prerequisite graph | LLM-proposed, LLM-audited "learn this first" links, each quoting a textbook passage for both concepts | 840 concepts, 741 links, no cycles |
| Message classifier & critic | Gemini Decision 2 (`gemini-decision-2` via Decisions API, zero output tokens) with `gemini-3.5-flash-lite` fallback for low-confidence grading (`< 0.65`) and reply recovery | Replaces JSON-text classification with calibrated probabilities; falls back to rules if invalid |

All tutor results are for the deployed `final-socratic-llm` (16-bit, one epoch of 1,891 steps, validation loss 1.105). Replies on the deployed app take a median 16.3 s (10 timed replies, 21 December 2026), of which the Gemini Decision 2 planner takes about 0.4 s; the model alone needs 1.7 s on a T4. Known gaps: the tutor gives the final answer on 19 of 30 plain problems when no one asks for it, declines only 25 of 30 off-topic requests, and loses about 20 points under role-play framing or prompt injection. Details are in the [technical report](docs/milestone-6/Socratic_AI_Tutor_Technical_Report.pdf).

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | React 18, Vite 6, KaTeX; self-hosted Bricolage Grotesque and Figtree fonts ([`frontend/DESIGN.md`](frontend/DESIGN.md)) |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2, uv |
| Database | PostgreSQL 16 with pgvector (Docker locally, Supabase in production) |
| Models | `final-socratic-llm` and Qwen3-Embedding-0.6B on Hugging Face ZeroGPU Spaces; AKT on CPU in the backend; Gemini Decision 2 for routing & output screening (with Gemini 3.5 Flash-Lite fallback) |
| Hosting | Render ([`render.yaml`](render.yaml)) |

## Run it locally

You need Python 3.12 with [uv](https://docs.astral.sh/uv/), Node.js 22 and Docker.

```bash
# Backend: http://127.0.0.1:8000 (API docs at /docs)
cd backend
cp .env.example .env              # set ADMIN_PASSWORD and SECRET_KEY
docker compose up -d              # PostgreSQL + pgvector
docker exec -it backend-db-1 psql -U tutor -d tutor -c "CREATE EXTENSION IF NOT EXISTS vector;"
uv sync --extra rag
uv run --extra rag --env-file .env uvicorn app.main:app --reload

# Frontend: http://localhost:5173 (proxies /api to the backend)
cd frontend
npm install
npm run dev
```

Sign in with `ADMIN_USERNAME` and `ADMIN_PASSWORD` from `backend/.env`. Set `TUTOR_VERSION=v2`, `NCERT_ENABLED=1` and the model and Gemini settings to use the full NCERT pipeline. The [developer guide](docs/milestone-6/Developer_Guide.md) lists every setting, the API, and how to reproduce the data and models.

```bash
cd backend && uv run pytest -q    # 515 tests; 66 v2 tests still need their stubs updated for the decision model
```

## Repository layout

| Path | Contents |
|---|---|
| `backend/` | FastAPI app; the final turn pipeline is in `app/services/v2/`, prompts in `app/prompts.toml`, the AKT checkpoint in `models/akt/` |
| `backend/model_hosting/` | Hugging Face Spaces for the tutor model and the query encoder |
| `frontend/` | React app, browser tests and the design system |
| `Ncert Extraction Notebook/` | Six notebooks that turn the NCERT PDFs into the pgvector corpus |
| `Pilot M3/` | Earlier NCERT pilot pipeline, retrieval evaluation and prerequisite-graph pilot |
| [`docs/`](docs/) | Reports, presentations and work logs for each stage, with an [index](docs/README.md) |
| [`notes/`](notes/) | Each member's working notebooks (fine-tuning, knowledge tracing, prerequisite graph), with an [index](notes/README.md) |
| [`ai-log/`](ai-log/) | AI usage logs, kept under the rules in [`AGENTS.md`](AGENTS.md) |
| `Bonus Assignment/` | Study Desk, a separate Universal AI Tutor prototype ([README](Bonus%20Assignment/README.md)) |

## Final deliverables

| Document | File |
|---|---|
| Presentation | [`Socratic_AI_Tutor_Final_Presentation.pptx`](docs/milestone-6/Socratic_AI_Tutor_Final_Presentation.pptx), [`.pdf`](docs/milestone-6/Socratic_AI_Tutor_Final_Presentation.pdf) |
| Technical report | [`Socratic_AI_Tutor_Technical_Report.pdf`](docs/milestone-6/Socratic_AI_Tutor_Technical_Report.pdf) |
| Non-technical report | [`Non_Technical_Report.md`](docs/milestone-6/Non_Technical_Report.md) |
| User guide | [`Socratic AI Tutor User Guide.pdf`](docs/milestone-6/Socratic%20AI%20Tutor%20User%20Guide.pdf) |
| Developer guide | [`Developer_Guide.md`](docs/milestone-6/Developer_Guide.md) |
| Source code | [`Socratic_AI_Tutor_Source_Code.zip`](docs/milestone-6/Socratic_AI_Tutor_Source_Code.zip) |
| Contribution and AI usage | [`Final_Contribution_and_AI_Usage_Report.md`](docs/milestone-6/Final_Contribution_and_AI_Usage_Report.md) |

## Team

| Name | Roll number | Main areas |
|---|---|---|
| Sandeep Nalla | 21f1006125 | Backend, turn pipeline and system integration |
| Hariom Kumar | 23f2004225 | NCERT retrieval, data, model hosting, prerequisite graph and interface design |
| Hariom Pandey | 21f3002112 | Training data and the Socratic language model |
| Mrityunjay Chakraborty | 21f3001385 | Knowledge tracing and its evaluation |

## License

Code: [Apache License 2.0](LICENSE). Some training dialogues come from SocraTeach, which is licensed CC BY-NC, so the trained tutor model is for non-commercial use.
