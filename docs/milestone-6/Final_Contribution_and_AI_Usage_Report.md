# Final Contribution and AI Usage Report: Milestones 1 to 6

**Project:** Socratic AI Tutor for NCERT Classes 6–10: guiding a learner to the answer through probing questions
**Team:** Group 2, Data Science and AI Lab, IIT Madras BS
**Date:** 10 December 2026
**Repository:** `Hariomkr147/Group-2-DS-and-AI-Lab-Project`
**Models and datasets:** https://huggingface.co/IITM-2026T3-DSAI-GROUP2
**AI policy followed:** `docs/ai-policy.md` (https://bsc-iitm.github.io/dsai-lab-project/ai_policy.html)

## Contents

1. [Team and evidence](#1-team-and-evidence)
2. [Contribution at a glance](#2-contribution-at-a-glance)
3. [Milestone-by-milestone contributions](#3-milestone-by-milestone-contributions)
4. [Bonus: Universal AI Tutor (Study Desk)](#4-bonus-universal-ai-tutor-study-desk)
5. [AI & LLM Usage Disclosure](#5-ai--llm-usage-disclosure)
   - [5.1 AI Tools Utilized](#51-ai-tools-utilized)
   - [5.2 Significant Prompts and Responses](#52-significant-prompts-and-responses)
   - [5.3 Use of AI agents with the GitHub repository](#53-use-of-ai-agents-with-the-github-repository)
   - [5.4 Team Accountability Declaration](#54-team-accountability-declaration)
6. [Repository activity](#6-repository-activity)
7. [Sign-off](#7-sign-off)

---

## 1. Team and evidence

| Name | Roll number | Primary role |
|---|---|---|
| Sandeep Nalla | 21f1006125 | Backend developer |
| Hariom Kumar | 23f2004225 | RAG (search) agent and system integration |
| Hariom Pandey | 21f3002112 | Fine-tuned models |
| Mrityunjay Chakraborty | 21f3001385 | Frontend developer; knowledge tracing from M3 |

These were primary roles only. From M3 onward members worked across components; the milestone sections below say who owned each area.

Each member's work is taken from that member's own records:

| Source | Location | Covers |
|---|---|---|
| Work Contribution Logs (signed) | `docs/milestone-1/` to `docs/milestone 4/` | M1–M4 |
| M5 report, Appendix B (contribution) and C (AI use) | `docs/milestone-5/M5_Report.md` | M5 |
| Sandeep's verbatim prompt log | `ai-log/sandeep/milestone-4/`, `milestone-5/`, `milestone-6/` (exported word for word from Claude Code transcripts by `ai-log/export_prompts.py`) | M4–M6 |
| Hariom Kumar's AI logs | `ai-log/hariom kumar/`, M1–M6 summary report, bonus log | M1–M6, bonus |
| Hariom Pandey's AI logs | `ai-log/Hariom Pandey/ai_usage.md` (M3 run), `notes/Hariom Pandey Milestone5/AI Logs Socratic NCERT Tutor (Qwen3-4B fine-tuning).md` (M5), `ai-log/Hariom Pandey/AI_Usage_LogM5.pdf` (10 Dec, M6 work) | M3, M5, M6 |
| Mrityunjay's AI log | `ai-log/Mrityunjay/Milestone 4 AI Log.md` | M4 |
| Commit history, all 19 branches | GitHub repository | M1–M6 |

---

## 2. Contribution at a glance

| Milestone | Sandeep Nalla | Hariom Kumar | Hariom Pandey | Mrityunjay Chakraborty |
|---|---|---|---|---|
| **M1** Plan (22 Oct) | M1 report, slides, log; tutoring-system and KT model review | Architecture and delivery plan; fine-tuning research; first prototype | Candidate datasets for fine-tuning | Team coordination; JIRA board |
| **M2** Data (29 Oct) | NCERT prep scripts, concept chains, 161 test scenarios, EDA notebook, M2 report | NCERT scope (Classes 6–10, 10 books); M2 review and fixes | ASSISTments data for DKT; 37,413-dialogue chat corpus | Reviewed M2 report and slides |
| **M3** Models (5 Nov) | Baseline eval script; Phi-4-mini QLoRA run and adapter | Coordination; Qwen 3.5-4B and Gemma 4 fine-tunes; NCERT pilot; demo app; M3 report | DKT/SAKT/AKT comparison; Qwen3-4B trial | DKT/SAKT/AKT comparison |
| **M4** Training (19 Nov) | FastAPI backend, AKT loader, step finder (50 cases), prerequisite graph wiring | NCERT database (130 PDFs, 7,221 passages); retriever benchmark; HF hosting; TF-IDF router; frontend audit | Full Qwen3.5-4B training run; final adapter; benchmarking | Ten-model KT comparison; NCERT-to-skill mapping pack; M4 report and slides upload |
| **M5** Evaluation (27 Nov) | Guardrails, streaming layer events, misconception layer, graph-to-passage linkage, per-learner state | Prerequisite graph (840 concepts, 741 links); Supabase audit; M5 evaluation design and report | NCERT synthetic dialogues; Qwen3-4B fine-tune; base vs fine-tuned comparison | KT evaluation: leakage, baselines, bootstrap CIs, stress tests, compression |
| **M6** Final (10 Dec) | Tutor v2 (Gemini planner + Qwen replies), AKT map from DB, mastery panel, scope tags, chat history, Render deploy | RAG threshold/top-k calibration; Bright classroom UI redesign; final audit; M6 docs; bonus Universal AI Tutor | AKT loaded at startup, `check_akt.py`, theme polish | Updated NCERT skill-mapping handover (1 Dec) |

---

## 3. Milestone-by-milestone contributions

Each milestone lists the member's work as they recorded it, then the AI help they logged for it. Where a member kept no AI log for a milestone, the row says so.

### M1: Planning and architecture (22 October 2026)

| Member | Work done | AI involvement |
|---|---|---|
| Sandeep Nalla | Prepared the M1 report, presentation and contribution log; reviewed existing tutoring systems; compared knowledge-tracing models (DKT, AKT, DKVMN, SAKT) | No AI log kept for M1 |
| Hariom Kumar | Prepared the technical architecture and delivery plan (PDF); researched how to build and fine-tune the Socratic model and RAG pipeline; built an initial prototype app to test the tutoring loop | LLM assistant for scaffolding the prototype and its prompt loop, and for structuring the architecture document and the comparison of Khanmigo, MathGPT.ai, MATHia, Squirrel AI, Embibe and Alakh AI |
| Hariom Pandey | Explored candidate datasets for fine-tuning the Socratic model | No AI log kept for M1 |
| Mrityunjay Chakraborty | Coordinated team activities and managed the JIRA board | No AI log kept for M1 |

### M2: Dataset scope and preparation (29 October 2026)

| Member | Work done | AI involvement |
|---|---|---|
| Sandeep Nalla | NCERT text preparation scripts; concept chains, prerequisite links and practice questions (2 course packs); 161 labelled test scenarios and data checks; validation splits; EDA and preprocessing notebook; review fixes; hosted dataset folder; M2 report, slides and log | No AI log kept for M2 |
| Hariom Kumar | Fixed the NCERT scope (Maths and Science, Classes 6–10, 10 books, 116 chapters, later 130); reviewed the M2 report, EDA notebook and data against requirements and drove the fixes (dataset link, sample records, contradictory labels, answer-leaking hints, guardrail labels, references) | LLM assistant for mock-app iteration and for cross-checking dataset schemas, label consistency and report compliance |
| Hariom Pandey | ASSISTments data for DKT (cleaning, skill numbering, 200-step chunks, 80/20 split by student, hashes) and its report; 37,413-conversation corpus from SocraTeach and MathDial | No AI log kept for M2 |
| Mrityunjay Chakraborty | Reviewed the final M2 report and presentation | No AI log kept for M2 |

### M3: Model comparison (5 November 2026)

| Member | Work done | AI involvement |
|---|---|---|
| Sandeep Nalla | Zero-shot baseline evaluation script (ROUGE-L, question rate, reply length); Phi-4-mini-instruct QLoRA grid and final run; adapter on Hugging Face | No AI log kept for M3 |
| Hariom Kumar | Coordinated the team; prepared Socratic dialogue data; fine-tuned Qwen 3.5-4B and Gemma 4 E4B with QLoRA and compared four models; NCERT pilot; demo app; hosted the Qwen model; M3 report and slides | AI coding agents (Codex and Claude) for notebook and app code |
| Hariom Pandey | DKT, SAKT and AKT comparison with Mrityunjay; Qwen3-4B-Instruct trial fine-tune (`claudeaisocratic.ipynb`); initial Qwen3.5-4B LoRA run (180 steps, 15,690 training examples, adapter `NCERT-AI-Tutor-Qwen3.5-4B`) with a 15-question evaluation | Claude for the trial notebook (`claudeaisocratic.ipynb`); the initial run's prompts, filtering and evaluation are written up in `ai-log/Hariom Pandey/ai_usage.md` |
| Mrityunjay Chakraborty | DKT, SAKT and AKT comparison with Hariom Pandey | No AI log kept for M3 |

### M4: Full training and the working app (19 November 2026)

| Member | Work done | AI involvement |
|---|---|---|
| Sandeep Nalla | Backend (auth, sessions, AKT loader and checkpoint swap, controller, session stack); misconception and step finder evaluated on 50 cases; end-to-end pipeline; prerequisite graph from the notebook; Tier A shortlist; app testing | Claude Code (Sonnet 5.5; Fable 5.2 in two sessions; Opus 5.5 from 20 Nov): explaining FastAPI, uv, JWT and SQLAlchemy code; Supabase and pgvector setup; LLM provider API; misconception detector and eval; HF Space for the Qwen model; guardrail switches; LLM conversation layer; AKT wiring. All prompts logged verbatim |
| Hariom Kumar | Designed and ran the NCERT database pipeline on GPU (130 PDFs, 3,066 pages, 7,221 passages, chose MinerU and Qwen3 embeddings, pgvector); retriever benchmark; LLM hosting on HF Space; TF-IDF message router and guardrails; backend topic audit; frontend audit; mixed maths and science Qwen run; release `3371af5f` heading fix verified with 90 passing tests | Antigravity and Codex (GPT-6), with the `ponytail` and `ui-ux-pro-max` skills, for helper code only: Kaggle output scripts, chunking review, pgvector SQL, pytest fixtures, router benchmark scripts, Playwright tests, checkpoint-resume callback. Pipeline design, model and router choices, and the answer-gating rule were his |
| Hariom Pandey | Full Qwen3.5-4B LoRA training on one T4 (1,500 steps, validation loss 0.9591); final adapter (`lora_adapter.zip`); benchmarking; analysis of whether NCERT data is needed | No AI log kept for the M4 run; results and settings are in the M4 report |
| Mrityunjay Chakraborty | Fixed the KT pipeline (merged multi-skill steps) and ran the ten-model comparison; NCERT-to-skill mapping pack (123-skill vocabulary, 365-concept review sheet, science list); uploaded the M4 report and slides; app testing | An AI assistant generated the mapping files and their README (932 concepts, 937 candidate rows); his log does not record the tool name |

### M5: Evaluation (27 November 2026)

| Member | Work done | AI involvement |
|---|---|---|
| Sandeep Nalla | Guardrails; streaming layer events shown in the UI; misconception layer; prerequisite graph linked to NCERT passages; per-learner graph mastery; backtracking triggered by answers; conversation memory switch; request logging | Claude Code (Opus 5.5): graph endpoint and tests, LLM turn classifier replacing regex, backtracking review, answer-leak guardrails, learner graph, ai-log export script |
| Hariom Kumar | Designed the prerequisite graph method and built its notebook and offline viewer (840 concepts, 741 approved links, 0 cycles, 130 chapters); Supabase audit (7,221 passages, duplicate release removed, 100% cross-schema links); M5 evaluation design and report integration | OpenAI Sol 6.2 for the graph notebook, second-model audit and database audit; Claude Opus 5.5 for the cross-milestone audit and M5 documents |
| Hariom Pandey | NCERT synthetic dialogues (8 scenarios, 1,498 of 2,378 kept after fact-check); `NewGeneratedDataset`; Qwen3-4B QLoRA (4,096 tokens, 13,375 chats); base vs fine-tuned comparison | Claude for diagnosis and notebook code; Qwen3-4B-Instruct as dialogue generator and as fact-check judge; another assistant for the dataset merge |
| Mrityunjay Chakraborty | KT evaluation: leakage checks, six baselines, slices, bootstrap CIs (test AUC 0.777), error analysis, stress and OOD tests, interpretability, efficiency, compression (`kt-model-milestone-5.ipynb`, 30 output tables and figures) | No individual log. The M5 report records team use of Claude for notebook audit, the evaluation notebook, leakage checks and drafting |

### M6: Final system and documentation (10 December 2026)

| Member | Work done | AI involvement |
|---|---|---|
| Sandeep Nalla | Tutor v2 (Gemini 3.5 Flash-Lite plans, fine-tuned Qwen replies); prompts in `prompts.toml`; AKT skill map loaded from the database with per-concept thresholds; mastery per subject and chapter; comparison questions; session scope tags; chat history passed to the model (100 turns); output guardrail switch; Render deployment | Claude Code (Opus 5.5): v2 design (state, planner, policy, responder), RAG calibration follow-ups, mastery calculation, prompt reviews, payload logging, scope tags |
| Hariom Kumar | RAG threshold and top-k research over 170 queries, handed to Sandeep (top-k 5 topics, 0.60 floor, 0.675 high confidence, 0.025 margin, 1–2 passages); chose the Bright classroom visual direction and reviewed the redesign and contrast fixes before merging them through PR #21; final audit; M6 documentation package including this report | Codex for the calibration sweeps; Claude Opus 5.5 (Claude Code) for the `design-taste-frontend` audit, the redesign code, the final audit and the M6 documentation. Thresholds were chosen by him from the sweep results |
| Hariom Pandey | AKT loaded at startup when `KT_MODEL=akt`; `check_akt.py` diagnostic (AKT loaded, 123 skills, 50 concepts mapped); `theme.css` styling layer; AKT source badge in the side panel | Claude (claude.ai chat), 24 prompts in Hinglish, logged in `AI_Usage_LogM5.pdf` (dated 10 December; the file name predates the M6 folder). He ran every command himself |
| Mrityunjay Chakraborty | Sent the updated NCERT skill-mapping handover (`ncert_skill_mapping_handover.zip`) that Sandeep loaded into the database on 1 December | No AI log for M6 |

---

## 4. Bonus: Universal AI Tutor (Study Desk)

Hariom Kumar built the bonus deliverable, a two-subject tutor for **UPSC Indian Polity** and **Linear Algebra (Maths 2)**, with help from ChatGPT (OpenAI GPT-6.2 Sol). The final build passed 93 local tests and 50 live question checks.

- **Live app:** https://21f1006125-universal-study-desk.hf.space/
- **Tutor model:** https://huggingface.co/IITM-2026T3-DSAI-GROUP2/final-socratic-llm (the group's fine-tuned 4B model; the 35B fallback was removed)
- **Stack:** Python, PyMuPDF, React, Playwright, Hugging Face Spaces, Supabase (PostgreSQL) for retrieval and chat storage, Gemini Decision 1 for checking generated hints

| Decided and supplied by Hariom Kumar | Done with AI assistance |
|---|---|
| Set the two-subject scope (Indian Polity, Linear Algebra) | Prepared the Indian Polity textbook for retrieval; fixed the cited hint for the 42nd Amendment (Appendix IV) |
| Chose the group's fine-tuned 4B model | Implemented cited hints, reading steps, and new and previous chats |
| Supplied the Linear Algebra examples and the exam paper | Transcribed the 33 scored exam questions from the PDF and automated the live retest |
| Reported failures seen in the live app | Fixed missing hints, verification failures and the 35B fallback; the final audit fixed text lost while a new chat opened and how partial practice hints count toward mastery |

The audit covered normal learner use; capacity under peak load was not measured. The prompts are in Section 5.2.

---

## 5. AI & LLM Usage Disclosure

This section follows the three parts required by `docs/ai-policy.md`, plus a statement on the repository restrictions.

### 5.1 AI Tools Utilized

Only tools used during development are listed. Models that run inside the product (the fine-tuned Qwen3.5-4B tutor, AKT, Gemini 3.5 Flash-Lite as classifier and planner, Qwen3-Embedding-0.6B) are part of the system, not development aids.

**1. Claude Code (Claude Sonnet 5.5, Claude Fable 5.2, Claude Opus 5.5)**
- **Used by:** Sandeep Nalla, M4–M6
- **Purpose of Use:** concepts (FastAPI dependencies, uv, JWT, SQLAlchemy sessions, ASGI), coding, debugging the live chat, design of tutor v2, prompt review, setup documentation
- **Shared Chat Link / Conversation File:** no shareable link; verbatim prompts per session in `ai-log/sandeep/milestone-4/`, `milestone-5/`, `milestone-6/`, each listing the files the AI edited
- **Contribution and Validation:** each change was tested in the running app and wrong replies were pasted back as evidence; backend test suite run; suggestions he disagreed with were rejected or reverted (regex classifiers, hard-coded limits, textbook-sentence fallback)

**2. Antigravity and OpenAI Codex (GPT-6)**
- **Used by:** Hariom Kumar, M3–M4 (and Codex for M6 calibration sweeps); `ponytail` and `ui-ux-pro-max` skills
- **Purpose of Use:** data preparation scripts, SQL and pgvector queries, pytest fixtures, benchmarking, frontend refactoring, Playwright tests
- **Shared Chat Link / Conversation File:** local CLI sessions; logs in `ai-log/hariom kumar/2026-11-06-*` to `2026-11-19-*`
- **Contribution and Validation:** he designed the pipeline, the intent/scope router and the extractive fallback, and set every requirement in the prompts; AI output was limited to helper code and was checked against live Supabase queries, pytest (73, 76 and 90 passing tests at different points), Playwright runs down to 375 px, and benchmark confusion matrices

**3. OpenAI Sol 6.2**
- **Used by:** Hariom Kumar, M5
- **Purpose of Use:** prerequisite graph notebook, second-model audit, offline HTML viewer; Supabase status, cleanup and cross-schema audit
- **Shared Chat Link / Conversation File:** `ai-log/hariom kumar/2026-11-26-milestone-5-prerequisite-audit-and-docs.md`
- **Contribution and Validation:** he defined the graph method and acceptance checks; graph verified acyclic (840 concepts, 741 approved links); 7,595/7,595 node and 3,813/3,813 edge references matched to passages; superseded release diffed before deletion, with `3371af5f` kept intact

**4. Claude Opus 5.5 (Hariom Kumar)**
- **Used by:** Hariom Kumar, M5–M6
- **Purpose of Use:** cross-milestone audit of evaluations, models and datasets; M5 and M6 documentation; `design-taste-frontend` UI audit and the Bright classroom redesign code (Claude Code); drafting this report from the team's own logs and commits
- **Shared Chat Link / Conversation File:** `ai-log/hariom kumar/2026-11-26-milestone-5-prerequisite-audit-and-docs.md`; M6 log `2026-12-10-m6-docs-frontend-taste-and-rag-tuning.md`
- **Contribution and Validation:** audit findings were checked against executed notebooks and published tables; he chose the visual direction, reviewed the UI changes in the browser and merged them through PR #21; this report's contents were taken only from members' signed logs, AI logs and commits, and each member signs it below

**5. ChatGPT (OpenAI GPT-6.2 Sol)**
- **Used by:** Hariom Kumar, bonus
- **Purpose of Use:** retrieval setup for Indian Polity, cited hints, saved chats, live testing and final audit of the Universal AI Tutor
- **Shared Chat Link / Conversation File:** bonus log (`universal-tutor-bonus`, 10 Dec 2026)
- **Contribution and Validation:** he set the scope, chose the model, supplied the test questions and reported failures; final build passed 93 local tests and 50 live question checks

**6. Gemini Decision 1**
- **Used by:** Hariom Kumar, bonus
- **Purpose of Use:** checking generated hints
- **Shared Chat Link / Conversation File:** bonus log
- **Contribution and Validation:** used as a second check on hint quality alongside the live retest

**7. Claude (Anthropic; claude.ai and notebook assistance)**
- **Used by:** Hariom Pandey, M3, M5, M6
- **Purpose of Use:** diagnosing the first model's answer leaks and false agreement; dataset and training code; AKT activation; UI styling; Windows setup errors
- **Shared Chat Link / Conversation File:** `ai-log/Hariom Pandey/ai_usage.md` (M3); `notes/Hariom Pandey Milestone5/AI Logs Socratic NCERT Tutor (Qwen3-4B fine-tuning).md` (M5); `ai-log/Hariom Pandey/AI_Usage_LogM5.pdf` (M6)
- **Contribution and Validation:** he ran every command himself; printed a masked training example to confirm loss only on tutor words; read sample replies because rule-based pass rates can be wrong; checked `check_akt.py` output (4 right answers p = 0.865, 4 wrong p = 0.749); fixed a duplicate line in `main.py` before pushing

**8. Qwen3-4B-Instruct-2507 (4-bit, Unsloth, Kaggle T4)**
- **Used by:** Hariom Pandey, M5
- **Purpose of Use:** generating synthetic NCERT tutoring dialogues; acting as fact-check judge
- **Shared Chat Link / Conversation File:** `notes/Hariom Pandey Milestone5/` (log and notebook)
- **Contribution and Validation:** automatic rule filters plus judge flags (685 false "not quite", 248 bad facts, 82 false praise); 1,498 of 2,378 chats kept; some opening lines written from fixed templates so they are always correct; no full human check (stated as a limit)

**9. Claude (team use for the M5 report)**
- **Used by:** all members, M5
- **Purpose of Use:** auditing notebooks against M5 requirements, writing the single-session evaluation notebook, leakage checks, statistics from saved outputs, reviewing logged replies, drafting the report and slides
- **Shared Chat Link / Conversation File:** `docs/milestone-5/M5_Report.md`, Appendix C
- **Contribution and Validation:** every figure was taken from executed notebooks, published tables, dataset files and the graph export; the team reviewed and approved the content

**10. Assistants not named in the member's log**
- **Used by:** Hariom Kumar (M1–M2 general LLM assistant), Hariom Pandey (M5 dataset merge and judge script), Mrityunjay Chakraborty (M4 skill mapping files)
- **Purpose of Use:** prototype and document drafting; dataset merge; generating the NCERT-to-ASSISTments mapping files
- **Shared Chat Link / Conversation File:** Hariom Kumar's M1–M6 summary report; `notes/Hariom Pandey Milestone5/`; `ai-log/Mrityunjay/Milestone 4 AI Log.md`
- **Contribution and Validation:** maths skill mappings are marked as unreviewed suggestions needing a subject expert; science concepts marked unmapped; skills looked up by ID because two share a name

### 5.2 Significant Prompts and Responses

No shareable conversation links are available; the conversation files in 5.1 hold the full prompts. Sandeep's prompts are verbatim; others are shortened from the members' logs.

#### Sandeep Nalla (Claude Code)

| Tool and problem addressed | Prompt(s) | Relevant response | Action taken |
|---|---|---|---|
| Claude Code: misconception detector worked only for hard-coded rules | "I am not convinced with current implemented misconception detector since it works well for given hardcoded rules. If I add new materials, it doesn't work" | Proposed an LLM step finder that returns the first wrong step and the error; wrote `step_finder.py`, `eval_step_finder.py` and a 50-case set | Reviewed the cases himself ("I reviewed a couple of questions in the file"); ran the eval against the fine-tuned Qwen; renamed the eval folder |
| Claude Code: rigid, repetitive tutor replies | "I want a good conversational style and good interactive communication. I am fine even if you use qwen3.5 model for classification and respond appropriately" | Added an LLM conversation layer (`conversation.py`) and decider with tests | Tested in the UI; found correct answers marked wrong and had it fixed; removed the "I can help with" suffix |
| Claude Code: TA feedback on per-learner navigation | "backtracking should be triggered by the learner's answer. Keep state per learne along with per session" | Built `learner_graph.py`, a per-learner mastery endpoint and next/review lists in the side panel | Found a "not found" error and had it fixed; made items clickable; removed "Show all concepts" |
| Claude Code: complex design giving irrelevant answers | "I want a simple design without disturbing existing implementation - we can have v2 version. let's depend mostly on gemini for decision making and qwen finetune model for responding" | Built v2 (`state.py`, `planner.py`, `policy.py`, `responder.py`) behind a switch, with tests | Tested live chats; challenged wrong "frustrated" and "off course" labels; had prompts fixed; turned TF-IDF off for v2 |
| Claude Code: RAG context sent oddly to Qwen | "looks like we are not sending rag context correctly to qwen model" | Reformatted the passage context; proposed textbook sentences as a fallback | Rejected the fallback ("let socratic model respond from given context"); kept the guardrail behind an output-guardrail flag, default off |
| Claude Code: RAG scope too narrow | "provide an option to remove scopes so it will expand scope" | Added class, subject and chapter tags above the chat, removable right to left, with the backend query widening to match | Chose option A for restoring scope on chapter change |

#### Hariom Kumar (Codex GPT-6, OpenAI Sol 6.2, Claude Opus 5.5, ChatGPT GPT-6.2 Sol)

| Tool and problem addressed | Prompt(s) | Relevant response | Action taken |
|---|---|---|---|
| Codex: chunking NCERT text | "ensure formulas marked with LaTeX delimiters ($...$ and $$...$$) and multi-row tables are not split across chunks. Add regex cleaning to strip OCR page headers, footers, and blank pages" | Delimiter-aware chunking and clean-up routine | Audited chunk boundaries on sample chapters; 7,221 clean passages |
| Codex: pgvector schema | "Draft PostgreSQL migration for Supabase pgvector under the schema 'ncert_research' … Include an HNSW index on embedding using cosine distance" | SQL DDL with HNSW index | Verified the schema in Supabase and the release ingestion |
| Codex: message router under 512 MB RAM | "Run an empirical CPU benchmark comparing TF-IDF + Logistic Regression, MiniLM-L6 embeddings, and DeBERTa-v3 zero-shot on 281 synthetic evaluation cases" | Latency, memory and accuracy for each candidate | Chose TF-IDF (78.8% intent, 93.3% scope, under 3 ms); added answer-gating in `tutor.py`; 73 tests passed |
| Codex: Kaggle 12-hour limit | "trigger a clean checkpoint save at 11 hours 45 minutes, preserving LoRA adapter weights, optimizer state, scheduler, and RNG state" | Time-based checkpoint callback | Resumed from step 2,380 and completed 3,073 steps |
| OpenAI Sol 6.2: prerequisite graph | Run the pipeline over all 6,858 eligible passages, with a second-model audit of isolated concepts and weak links, and export an offline HTML viewer | Notebook with `view`, `reaudit`, `build` modes; audit resolved 210 isolated concepts (186 links, 24 related topics) | Published run `a0716faa` (840 concepts, 741 links, 0 cycles) after checking counts |
| ChatGPT GPT-6.2 Sol: bonus tutor | 1. Help prepare the Indian Polity textbook for retrieval and fix the cited hint for the 42nd Amendment in Appendix IV. 2. Add new and previous chats, use our fine-tuned 4B model, and keep the app limited to Linear Algebra and Indian Polity. 3. Test the supplied Linear Algebra examples and exam paper on Hugging Face. Fix missing hints, verification failures, and the 35B fallback. 4. Audit the final app, fix reproducible issues, and rerun the checks. | Retrieval and cited hints; saved chats; 33 exam questions transcribed and an automated live retest; fixes from the audit | Set scope and model, supplied test material, reported live failures; final build passed 93 local tests and 50 live checks |

#### Hariom Pandey (Claude, Qwen3-4B-Instruct)

| Tool and problem addressed | Prompt(s) | Relevant response | Action taken |
|---|---|---|---|
| Claude: first model inconsistent, leaked answers, agreed with wrong statements | Diagnose why, using the instructor's feedback and my old notebooks; remove off-domain data and the 512-token limit | Explained the causes; wrote notebook cells for data, training and evaluation | Removed K12 direct-answer and UltraChat data; trained at 4,096 tokens on 13,375 chats |
| Qwen3-4B-Instruct: NCERT-grounded data | "Write a realistic dialogue between a Class N student and a tutor. The passage is the only source of facts." (8 scenarios) | 2,378 dialogues; judge flagged 685 false "not quite", 248 bad facts, 82 false praise | Kept 1,498 after filters; listed synthetic data as a limit |
| Claude: AKT not active in the app | "AKT ko wire up krna hai … skill mapping ko dhyan me rakh k krwa do" | Found AKT wired in code but off by configuration; gave `check_akt.py` and a 2-line `main.py` edit | Ran the check: AKT loaded, 123 skills, 50 concepts; right history scored higher than wrong |
| Claude: `uv sync` blocked by Windows (os error 4551) | "Step by step krwa do" | Windows blocked the downloaded interpreter; use a venv elsewhere, then system Python with `--no-dev` | Confirmed torch 2.11.0 imports in the venv |
| Claude: mastery looked deterministic | "UI ka mastery deterministic lag raha hai, AKT ki prediction nahi hai" | Most numbers use (correct+1)/(attempts+2) because AKT maps only about 50 maths concepts | Raised with the team before any change; added an AKT/accuracy source badge |
| Claude: UI polish | "frontend me change krwa do, achhe production jaisa dikhe" | New `theme.css` override and a one-line import | Kept it styling only; left his own `styles.css` out of the PR |

#### Mrityunjay Chakraborty

| Tool and problem addressed | Prompt(s) | Relevant response | Action taken |
|---|---|---|---|
| Unnamed assistant: map NCERT concepts to ASSISTments skills | "Create the NCERT to ASSISTments skill mapping files (concept list, skill vocabulary, maths candidate review sheet, science unmapped list)." | `ncert_concept_list.csv` (932 concepts), skill vocabulary (123 skills), maths review sheet (937 rows, 365 concepts, up to 3 suggestions each), `science_unmapped.csv` (567), README | Marked maths mappings as unreviewed suggestions for a subject expert; noted lookup by skill ID; the mapping was later loaded into the database by Sandeep (1 Dec) |
| Unnamed assistant: AI log | "Write an AI log per AGENTS.md describing how all these files were created." | `Milestone 4 AI Log.md` | Committed to `ai-log/Mrityunjay/` |

### 5.3 Use of AI agents with the GitHub repository

The policy prohibits autonomous AI agents from performing direct GitHub operations and requires members to run Git and GitHub operations themselves.

- AI assistants worked on members' local working copies, as recorded in the logs above. Members reviewed each change before it was committed.
- AI tools advised on Git commands where asked; for example, Hariom Pandey ran the branch, commit and push steps of his 10 December session himself.
- Routine automation is limited to the GitHub Actions CI workflow (`.github/workflows/ci.yml`), which the policy permits.

The commit history shows commits created from an AI coding session. They are disclosed here:

| Member | Commits | Date | What the history shows |
|---|---|---|---|
| Hariom Kumar | `75a2b998` Redesign frontend: Bright classroom; `3d76ef23` theme.css: fix contrast and keyboard focus (branch `ui-redesign`) | 10 Dec 2026 | Created from a Claude Code session (co-author line in the commit). Hariom Kumar chose the design direction, reviewed the changes, and the branch was merged into `main` through pull request #21 from his account (merge `63238b80`) |
| Sandeep Nalla | `f995da55`, `5517ff8f`, `ca8c3546`, `8e92fdfa`, `4635467d` (M2 report and data folders) | 29 Oct 2026 | Carry a Claude Sonnet 5.5 co-author line |

No other commit in the repository carries an AI co-author line. From the M6 submission onward, the team commits, pushes and merges by hand only.

### 5.4 Team Accountability Declaration

The team confirms that:

- All AI-generated code, content, and recommendations incorporated into the project have been reviewed and appropriately validated by the team.
- Project decisions, experimental results, and conclusions are supported by the team's independent reasoning and evidence.
- Every team member understands their contributions and can explain and defend the relevant work independently.

---

## 6. Repository activity

Across all 19 branches, excluding merge commits:

| Member | M1 | M2 | M3 | M4 | M5 | M6 | Total |
|---|---|---|---|---|---|---|---|
| Sandeep Nalla | 7 | 11 | 9 | 16 | 13 | 17 | 73 |
| Hariom Kumar | 1 | 4 | 13 | 31 | 4 | 2 | 55 |
| Mrityunjay Chakraborty | 0 | 0 | 0 | 24 | 5 | 0 | 29 |
| Hariom Pandey | 0 | 0 | 4 | 6 | 4 | 4 | 18 |

Milestone windows by commit date: M1 to 22 Oct, M2 to 29 Oct, M3 to 6 Nov, M4 to 20 Nov, M5 to 27 Nov, M6 after. Commit counts understate work done in Kaggle notebooks and on Hugging Face, which reached the repository in a few large uploads, and work in M1–M2 that was shared as documents.

---

## 7. Sign-off

By signing, each member confirms that the contributions and AI usage recorded for them in this report are accurate, that they agree with the declaration in Section 5.4, and that, apart from the commits disclosed in Section 5.3, they executed all Git and GitHub operations themselves.

| Name | Roll number | Signature | Date |
|---|---|---|---|
| Sandeep Nalla | 21f1006125 | <img src="../signatures/sandeep_nalla.jpg" alt="Signature of Sandeep Nalla" height="40"> | 10-12-2026 |
| Hariom Kumar | 23f2004225 | <img src="../signatures/hariom_kumar.jpg" alt="Signature of Hariom Kumar" height="40"> | 10-12-2026 |
| Hariom Pandey | 21f3002112 | <img src="../signatures/hariom_pandey.jpeg" alt="Signature of Hariom Pandey" height="40"> | 10-12-2026 |
| Mrityunjay Chakraborty | 21f3001385 | <img src="../signatures/mrityunjay_chakraborty.jpg" alt="Signature of Mrityunjay Chakraborty" height="40"> | 10-12-2026 |
