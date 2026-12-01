---
title: Qwen3 Embedding 0.6B
emoji: 🧭
colorFrom: indigo
colorTo: purple
sdk: gradio
sdk_version: 6.32.0
app_file: app.py
short_description: Semantic search & similarity with Qwen3-Embedding-0.6B
python_version: "3.12"
startup_duration_timeout: 30m
models:
  - Qwen/Qwen3-Embedding-0.6B
---

Demo for [Qwen/Qwen3-Embedding-0.6B](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B):
semantic search with task instructions, a pairwise similarity heatmap, and raw embeddings with
Matryoshka dimension truncation. Also exposed as an MCP server.

## Backend API

`POST /embed` with header `Authorization: Bearer <key>` and body `{"query": "..."}` returns
`{"model", "revision", "embedding"}` (1024 floats, unit length). The model revision and query prefix match
`backend/app/services/ncert.py`, so the vectors match the NCERT corpus. Point `NCERT_EMBEDDING_URL` at the
Space URL and set `NCERT_EMBEDDING_API_KEY` to the same key.

Space settings (not stored in these files):

- Secret `EMBEDDING_API_KEY`: the bearer key. Without it `/embed` returns 503.
- Variable `GRADIO_SSR_MODE=false`: needed, otherwise `/embed` returns 405.
- Hardware: ZeroGPU (`zero-a10g`).

Deploy: `hf upload 21f1006125/qwen3-embedding-0.6b-demo backend/model_hosting/embedding-space --repo-type space --exclude "**/__pycache__/**"`
