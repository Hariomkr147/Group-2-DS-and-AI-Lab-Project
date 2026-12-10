# AI Usage Log Summary Report (Milestones 1–6)

**Team Member:** Hariom Kumar (`23f2004225`)  
**Primary Role:** Build the RAG (Search) Agent & System Integration  
**Project:** Socratic AI Tutor — Group 2, Data Science and AI Lab (IIT Madras BS)  
**Date:** 2026-12-10

---

## Executive Summary

Across **Milestones 1 through 6**, AI coding assistants and LLMs were used systematically for **prototyping, NCERT corpus extraction, RAG calibration, guardrail/frontend auditing, prerequisite graph generation, and milestone documentation**. All AI outputs were verified against live PostgreSQL/Supabase queries, pytest/Playwright test suites, and team code reviews.

---

## Milestone-by-Milestone Breakdown

### Milestone 1 — Planning, Architecture & Initial Prototype (`2026-10-22`)
*Source evidence:* `docs/milestone-1/Work_Contribution_Log.md`, `docs/milestone-1/Milestone1_Report.md`

- **Work Done:**
  - Prepared the technical architecture and delivery plan (PDF) and shared it with the team for review.
  - Researched approaches for building and fine-tuning the Socratic tutoring model and RAG pipeline.
  - Built an initial **working prototype / mock app** to validate the Socratic tutoring loop end-to-end before production implementation.
- **Likely AI-Assisted Parts:**
  - Rapid scaffolding of the initial mock app / prototype UI and LLM prompt loop.
  - Structuring the technical architecture document, comparing existing tutoring systems (Khanmigo, MathGPT.ai, MATHia, Squirrel AI, Embibe, Alakh AI), and drafting delivery milestones.

---

### Milestone 2 — Dataset Scope, Review & Mock App Iteration (`2026-10-29`)
*Source evidence:* `docs/milestone-2/Work_Contribution_Log.md`, `docs/milestone-2/Milestone2_Report.md`

- **Work Done:**
  - Finalised the **NCERT textbook scope** for the course pack: Classes 6–10 Mathematics and Science (10 books, 116 chapters initially; expanded to 130 chapters in M3/M4).
  - Audited the Milestone 2 report, `Milestone2_EDA.ipynb`, and prepared datasets against M2 requirements.
  - Flagged and drove fixes for hosted dataset links, sample records, contradictory scenario labels, answer-leaking hints, guardrail labels, references, and the M1 status table; completed final review corrections.
- **Likely AI-Assisted Parts:**
  - Early LLM-assisted mock-app iteration (`Pilot M3/mock-app` lineage).
  - Automated/AI-assisted cross-checking of dataset schemas, scenario label consistency, and M2 report compliance.

---

### Milestone 3 — NCERT Extraction, RAG Integration, Audits & Fine-Tuning (`2026-11-06` to `2026-11-19`)
*Logged in:* `ai-log/hariom kumar/2026-11-06-*` through `2026-11-19-*`

- **NCERT Extraction (`2026-11-06`):** Built PDF extraction and chunking pipelines for NCERT Classes 6–10 Maths and Science.
- **NCERT RAG Integration (`2026-11-13`):** Integrated pgvector semantic retrieval with FastAPI backend services and chapter/topic scoping.
- **Frontend Feature Audit (`2026-11-18`):** Audited React frontend against FastAPI backend using headless Chromium (`docs/frontend-audit.md`), identifying P1/P2 release blockers.
- **Guardrail Audit & Router (`2026-11-18`):** Evaluated input/output guardrails, answer-key filtering, and local message routing.
- **Qwen Fine-Tuning (`2026-11-19`):** Set up and documented Qwen Socratic fine-tuning runs and model hosting experiments.

---

### Milestone 4 — Benchmark Updates, Viva Prep & Retrieval Repair (`2026-11-20` to `2026-11-22`)
*Logged in:* `ai-log/hariom kumar/2026-11-20-*` through `2026-11-22-*`

- **Milestone Benchmark Update (`2026-11-20`):** Updated M4 report and slides with latest OCR/embedding benchmarks, Render/HF hosting architecture, and verified signature paths.
- **TA Viva Preparation (`2026-11-20`):** Generated end-to-end architecture diagrams and verified defense notes for RAG routing, guardrails, and evaluation metrics.
- **Milestone Review Minutes (`2026-11-21`):** Documented team review action items and scope alignment.
- **NCERT Retrieval Audit (`2026-11-22`):** Reconciled quarantined passages, fixed 5 affected headings, published release `3371af5f8052352316dad173`, and verified lookups with 90 passing backend tests.

