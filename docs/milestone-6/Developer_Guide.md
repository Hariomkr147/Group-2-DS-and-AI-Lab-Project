# Socratic AI Tutor: Developer guide

Group 2, Data Science and AI Lab, IIT Madras BS: Sandeep Nalla, Hariom Kumar, Hariom Pandey, Mrityunjay Chakraborty

This guide lets another developer run the tutor locally, reproduce the models and data pipeline, and deploy it. Everything refers to the repository [Hariomkr147/Group-2-DS-and-AI-Lab-Project](https://github.com/Hariomkr147/Group-2-DS-and-AI-Lab-Project) at commit `63238b80`. Trained models and datasets are on Hugging Face under [IITM-2026T3-DSAI-GROUP2](https://huggingface.co/IITM-2026T3-DSAI-GROUP2).

## 1. System at a glance

```mermaid
flowchart LR
  FE["frontend/<br/>React 18 + Vite 6"] -- "/api (bearer token)" --> BE["backend/<br/>FastAPI"]
  BE --> DB[("PostgreSQL 16 + pgvector<br/>sessions, turns, answers,<br/>ncert_research, learning_graph")]
  BE -- "NCERT_EMBEDDING_URL" --> EMB["HF Space<br/>Qwen3-Embedding-0.6B"]
  BE -- "NCERT_MODEL_URL / QWEN_URL" --> LLM["HF Space<br/>fine-tuned Qwen3.5-4B"]
  BE -- "GEMINI_API_KEY" --> GEM["Gemini API<br/>classifier, misconceptions"]
  BE --> AKT["AKT on CPU<br/>backend/models/akt"]
```

| Layer | Technology | Where |
| --- | --- | --- |
| Frontend | React 18.3, Vite 6, KaTeX for maths, self-hosted Bricolage Grotesque and Figtree fonts, Playwright tests | `frontend/` |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2, PyJWT, scikit-learn 1.9, google-genai; optional Torch 2.11 + Transformers for retrieval and AKT | `backend/` |
| Database | PostgreSQL 16 with pgvector (Docker locally, Supabase in production) | `backend/docker-compose.yml` |
| Models | Qwen3.5-4B + LoRA (tutor), Qwen3-Embedding-0.6B (retrieval), AKT (knowledge tracing), Gemini (classification) | Hugging Face, `backend/models/akt/` |
| Hosting | Render web service (app), Hugging Face ZeroGPU Spaces (models) | `render.yaml`, `backend/model_hosting/` |

## 2. Models

The tutor uses two models the team trained. Use these repositories; the other repositories in the organisation hold earlier experiments.

| Repository | What it is | How the code loads it |
| --- | --- | --- |
| [`IITM-2026T3-DSAI-GROUP2/final-socratic-llm`](https://huggingface.co/IITM-2026T3-DSAI-GROUP2/final-socratic-llm) | LoRA adapter (rank 32, alpha 32, 16-bit) on `unsloth/Qwen3.5-4B` revision `3764fa35`; trained on 30,245 dialogues, 1,891 steps, validation loss 1.1049; adapter SHA-256 `b2a3238d…` | `backend/model_hosting/hf-space/app.py`: `DEFAULT_ADAPTER`, pinned to repository revision `5bc6b413`; override with `QWEN_ADAPTER_ID` / `QWEN_ADAPTER_REVISION` in the Space settings |
| [`IITM-2026T3-DSAI-GROUP2/kt-model-m5`](https://huggingface.co/IITM-2026T3-DSAI-GROUP2/kt-model-m5) | AKT knowledge-tracing model (491,468 parameters) with skill and question maps and its full evaluation (`eval_outputs/`) | The backend ships the evaluated checkpoint as `backend/models/akt/akt_best.pt` (SHA-256 `4e42c91f…`), loaded when `KT_MODEL=akt` |

Note: the repository's `scratch_assist2009/best_model/best_weights.pt` is an earlier export (SHA-256 `a8ff4c1a…`, epoch 6, test AUC 0.7767). To rebuild the evaluated model, use the backend copy (`4e42c91f…`, test AUC 0.7793) or upload it to the repository first.

To load the tutor adapter outside the Space:

```python
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

base = AutoModelForCausalLM.from_pretrained("unsloth/Qwen3.5-4B", revision="3764fa359b9082ea5a1e4a5e3ac3aaf6e9671636", torch_dtype="auto", device_map="auto")
model = PeftModel.from_pretrained(base, "IITM-2026T3-DSAI-GROUP2/final-socratic-llm", revision="5bc6b413e04c39e392e01a22d5d06be1deb318d7")
tok = AutoTokenizer.from_pretrained("IITM-2026T3-DSAI-GROUP2/final-socratic-llm", revision="5bc6b413e04c39e392e01a22d5d06be1deb318d7")
```

To check the AKT weights the backend will load: `cd backend && uv run --extra rag python scripts/check_akt.py`.

## 3. Repository layout

| Path | Contents |
| --- | --- |
| `backend/app/main.py` | FastAPI app, CORS, rate limits, serves `frontend/dist` |
| `backend/app/routers/` | `auth`, `courses`, `sessions`, `learners`, `practice`, `search`, `llm` endpoints |
| `backend/app/services/v2/` | Final turn pipeline: `planner.py` (classifier), `policy.py`, `responder.py`, `state.py`, `tutor.py` |
| `backend/app/services/` | v1 tutor (`tutor.py`), `controller.py` (backtracking stack), `akt.py` + `akt_net.py`, `learner_model.py`, `ncert.py` (retrieval), `ncert_graph.py`, `ncert_path.py`, `socratic.py` (reply model), `llm.py` (providers), `guardrails.py`, `misconception.py`, `step_finder.py`, `memory.py`, `trace.py` |
| `backend/app/prompts.toml` | Every system prompt in one file, loaded at start-up |
| `backend/models/akt/` | AKT checkpoint `akt_best.pt` (SHA-256 `4e42c91f…`), `model_info.json`, skill maps, `mapping_v2/` |
| `backend/model_hosting/` | `hf-space/` (tutor Space) and `embedding-space/` (encoder Space) |
| `backend/scripts/` | Maintenance and evaluation scripts (section 10) |
| `backend/eval/` | Router, misconception and memory evaluations with saved results |
| `backend/tests/` | 29 pytest files; embedded PostgreSQL, no Docker needed |
| `frontend/src/` | `App.jsx`, `api.js`, `components/` (`Workspace`, `Chat`, `SidePanel`, `PreviousChats`, `ConceptMap`, `Assessment`, `Login`, `RichText`, `Icon` SVG sprite, `math.js`), `styles.css` (the only stylesheet; design tokens at the top), `fonts/` |
| `frontend/DESIGN.md`, `frontend/PRODUCT.md` | Interface design system (type, colour tokens, motion, rules) and product brief |
| `Ncert Extraction Notebook/` | Six Kaggle notebooks: PDFs to pgvector |
| `Pilot M3/` | NCERT pilot pipeline, retrieval evaluation, prerequisite-graph pilot, demo app |
| `docs/milestone-1/` to `docs/milestone-5/` | Project reports and slides, data scripts (`milestone-2`), KT and fine-tuning notebooks (`milestone-3`), signatures (`docs/signatures/`) |
| `notes/<member>/` | Working notebooks per member (fine-tuning, KT, prerequisite graph) |
| `ai-log/` | Verbatim AI usage logs, rules in `AGENTS.md` |
| `render.yaml` | Render blueprint |
| `.github/workflows/ci.yml` | CI: backend tests, frontend build, secret scan |

## 4. Prerequisites

- Python 3.12 (pinned in `backend/.python-version`) and [uv](https://docs.astral.sh/uv/)
- Node.js 22 and npm
- Docker, for the local PostgreSQL with pgvector (tests do not need it)
- Optional: a Gemini API key, Hugging Face Space URLs and keys for the hosted models, and the NCERT corpus in a PostgreSQL `ncert_research` schema
- For training: a Kaggle or Colab account with a 16 GB T4 GPU

## 5. Run it locally

### 5.1 Backend

```bash
cd backend
cp .env.example .env              # fill ADMIN_PASSWORD and SECRET_KEY (see 5.3)
docker compose up -d              # PostgreSQL 16 + pgvector on localhost:5432 (user, password, db: tutor)
docker exec -it backend-db-1 psql -U tutor -d tutor -c "CREATE EXTENSION IF NOT EXISTS vector;"
uv sync --extra rag               # Python 3.12 venv with locked dependencies; rag adds torch + transformers
uv run --extra rag --env-file .env uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/docs for the interactive API (hidden when `APP_ENV=production`). Tables are created at start-up and a sample course pack is seeded. Without `--extra rag`, NCERT retrieval returns 503 "The NCERT question encoder is unavailable" unless `NCERT_EMBEDDING_URL` points to the hosted encoder.

Generate secrets with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(16))"   # ADMIN_PASSWORD
python -c "import secrets; print(secrets.token_urlsafe(48))"   # SECRET_KEY
```

### 5.2 Frontend

```bash
cd frontend
npm install
npm run dev                        # http://localhost:5173, /api is proxied to http://127.0.0.1:8000
```

Sign in with `ADMIN_USERNAME` and `ADMIN_PASSWORD` from `backend/.env`. `npm run build` writes `frontend/dist/`, which FastAPI serves at `/` in production.

### 5.3 Configuration

Copy `backend/.env.example`. Keep `.env` out of git; CI fails if one is committed.

| Variable | Purpose | Default |
| --- | --- | --- |
| `DATABASE_URL` | PostgreSQL connection string | `postgresql+psycopg://tutor:tutor@localhost:5432/tutor` |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD` | The one sign-in account | `admin`, random if unset in development |
| `SECRET_KEY` | Signs login tokens | required in production |
| `APP_ENV` | `production` refuses to start without secrets and hides `/docs` | development |
| `CORS_ORIGINS`, `TOKEN_MINUTES`, `MESSAGES_PER_MINUTE` | Allowed origins; token life; message rate limit | localhost 3000/5173; 480; 30 |
| `TUTOR_VERSION` | `v2` selects the final NCERT pipeline | `v1` |
| `V2_PLANNER_PROVIDER` | v2 classifier: `gemini`, `gemini:<model id>`, or `templates` (rules only). A `gemini-decision-*` model is called through the Gemini Decisions API | `gemini` (model from `GEMINI_MODEL`); Render: `gemini:gemini-decision-2` |
| `V2_CRITIC_PROVIDER`, `V2_CRITIC_FALLBACK`, `V2_TEACHER_FALLBACK` | Independent reply critic; model asked when the critic is under 0.65 confidence; writer used when no Qwen draft passes | Render: `gemini:gemini-decision-2`, `gemini:gemini-3.5-flash-lite`, `gemini:gemini-3.5-flash-lite` |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Gemini Developer API key (or Google ADC with `GOOGLE_CLOUD_PROJECT`); default model | `gemini-3-flash-preview` |
| `MESSAGE_CLASSIFIER_PROVIDER` | v1 message, turn, problem and path labels; memory capture | `qwen_finetuned` (Render: `gemini:gemini-3.5-flash-lite`) |
| `MISCONCEPTION_PROVIDER` | Explains a wrong method | follows `SOCRATIC_PROVIDER` (Render: `gemini:gemini-3.5-flash-lite`) |
| `STEP_FINDER_PROVIDER` | Names a wrong step; `none` = arithmetic check only | `qwen_finetuned` |
| `V2_TFIDF_ROUTER` | TF-IDF intent/scope router before the classifier | `off` |
| `V2_HISTORY` | Earlier chat given to the reply model: `off`, `previous`, `chat` | `off` |
| `V2_PLAN_LOG` | JSON-lines file of every plan (holds learner messages; keep out of git) | unset |
| `SOCRATIC_PROVIDER` | Reply model; `templates` switches it off | `qwen_finetuned` |
| `QWEN_URL`, `QWEN_API_KEY`, `QWEN_TIMEOUT` | Hosted fine-tuned model | unset; Render timeout 180 s |
| `NCERT_ENABLED` | `1` turns on NCERT retrieval from `ncert_research` | unset |
| `NCERT_EMBEDDING_URL`, `NCERT_EMBEDDING_API_KEY` | Hosted query encoder (`POST /embed`) | local encoder if unset |
| `NCERT_MODEL_URL`, `NCERT_MODEL_API_KEY`, `NCERT_MODEL_AUTH_HEADER`, `NCERT_MODEL_TIMEOUT` | Hosted grounded tutor endpoint | `Authorization`, 45 s |
| `NCERT_TOPIC_PASSAGES` | Passage chunks joined when a topic is taught | 5 |
| `NCERT_GRAPH`, `NCERT_GRAPH_RUN` | Use the `learning_graph` schema; pin a run | `1`, latest approved |
| `KT_MODEL` | `akt` scores mapped concepts with AKT (needs torch; Render installs the CPU wheel from `requirements-render.txt`) | smoothed accuracy |
| `TUTOR_MEMORY` | Reply-writer memory: `off`, `facts`, `full` | `full` |
| `OUTPUT_LEAK_GUARD` | Extra result-leak check on grounded replies; the answer-key check always runs | `off`; Render: `on` |
| `VITE_API_TARGET`, `VITE_API_TIMEOUT_MS`, `VITE_STREAM_TIMEOUT_MS` | Frontend dev proxy and timeouts (`frontend/.env`) | `http://127.0.0.1:8000`, 90,000, 120,000 |

## 6. How one tutor turn works (v2)

`POST /sessions/{id}/messages` calls `services/v2/tutor.handle_message` when `TUTOR_VERSION=v2` and the session's course is `ncert`; course-pack sessions use v1.

1. **Side panel.** A topic picked in the side panel opens directly, with no model call.
2. **Gather** (`policy.gather`): topic options from the learner's class and subject, allowed moves, the open topic's text and up to 100 recent turns.
3. **Plan** (`planner.plan`): with Gemini Decision 2, one Decisions API call answers closed-set questions (intent out of 13, the move out of those allowed now, the judgement of the pending step and of the original exercise, exercise and new-topic flags, menu item or option); with other models one LLM call returns a JSON `Plan`. `planner.check` blocks a move that is not allowed now, an option not offered, `teach` without a topic or study question, `redirect` outside abusive / answer request / off course, off course for a message containing a maths expression, and `ask` without its answer key. A blocked plan is repaired once; blocked twice, or no model, falls back to `planner.rules` (plain cues such as "give me the answer", "I'm stuck").
4. **Apply** (`policy.apply`): numeric answers are judged in code; a step back needs 2 help requests or 2 wrong answers in a row (`ncert_path.STUCK_LIMIT`, `WRONG_LIMIT`) and a prerequisite below its mastery threshold (`mastery_policy`, default 0.7); each judged answer is recorded for AKT.
5. **Respond** (`responder.py`): the fine-tuned Qwen writes the reply from the passage and the move's brief. The independent critic (`critic.py`) must approve each draft; a rejected draft is rewritten with the critic's reason, up to 3 drafts in all, then `V2_TEACHER_FALLBACK` writes a labelled reply, or a safe notice is sent. A critic answer under 0.65 confidence on a completion or step check goes to `V2_CRITIC_FALLBACK`.
6. **Save**: state, both turns, the learner's place and each AKT prediction (`answer_predictions`). Each step is emitted to the trace shown under "How this reply was made".

Why classification uses Gemini: the TF-IDF router (78.8% intent, 93.3% scope on an AI-written test set) gave low-confidence labels on real chat, and the fine-tuned Socratic Qwen often returned a sentence instead of a single label, so most classifier calls fell back. Classification first moved to Gemini 3.5 Flash-Lite returning JSON (examples in the AI logs under `ai-log/sandeep/milestone-5/`). The v2 planner and critic now use Gemini Decision 2: each field is a closed-set question and the model returns a probability per choice, so the answer is always one of the allowed options. `render.yaml` sets `MESSAGE_CLASSIFIER_PROVIDER` and `MISCONCEPTION_PROVIDER` to Gemini 3.5 Flash-Lite and `V2_PLANNER_PROVIDER` and `V2_CRITIC_PROVIDER` to Gemini Decision 2.

## 7. API reference

Every route except `GET /health` and `POST /auth/login` needs `Authorization: Bearer <token>`. Failed logins are limited to 10 a minute per address and tutor messages to 30 a minute (in memory, per process).

| Method and path | Purpose |
| --- | --- |
| `GET /health` | Liveness check |
| `POST /auth/login` | `{username, password}` → `access_token` |
| `GET /auth/me` | Who the token belongs to |
| `GET /courses`, `POST /courses` | List or ingest course packs |
| `GET /courses/{id}/concepts`, `GET /courses/{id}/graph` | Concepts (answers removed) and prerequisite graph |
| `GET /courses/ncert/chapters?grade=&subject=` | Approved chapters and topic headings |
| `POST /courses/ncert/skill-map/reload` | Re-read the AKT concept-to-skill map after a review |
| `POST /sessions` | Start a session `{learner_id, course_id, grade?, subject?, chapter?}` |
| `GET /sessions/{id}` | Session state and history |
| `POST /sessions/{id}/messages` | Learner text (`request_id` makes retries idempotent; `new_topic` clears context) → reply, action, label, concept, resource, misconception, wrong step |
| `POST /learners/{id}/answers`, `GET /learners/{id}/progress?course_id=` | Record an answer; readiness per concept |
| `GET /search?course_id=&q=` | Find the page or passage for a query |
| `POST /practice`, `POST /diagnostics` | Practice or diagnostic questions (answers hidden) |
| `POST /assessments`, `POST /assessments/{item_id}/answer` | Issue and grade assessment items |

A Postman collection is in `backend/postman/`; run it with `npx newman run postman/Socratic_AI_Tutor.postman_collection.json` after logging in.

## 8. Tests and CI

```bash
cd backend && uv run pytest -q            # 515 tests at commit 7970270b; 66 v2 tests still use stubs from before the decision model and fail
cd frontend && npm run build
npx playwright install chromium --only-shell
uv run --project ../backend npm test      # browser tests against a fixture server on port 8766
```

`frontend/tests/server.py` starts FastAPI on SQLite with one fixture passage (Class 10 Science, Chapter 11, "Electric current"), a three-concept graph and template replies, so the UI can be exercised without any model or database. At commit `63238b80`, 3 of the 5 browser tests pass. Two still expect labels from an earlier interface and need updating: "switches topics, preserves working on retry..." (`learner.spec.js:35`) and "opens a scoped textbook lesson... dark mode on mobile" (`learner.spec.js:94`, which looks for the old "Hint" and "Redirect" labels). CI (`.github/workflows/ci.yml`) runs the backend tests, the frontend build and a secret scan on every push and pull request; the browser-test steps are present but commented out.

## 9. Reproduce the data and models

| Component | Notebook or script | Runtime | Output |
| --- | --- | --- | --- |
| ASSISTments, chat corpus, NCERT chunks | `docs/milestone-2/data/scripts/run_pipeline.py`, `Milestone2_EDA.ipynb`; checks in `checks/check_data.py` | CPU | Processed data (also on Kaggle: `sandeepnalla6125/group-2-ds-and-ai-lab-project-data`) |
| NCERT corpus to pgvector | `Ncert Extraction Notebook/01_inventory_and_eda.ipynb` to `06_route_query.ipynb` | Kaggle, 2 × T4 for parsing and embedding | 7,221 passages, 1,024-d vectors, `ncert_research` schema |
| Knowledge tracing, 10 models | `notes/Mrityunjay Chakraborty/kt-models-comparision.ipynb` | Kaggle GPU | `best_weights.pt`, `best_model_info.json`, ID maps |
| KT evaluation | `notes/Mrityunjay Chakraborty/kt-model-milestone-5.ipynb` | Kaggle GPU | Baselines, calibration, robustness; HF `kt-model-m5` |
| Socratic model selection (Qwen, Gemma, Phi) | `docs/milestone-3/model_finetune/qwen-finetuning.ipynb`, `gemma-finetunning.ipynb`, `phi4mini-finetuning.ipynb` | Kaggle T4 | Adapters and `results.json` |
| Socratic model scale-up | `notes/hariom pandey/milestone-4/qwen-3-5-finetuning.ipynb` | Kaggle T4, 483 min | LoRA adapter |
| Earlier evaluation adapter (superseded) | `m5_qwen35_4bit_single_run.ipynb` in HF repo `final-model-with-evals`; 15,765 dialogues, 4-bit base, 986 steps | Kaggle T4, one 8.44-hour session | Adapter (SHA-256 `6019f1df…`); its results are no longer reported |
| Deployed Socratic model `final-socratic-llm` | Same training notebook run on the full split in 16-bit (`results/train_info.json`: `_run_mode: full`, `precision: 16-bit`); 30,245 dialogues, one epoch of 1,891 steps, validation loss 1.105 | Kaggle T4, 245.6 min, peak 11.45 GB | Adapter (SHA-256 `b2a3238d…`), train log, loss curve, leakage checks |
| Evaluation of the deployed model (all reported tutor results) | [Kaggle notebook, version 7](https://www.kaggle.com/code/hariom1407/m5-qwen3-5-socratic-tutor-eval-4-bit); report in `notes/hariom kumar/milestone-5/Docs/M5_Report.md` (v1.3) | Kaggle T4, 1.96 hours | 180 probes, pressure test, 460 test dialogues, latency |
| Prerequisite graph | `notes/hariom kumar/milestone-5/Prerequisite/final_prerequisite_graph.ipynb` | Gemini and gpt-oss APIs | `learning_graph` schema, `ncert-prerequisite-graph.html` |
| Message router (TF-IDF, off by default) | `backend/eval/message_router/benchmark.py`, `export_router.py` | CPU | `message_router.joblib` |
| Step finder | `backend/eval/misconception/eval_step_finder.py` | Model endpoints | `results/*.jsonl` |

Fixed settings worth keeping when reproducing: seed 42 everywhere; KT split 80/10/10 by student, windows of 200 steps, up to 4 skills per attempt; dialogue split by hashed problem text; loss on tutor turns only; 16-bit base on T4; final LoRA rank 32, alpha 32, dropout 0, one epoch of 1,891 steps; selection on validation only.

## 10. Backend scripts

| Script | Use |
| --- | --- |
| `scripts/check_akt.py` | Check that AKT loads (torch, file, checksum, skill map) |
| `scripts/load_skill_mapping.py --write` | Load the v2 concept-to-skill mapping into `kt_skills` and `concept_skill_map` |
| `scripts/eval_predictions.py [--csv]` | Compare AKT with smoothed accuracy on logged NCERT answers |
| `scripts/ncert_retrieval_probe.py` | Print top passages and scores to tune retrieval cut-offs |
| `scripts/plan_log_stats.py [file]` | Count who decided each v2 plan (model, repair, rules) from `V2_PLAN_LOG` |
| `scripts/seed_ncert_topics.py [--reapply]` | Create and fill `ncert_topics` (labels and hidden headings) |
| `scripts/merge_skill_shortlist.py` | Old file-based skill map (no longer read) |

## 11. Deploy

### Render (app)

`render.yaml` defines one free Python web service. Build: `cd frontend && npm ci && npm run build && cd ../backend && pip install -r requirements.txt`. Start: `cd backend && uvicorn app.main:app --host 0.0.0.0 --port $PORT`. It sets `APP_ENV=production`, `TUTOR_VERSION=v2`, `KT_MODEL=akt`, `NCERT_ENABLED=1`, generates `ADMIN_PASSWORD` and `SECRET_KEY`, and leaves secrets (`DATABASE_URL`, `GEMINI_API_KEY`, `QWEN_*`, `NCERT_*`) to the dashboard. `requirements.txt` installs the CPU-only Torch wheel (`torch==2.11.0+cpu` from the PyTorch CPU index) so that `KT_MODEL=akt` really runs AKT; before this fix the build had no Torch and AKT fell back quietly to smoothed accuracy. Run `python scripts/check_akt.py` on the server to confirm AKT loads, and watch memory on the 512 MB free instance after the change. Retrieval uses the hosted encoder, so it needs no Torch.

### Hugging Face Spaces (models)

- Tutor: `backend/model_hosting/hf-space/` (Gradio on ZeroGPU). The code loads `IITM-2026T3-DSAI-GROUP2/final-socratic-llm` at revision `5bc6b413…` on `unsloth/Qwen3.5-4B`; `QWEN_ADAPTER_ID` and `QWEN_ADAPTER_REVISION` in the Space settings override it. Endpoints: `/predict`, `/predict_grounded`, `/predict_grounded_chat`. The Space keeps its own copy of the `[socratic].tutor` prompt; change both together.
- Encoder: `backend/model_hosting/embedding-space/`. `POST /embed` with `Authorization: Bearer <EMBEDDING_API_KEY>`; set `GRADIO_SSR_MODE=false`. Deploy with `hf upload <owner>/<space> backend/model_hosting/embedding-space --repo-type space --exclude "**/__pycache__/**"`.

### Database

Supabase PostgreSQL with the `vector` extension. App tables are created at start-up; the NCERT corpus is loaded by notebook 05 into the private schema `ncert_research`, and the graph into `learning_graph`. Never expose these schemas to Supabase's `anon` or `authenticated` roles.

## 12. Extending the system

- **New course pack**: `POST /courses` with concepts (IDs and levels), prerequisite links, study material and questions with answers and hints. The builder in `docs/milestone-2/data/scripts/ncert/build_course_packs.py` shows the format; course-pack sessions use the v1 tutor.
- **New textbook corpus**: rerun notebooks 01 to 06 for the new PDFs, keep the same embedding model revision and query prefix as `services/ncert.py`, then run `scripts/seed_ncert_topics.py`.
- **New prompts**: edit `app/prompts.toml` and restart.
- **Interface changes**: change colours only through the tokens at the top of `frontend/src/styles.css`, keep icons in the `Icon.jsx` sprite, and follow the rules in `frontend/DESIGN.md`; run `npm run build` and the browser tests afterwards.
- **Own classifier**: set `V2_PLAN_LOG`, collect plans, train a model, and point `V2_PLANNER_PROVIDER` at it through `llm.get_provider`.

## 13. Known limitations for developers

- One shared account (`ADMIN_USERNAME`): learner IDs come from the client, so progress and chats are shared.
- Two browser tests are out of date with the current interface (section 8).
- In-memory rate limits are per process; behind a proxy they see the proxy's address.
- `OUTPUT_LEAK_GUARD` is off by default because its result check fires on worked textbook examples; Render turns it on now that the critic reviews every reply.
- The trace step is titled "Learner model (AKT)" even when readiness came from smoothed accuracy; read the step's detail, or `check_akt.py`, to see which one ran.
- Measured on the deployed app (21 December 2026, 10 replies in one session, the app's own response time from each reply's step trace): median 16.3 s, range 11.7 to 30.2 s. The Gemini Decision 2 planner took 0.34 to 0.57 s (median 0.37 s); writing and reviewing the reply took the most (median 7.7 s). In 1 of 10 replies the critic rejected three Qwen drafts and the Flash-Lite fallback wrote the reply (the 30.2 s one). Before the decision model and critic (18 December) the browser-timed median was 17.7 s. The model alone on a dedicated T4 needs 1.7 s at the median (3.5 s at the 95th percentile).
- AKT covers 123 ASSISTments maths skills; about 50 NCERT concepts have exact mappings; science uses smoothed accuracy.
- The served adapter revision can be overridden in the Space settings; confirm it before evaluating the live app.
- SocraTeach is CC BY-NC: non-commercial use only.

## 14. Contribution rules

Follow `AGENTS.md`: log AI prompts verbatim with `python ai-log/export_prompts.py <person> <milestone>`, never put secrets in logs, keep `.env` out of git, add dependencies with `uv add` and commit `pyproject.toml` and `uv.lock`.
