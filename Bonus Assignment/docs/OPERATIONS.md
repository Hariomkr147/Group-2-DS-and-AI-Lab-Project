# Study Desk operations

A local Universal AI Tutor pilot with a preloaded syllabus library. Choose a published syllabus, then ask for a Socratic hint or practise reviewed items. Chat gives a cited clue and guiding question so learners can work out the solution. Learner sessions pin an edition. Citations open the original page, section, or timestamp. The included foundations packs use original study notes aligned to the public [IITM Statistics course outline](https://study.iitm.ac.in/ds/course_pages/BSMA1002.html) and [Constitution of India](https://legislative.gov.in/constitution-of-india/).

## Run locally

Create an environment with Python 3.13 and install dependencies. Start PostgreSQL with pgvector, then copy `.env.example` to `.env`.

```powershell
uv venv --python 3.13
uv pip install -r requirements.txt --python .venv/Scripts/python.exe
npm ci
docker compose up -d
Copy-Item .env.example .env
```

The Docker defaults bind PostgreSQL to loopback on port 55441. If you use an installed PostgreSQL cluster, create a separate database with pgvector and set `DATABASE_URL`. Before seeding, set `HF_TOKEN` to a token with permission to call Hugging Face Inference Providers, or sign in locally with `hf auth login`. Set `GEMINI_API_KEY` for Google Gen AI and `GEMINI_REQUESTS_PER_MINUTE` to the rate shown for the project's guardrail model in AI Studio. Keep provider keys in the environment or your secrets manager. The tutor presents matching reading links during a provider outage. The original passages and learner data belong to your local database and storage.

Seed the illustrative library once, then run the API and web server in separate terminals from the project directory.

```powershell
.venv/Scripts/python.exe -m tutor.seed
.venv/Scripts/python.exe -m uvicorn tutor.api:app --host 127.0.0.1 --port 8041
npm run dev
```

Open [Study Desk](http://localhost:5173/). The API publishes a [typed schema](http://localhost:8041/docs). The browser uses an anonymous, persistent profile scoped to its local storage. Preserve the browser profile to keep its saved conversations and practice history.

If port 8041 is in use, set `TUTOR_API_PORT` in `.env` and use that same port in the Uvicorn command. Restart Vite to pick up the proxy setting.

For a single-server launch, run `npm run build` and start the API. Open the API port in your browser. The API serves `dist/` when a frontend build is present.

Vite uses Rollup’s WebAssembly build so the project can build without Rollup’s platform-specific native module. [Rollup migration guide](https://github.com/rollup/rollup/blob/master/docs/migration/index.md)

The library filters study packs by name. The address bar links to the active pack and topic, and the browser remembers the last topic for each edition. On a phone, **Expand reader** opens the cited passage in a full-screen reader.

The browser walkthrough checks the live IITM citation-to-practice journey at desktop and phone sizes. It also exercises a controlled answer containing an equation, Hindi prose, a table and an unavailable source at widths from 320 to 1440 pixels. The run writes desktop and phone screenshots plus a JSON report.

```powershell
npm exec -- playwright install chromium
node benchmark/browser_walkthrough.mjs http://127.0.0.1:8041
```

Open **Progress → Study on another browser** to connect a second browser. Create and copy a one-time code on the original browser, then enter it on the second browser within ten minutes. Both browsers can continue the same profile’s sessions and practice. Refresh the linked browsers list to see a new connection or remove its access. **Practice data sharing** is a separate, optional setting for future eligible answers in operator-run evaluations.

In **Ask**, the tutor answers questions about the syllabus with guidance and cites available readings. In **Practice**, new learners can start or skip a short diagnostic with one objective item per skill, up to three. Choose **Show hint** to reveal a prepared clue for the current question. **Progress** tracks a learner’s first objective answer to each question when they answer without a hint. It shows a mastery estimate after three eligible answers on the same topic and edition.

## Preload a syllabus

The bundled seed installs IITM BS Statistics and UPSC Polity. To add a syllabus before learners open the app, run the preload command on the host that can access PostgreSQL and the hosted embedding model.

```powershell
.venv/Scripts/python.exe -m tutor.preload --title "Example course" --edition "2026" syllabus.md reading.md
```

Use one outline and up to nine reading files. The command publishes the edition once it finds an outline topic and searchable text in every reading. If a reading has no searchable text, the command names the file and keeps the current published edition available. Repeat the command with the same inputs to reuse an edition. Use a fresh edition name when changing the inputs. The learner API and its OpenAPI schema expose the published library and study routes. To register course administration routes on a separate local deployment, set `TUTOR_ENABLE_EDITOR=1` and `TUTOR_EDITOR_TOKEN` before startup. Run `python -m tutor.importer` in a separate terminal with the same database and original-file settings. Use the local API explorer to create a learner profile and then to call the operator routes. Send the learner token as a Bearer authorization header and the editor passphrase as `X-Editor-Token`. Create a private pack, upload the outline and readings, then review the job before publication. The review can edit topic hierarchy, prerequisite IDs, passage labels and unreadable-page transcriptions. Publish with reviewed objective items when you want this edition to offer practice.

For a bookmarked textbook, `cloud/kaggle_pdf.py` produces a page manifest keyed to the original PDF's SHA-256. `python -m tutor.preparsed_pdf PDF MANIFEST --title TITLE --edition EDITION` checks the manifest, embeds the page text through Hugging Face and publishes the edition in the configured PostgreSQL database. Add `--check` to see the page and extraction counts before indexing. Use a separate edition name for a new parse. Citations can open an image of the exact physical PDF page and download the unchanged original.

The IITM Linear Algebra and Indian Polity textbook editions on the [private cloud Study Desk](https://huggingface.co/spaces/21f1006125/universal-study-desk) run independently of the desktop. The hosted banks contain 110 Linear Algebra questions across all nine chapters and 311 Indian Polity questions across all 80 numbered chapters, with extra sets for selected sections. A section without dedicated questions can open practice for its parent topic. The Docker runtime uses a database role limited to the `universal` schema. Free Space hardware can sleep between visits. [Hugging Face Spaces lifecycle](https://huggingface.co/docs/hub/en/spaces-overview#lifecycle-management)

## Model and benchmark

Gemini Decision 1 (`GUARD_MODEL=gemini-decision-1`) checks scope, evidence, and citations for generated hints. The default writer is the group's fine-tuned Qwen 3.5 4B at `space:IITM-2026T3-DSAI-GROUP2/final-socratic-llm`. Set `HF_TUTOR_SPACE_URL` to its Gradio endpoint. Reviewed exercise hints use a matching passage from the active syllabus edition and can be served during a verifier cooldown. [Gemini Decisions API](https://aistudio.google.com/docs/decisions-api)

For separate benchmark deployments, Hugging Face Inference Provider writers use `hf:owner/model:provider` and require structured output support. CoreWeave and Prime Intellect use the chat router with the requested provider pinned. [Hugging Face Chat Completion](https://huggingface.co/docs/inference-providers/tasks/chat-completion)

Before Gemini verifies a draft, the backend independently checks exact equalities it can parse in plain text and Markdown math. It uses rational arithmetic for decimals, fractions and percentages and offers the writer one repair. Gemini checks evidence, meaning, and coverage. For mixed requests, writing and verification use the syllabus part selected by the scope guard.

The scope guard identifies the reply language and script, which the writer and verifier both use. Hinglish uses Romanized Hindi and can keep standard English technical terms. When a fully covered Ask or Review turn has one primary passage, the writer can also cite one date-valid reading from the same edition for a formula or supporting step. Verification receives the cited excerpts, and the reader displays their citation buttons.

Decision 1 uses separate scope and draft checks. For a comparison with the earlier guard, set `GUARD_MODEL=gemini-3.5-flash-lite`. Its staging-only combined strategy is available with `TUTOR_SINGLE_GUARD=1` for eligible Ask turns. An interrupted verification can resume after the API rechecks access to all readings it used. [Development benchmarks](../benchmark/RESULTS.md)

PostgreSQL combines keyword search with hosted vectors from `Qwen/Qwen3-Embedding-0.6B` through the `deepinfra` provider. For explicit multipart questions, retrieval batches the full question and up to three clause searches into one embedding request, then interleaves the results. Set `HF_TOKEN` on the backend or sign in with `hf auth login` for local development. The token must be able to call Inference Providers for embedding and writing. For a dedicated embedding endpoint, set `EMBED_ENDPOINT` to its TEI `/embed` URL and set `HF_TOKEN` on the backend for a protected endpoint. [HF Inference Providers](https://huggingface.co/docs/inference-providers/index) · [HF embedding endpoints](https://huggingface.co/docs/inference-endpoints/tutorials/embedding)

Reindex each published edition when changing the embedding model, provider, endpoint or output dimension. Set `EMBED_REVISION` to record the Hub snapshot used for comparison. A shared provider can update its serving deployment independently. A dedicated endpoint can pin a model revision. During a hosted embedding outage, existing editions can still use keyword retrieval.

Prepare a different encoder on a published edition by running `.venv/Scripts/python.exe -m tutor.reindex --edition EDITION_ID` with that encoder's settings. Use `--public-pilots` to prepare both included packs. The command resumes any unfinished batches and makes the alternate index queryable once every passage is embedded. Run the API with the same encoder settings to use that index. Returning to the previous settings reuses its stored vectors. Citations, materials, reviewed items and learner progress retain their existing IDs.

The private Kaggle job runs on original synthetic data unless `BENCHMARK_DATA` points at a labelled benchmark file. That file uses the same structure as `SMOKE` in `benchmark/evaluate.py`. Give labelled releases separate development and test manifests with source-family IDs. The synthetic run checks model loading, embedding dimensions, ranking and output collection. Review real course answers before selecting production weights.

```powershell
kaggle kernels push -p benchmark --accelerator NvidiaL4 -t 2400
kaggle kernels status hariom1407/universal-tutor-retrieval-check
kaggle kernels output hariom1407/universal-tutor-retrieval-check -p benchmark/results
```

For live answer evaluation, run `.venv/Scripts/python.exe -m benchmark.replay cases.jsonl benchmark/results/run-a.jsonl` against a configured API. Each case supplies `id`, `pack` (published title), `slice`, `question`, and `accepted_statuses`. Use `acceptable_evidence_sets` for answerable questions. Each option contains every required `[source title, locator]` pair. Cases sharing a `conversation` run in order. Use `case_reviewer` for the instructor who signed off on the case and `review_notes` for expected facts or teaching behavior. Set `TUTOR_EVAL_TOKEN` in the environment for private packs.

Run `.venv/Scripts/python.exe benchmark/prepare_pilot.py` to prepare the draft course fixtures. It builds a retrieval corpus and a tutor replay manifest from the same notes used by the app. The 30 draft cases cover direct questions, paraphrases, multi-source answers, missing evidence and unrelated requests. Treat these as development questions pending instructor review and create a separate locked test before model selection.

For the holdout, use independent source families and keep each conversation and practice item in a single split. Set `source_groups` to stable family IDs across editions and packs, including groups consulted for nearby context. Use an empty list for cases with no source family. The instructor records their approval in `case_reviewer` and pins the published edition in `version`. Each answerable case needs an acceptable evidence set. The lock checks the splits for overlap and records file digests, ordered case labels and the model settings of the selected deployment.

```powershell
.venv/Scripts/python.exe -m benchmark.split_lock benchmark/results/pilot-replay.jsonl heldout-cases.jsonl holdout-lock.json --server http://127.0.0.1:8042
.venv/Scripts/python.exe -m benchmark.replay heldout-cases.jsonl benchmark/results/run-a.jsonl --lock holdout-lock.json --server http://127.0.0.1:8042
```

Compare candidate configurations on development cases before freezing the release choice. Prepare the blind review of the locked replay using the commands below. Share only `review.csv` with authorized graders and keep the key and raw replays with the evaluation operator. The sheet includes the conversation context, cited excerpts and grading notes. Edit only the six grade columns. Use yes or no for correctness and completeness, count factual claims supported by their citations, and score teaching usefulness from 1 to 5.

```powershell
.venv/Scripts/python.exe -m benchmark.blind_review prepare review.csv review-key.json benchmark/results/run-a.jsonl
.venv/Scripts/python.exe -m benchmark.blind_review merge review.csv review-key.json benchmark/results/reviewed
.venv/Scripts/python.exe -m benchmark.release_report benchmark/results/reviewed/reviewed-1.jsonl --lock holdout-lock.json --server http://127.0.0.1:8042
```

Reports give thresholds, sample counts, confidence intervals and teaching-usefulness scores. They count evidence cited within explanations and verify access for all returned reading links. The passing check requires a single complete replay, the frozen model and retrieval settings, and matching active editions on the target API. The replay also records model versions reported by the providers for diagnosis. Case-only locks and offline reports remain useful for reviewing historical results. Keep load and workspace isolation results with the release record.

To diagnose writing independently of retrieval, give each signed-off case its published `version` UUID and `fixed_passage_ids` from the editor’s passage preview API. Use the readings a tutor needs to answer the question, in the order the writers should receive them. The probe uses the same writer prompt and verifier as the app. Use `--as-of` to freeze the date for dated material.

```powershell
.venv/Scripts/python.exe -m benchmark.writer_probe writer-cases.jsonl benchmark/results/fixed --writer hf:Qwen/Qwen3.6-35B-A3B:deepinfra --writer gemini-3.5-flash-lite
.venv/Scripts/python.exe -m benchmark.blind_review prepare writer-review.csv writer-key.json benchmark/results/fixed/writer-1.jsonl benchmark/results/fixed/writer-2.jsonl
```

Grade the generated writer sheet to compare teaching quality with evidence held constant. Run the release report on the full API replay to evaluate retrieval and syllabus routing as well.

Use `--concurrency 10` with `python -m benchmark.live_retrieval` to measure hosted embedding and PostgreSQL retrieval under overlap. `EMBED_PREWARM=1` sends a hosted connectivity probe at API startup. The health route reports `embedding_warm` after a successful probe.

Measure the live progress stream and API replies by running one of the following commands against a pilot deployment. The infrastructure run requires Gemini to be disabled. The development run measures draft cases with both providers live. The checked release run requires instructor sign-off and pinned active editions for the answerable cases. It verifies each reply against the deployment's initial pipeline and edition. The performance gates use turns sent in full waves of ten. Reports include first status, total latency, stage timings and token counts.

```powershell
.venv/Scripts/python.exe -m benchmark.serve_load benchmark/results/pilot-replay.jsonl benchmark/results/infrastructure-run.json --mode infrastructure --concurrency 10
.venv/Scripts/python.exe -m benchmark.serve_load benchmark/results/pilot-replay.jsonl benchmark/results/development-run.json --mode development --concurrency 10
.venv/Scripts/python.exe -m benchmark.serve_load instructor-approved-cases.jsonl benchmark/results/checked-run.json --mode checked --concurrency 10
.venv/Scripts/python.exe -m benchmark.serve_load benchmark/development-journeys.jsonl benchmark/results/journey-run.json --mode journeys --concurrency 10 --server http://127.0.0.1:8043
```

Use the journey run to keep each learner in the same session across successive waves. It includes contextual follow-ups, an unrelated question, a mixed request and a dated question. Each wave starts when the previous one finishes. The report checks the expected routes and citations as well as the number of turns deferred by the request budget.

Use `--study-pause 60` to give each group a minute to read the previous answers before asking follow-ups. The report records the pause separately from the latency learners see after submitting a question.

Add `--quota-retries 1` to follow one automatic retry time per turn. Use up to `--quota-retries 3` to diagnose repeated cooldowns. The runner keeps the original message ID, waits until the server’s automatic retry time, and reports recovered turns and the full elapsed time from first submission. This option is available for development journeys. The checked release run measures the first attempt.

During a tutor turn, the Study Desk shows which stage is running. The authenticated progress stream carries stage names. Draft text and citations become available after the turn finishes. The existing request ID reconnects a retry to its saved answer or in-progress turn.

If the page reloads during an answer, the same tab reconnects to the running reply for that study session. The temporary browser marker contains the request ID. The tutor restores the conversation from the database and removes the marker when the reply is recovered.

After a temporary answer-provider error, use **Retry answer** in the same chat turn. The tutor keeps the original topic and shows the available reading links during the retry. If verification was interrupted, the tutor can resume it for up to 15 minutes after checking that the original readings are still available and valid for the requested date. The draft stays private until verification passes. Successful retries replace the failed response in place.

When the request budget is exhausted or Gemini asks the app to wait, the Study Desk shows the earliest manual retry time. Choose **Retry when available** to schedule one retry while the study session is open. Automatic attempts are spread over a few seconds so learners returning from the same cooldown avoid submitting together. Choose **Cancel scheduled retry** to try manually when eligible. Switching syllabuses or reloading clears the schedule. The saved question remains available for manual retry.

During a known Gemini cooldown, the tutor searches the preloaded readings by keyword and offers matching links from the selected edition. It saves the retry time with the turn.

Set effective dates and expiry when a reading applies for a limited period. The tutor checks those dates before drafting, can answer an explicitly dated historical question, and shows the date it used. When applicable readings disagree, the learner can open both readings and clarify the intended source or date.

`GEMINI_DAILY_CALL_LIMIT` sets an optional deployment-wide daily call limit. `0` leaves the limit to the provider. Calls are reserved before sending requests, and returned usage is recorded by UTC day in `universal.gemini_daily_usage` without storing prompts or learner IDs in that table. A retried turn with the same request ID can reconnect to the original in-progress call. At the configured limit, readings and the reviewed practice bank remain available.

Set `GEMINI_REQUESTS_PER_MINUTE` to the project's active model rate shown in Google AI Studio. A value of `0` disables local minute budgeting. API instances that use the same database, Gemini model and API key share the rolling count and provider cooldown. When instances use different keys for the same project, give them the same `GEMINI_QUOTA_SCOPE` label. If Gemini reports a daily request limit without a retry time, the tutor uses the next midnight Pacific reset. The quota table stores a hashed bucket identifier, timestamps and no prompts or learner identifiers. [Gemini rate limits](https://aistudio.google.com/docs/rate-limits#how-rate-limits-work)

To compare the four encoders and the reranker on Kaggle, run `.venv/Scripts/python.exe benchmark/package_kaggle.py` after preparing the fixtures, then submit `.runtime/kaggle-pilot` with the T4 accelerator. The generated private notebook contains the original sample notes and retrieval questions.

Learners can flag a response under the answer. Pack editors can review flags and associated traces. The trace records the edition, index, model usage and stage timings. Raw prompts and student identifiers are excluded from feedback exports. **Erase study history** removes conversations, practice attempts, mastery estimates and flags for the active learner profile. Pack editions remain available to that profile.

## Back up and restore a deployment

Use PostgreSQL client tools compatible with the source and destination databases. The backup captures one PostgreSQL snapshot and the original files referenced by that snapshot, including uploads still waiting for the import worker. `verify` checks the database dump and the original files against the saved checksums.

```powershell
$postgresBin = 'C:/Program Files/PostgreSQL/18/bin'
.venv/Scripts/python.exe -m tutor.backup create .runtime/backup-pilot --bin $postgresBin
.venv/Scripts/python.exe -m tutor.backup verify .runtime/backup-pilot
.venv/Scripts/python.exe -m tutor.backup restore .runtime/backup-pilot --originals .runtime/restored-originals --bin $postgresBin
```

Set `TUTOR_RESTORE_DATABASE_URL` to a dedicated empty database with pgvector available before running `restore`. Then start an isolated copy of the API with that database as `DATABASE_URL` and the restored folder as `TUTOR_ORIGINALS`. Check a published edition, an original citation download and a known practice record before switching a deployment. Keep the resulting backup under the same access controls as the learner data and readings it contains.

## Verification

```powershell
.venv/Scripts/python.exe -m unittest discover -s tests -v
npm run types
npm run build
```

Run the integration test against a local development database. It creates a private optics fixture with new profile, pack and item IDs. It exercises uploads, duplicate detection, review, publication, retrieval, citations, isolation, replies and scoring. The provider response is supplied by a test double. A live Gemini key and instructor-reviewed course benchmark are needed to evaluate actual answer quality.

Learner sessions and progress stay private to each profile. The library lists published packs the profile can access.

The local pilot uses a filesystem store and browser-managed profiles. A public rollout still needs managed accounts, a storage and model retention policy, a persistent production inference service, and the release evaluations in [the technical report](../Report.md#4-reproduction-and-limitations).