---

### Milestone 5 — Prerequisite Graph, Supabase Audit & Cross-Schema Docs (`2026-11-23` to `2026-11-26`)
*Logged in:* `ai-log/hariom kumar/2026-11-23-*` through `2026-11-26-*`, `notes/hariom kumar/milestone-5/audit/REPORT.md`

- **Prerequisite Knowledge Graph (`2026-11-25` – `2026-11-26`, OpenAI Sol 6.2):**
  - Built `final_prerequisite_graph.ipynb` (supporting `view`, `reaudit`, `build` modes for NCERT or any custom course) and exported the offline interactive viewer `ncert-prerequisite-graph.html`.
  - Audited and published run `a0716faaa4d3…` with **840 concepts, 741 approved prerequisite links, and 0 cycles** across all 130 chapters.
- **Supabase DB Status & Cleanup Audit (`2026-11-26`, OpenAI Sol 6.2):**
  - Verified 7,221 passages across 130 chapters and 130 PDFs (confirming all 15 physical page gaps are non-textual cutout/grid pages).
  - Diffed and safely purged the superseded duplicate release (`9aea0ce2…`), keeping `3371af5f…` intact.
  - Verified 100% cross-schema linkage (`learning_graph` JSONB `evidence.source_id` → `ncert_research.passages.passage_id`: 7,595/7,595 node refs and 3,813/3,813 edge refs).
- **M5 Cross-Milestone Audit & Documentation (`2026-11-26`, Claude Opus 5.5):**
  - Audited team evals, models, and datasets across Milestones 3–5 and authored `notes/hariom kumar/milestone-5/audit/REPORT.md` and `docs/milestone-5/` deliverables.

---

### Milestone 6 — Final Documentation, Frontend Taste Audit & RAG Calibration (`2026-11-27` to `2026-12-10`)
*Logged in:* `ai-log/hariom kumar/2026-11-27-*` through `2026-12-10-m6-docs-frontend-taste-and-rag-tuning.md`

- **RAG Threshold & Top-K Research (`2026-11-29` – `2026-12-10`):**
  - Swept cosine similarity thresholds and topic margins across 170 queries (`docs/milestone-4/ncert-rag-calibration-2026-11-29.md`) and handed off production parameters to Sandeep: **top-k = 5 distinct topics**, **0.60** similarity floor (**0.675** high-confidence), **0.025** topic margin, **1–2 passages** (2,400-char context).
- **Frontend Taste Audit & Minor UI Polish (`2026-12-10`, Claude Opus 5.5):**
  - Audited the React frontend using the `design-taste-frontend` skill via Claude and applied minor visual hierarchy, contrast, and spacing improvements.
- **Milestone 6 Documentation (`2026-12-10`, Claude Opus 5.5):**
  - Prepared the complete Milestone 6 documentation package for team review, consolidating final architecture, RAG calibration, UI audit, and deployment verification.

---

## Summary Table

| Milestone | Core Deliverables | Primary AI Tools Used |
|---|---|---|
| **M1** | Technical architecture plan, initial LLM-powered prototype & mock app | LLM assistant (prototyping & architecture drafting) |
| **M2** | NCERT scope (Classes 6–10), dataset & label audit, M2 report review fixes | LLM assistant (data/report review & mock-app iteration) |
| **M3** | NCERT PDF extraction, pgvector RAG integration, frontend/guardrail audits, Qwen fine-tuning | AI coding agents (Codex / Claude) |
| **M4** | Benchmark updates, TA viva prep, retrieval heading fix & release `3371af5f…` | AI coding agents (Codex / GPT-6) |
| **M5** | Generic prerequisite graph notebook + HTML viewer, Supabase DB audit & cleanup, M5 audit report | OpenAI Sol 6.2 (notebook & DB audit), Claude Opus 5.5 (M5 audit & docs) |
| **M6** | M6 full documentation, `design-taste-frontend` UI audit & fixes, NCERT threshold/top-k research for Sandeep | Claude Opus 5.5 (M6 docs & taste audit), Codex (RAG calibration sweeps) |
