import spaces  # must come before torch / transformers

import hmac
import os

import numpy as np
import gradio as gr
import plotly.graph_objects as go
import torch
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from transformers import AutoModel, AutoTokenizer

# Pinned to the revision the NCERT corpus was embedded with (backend/app/services/ncert.py).
MODEL_ID = "Qwen/Qwen3-Embedding-0.6B"
REVISION = "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3"
QUERY_PREFIX = "Instruct: Given a question, retrieve relevant passages that answer the question\nQuery: "
API_MAX_LENGTH = 2048      # same truncation as the backend's local encoder
API_MAX_CHARS = 20000
DEFAULT_TASK = "Given a web search query, retrieve relevant passages that answer the query"
DIMS = [32, 64, 128, 256, 512, 768, 1024]

tokenizer = AutoTokenizer.from_pretrained(MODEL_ID, revision=REVISION, padding_side="left")
model = AutoModel.from_pretrained(MODEL_ID, revision=REVISION, use_safetensors=True).eval()
model.config.use_cache = False
model.to("cuda")


@spaces.GPU(duration=30)
def _encode(texts: list[str], max_length: int = 8192) -> np.ndarray:
    """Last-token pooling + L2 normalisation, as in the Qwen3-Embedding model card."""
    out = []
    for i in range(0, len(texts), 16):
        inputs = tokenizer(texts[i:i + 16], padding=True, truncation=True, max_length=max_length,
                           return_tensors="pt").to("cuda")
        with torch.inference_mode():
            hidden = model(**inputs).last_hidden_state[:, -1].float()
            out.append(torch.nn.functional.normalize(hidden, dim=1).cpu().numpy())
    return np.concatenate(out)


def _vectors(texts: list[str], dim: int = 1024) -> np.ndarray:
    e = _encode(texts)
    if dim < e.shape[1]:  # Matryoshka truncation, then re-normalise
        e = e[:, :dim]
        e = e / np.linalg.norm(e, axis=1, keepdims=True)
    return e


def _instruct(task: str) -> str:
    return f"Instruct: {task.strip()}\nQuery: " if task and task.strip() else ""


def _lines(text: str) -> list[str]:
    return [t.strip() for t in (text or "").splitlines() if t.strip()]


def search(query: str, documents: str, task: str = DEFAULT_TASK, dim: int = 1024):
    """Rank documents (one per line) by cosine similarity to a query.

    Args:
        query: The search query.
        documents: Candidate documents, one per line.
        task: One-sentence task instruction prepended to the query (documents get no instruction).
        dim: Embedding size (Matryoshka truncation, 32-1024).
    """
    docs = _lines(documents)
    if not query or not query.strip() or not docs:
        raise gr.Error("Enter a query and at least one document.")
    e = _vectors([_instruct(task) + query.strip(), *docs], int(dim))
    scores = e[1:] @ e[0]
    order = np.argsort(-scores)
    return [[i + 1, round(float(scores[j]), 4), docs[j]] for i, j in enumerate(order)]


def similarity(sentences: str, dim: int = 1024):
    """Pairwise cosine-similarity heatmap for sentences (one per line).

    Args:
        sentences: Two or more sentences, one per line.
        dim: Embedding size (Matryoshka truncation, 32-1024).
    """
    texts = _lines(sentences)
    if len(texts) < 2:
        raise gr.Error("Enter at least two sentences.")
    e = _vectors(texts, int(dim))
    sim = e @ e.T
    labels = [t if len(t) <= 40 else t[:37] + "..." for t in texts]
    fig = go.Figure(
        go.Heatmap(
            z=sim, x=labels, y=labels, zmin=0, zmax=1, colorscale="Blues",
            text=np.round(sim, 2), texttemplate="%{text}",
            hovertext=[[f"{a}<br>{b}" for b in texts] for a in texts], hoverinfo="text+z",
        )
    )
    fig.update_layout(height=180 + 45 * len(texts), margin=dict(l=10, r=10, t=30, b=10),
                      yaxis=dict(autorange="reversed"))
    return fig


def embed(text: str, dim: int = 1024, as_query: bool = False, task: str = DEFAULT_TASK):
    """Return the normalized embedding vector for a text.

    Args:
        text: Input text.
        dim: Embedding size (Matryoshka truncation, 32-1024).
        as_query: If true, prepend the task instruction (use for queries, not documents).
        task: Task instruction used when as_query is true.
    """
    if not text or not text.strip():
        raise gr.Error("Enter some text.")
    prefix = _instruct(task) if as_query else ""
    v = _vectors([prefix + text.strip()], int(dim))[0]
    return {"dimension": len(v), "norm": round(float(np.linalg.norm(v)), 4),
            "embedding": [round(float(x), 6) for x in v]}


# ---------------------------------------------------------------------------
# REST API for the tutor backend: POST /embed  {"query": "..."}
# Header: Authorization: Bearer <EMBEDDING_API_KEY>  (Space secret)
# Returns {"model", "revision", "embedding"} -- 1024 floats, unit length,
# encoded with QUERY_PREFIX exactly like backend/app/services/ncert.py.
# ---------------------------------------------------------------------------
def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


async def embed_route(request: Request) -> JSONResponse:
    expected = os.getenv("EMBEDDING_API_KEY", "")
    if not expected:
        return _error(503, "EMBEDDING_API_KEY is not set on this Space.")
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth[:7].lower() == "bearer " else ""
    if not hmac.compare_digest(token.encode(), expected.encode()):
        return _error(401, "Invalid or missing API key.")
    try:
        body = await request.json()
    except Exception:
        return _error(400, "Body must be JSON.")
    query = body.get("query") if isinstance(body, dict) else None
    if not isinstance(query, str) or not query.strip():
        return _error(400, "Field 'query' must be a non-empty string.")
    if len(query) > API_MAX_CHARS:
        return _error(413, f"'query' is longer than {API_MAX_CHARS} characters.")
    vector = (await run_in_threadpool(_encode, [QUERY_PREFIX + query], API_MAX_LENGTH))[0]
    return JSONResponse({"model": MODEL_ID, "revision": REVISION, "embedding": vector.tolist()})


DOCS = """The capital of China is Beijing.
Gravity is a force that attracts two bodies towards each other. It gives weight to physical objects and is responsible for the movement of planets around the sun.
Photosynthesis lets plants turn sunlight, water and carbon dioxide into glucose and oxygen.
Paris is the capital and largest city of France.
北京是中华人民共和国的首都。
The Python programming language was created by Guido van Rossum."""

SENTENCES = """A man is playing a guitar.
Someone is strumming a musical instrument.
Un homme joue de la guitare.
The stock market fell sharply today.
Shares dropped steeply in trading.
一个男人在弹吉他。"""

with gr.Blocks(title="Qwen3-Embedding-0.6B") as demo:
    gr.Markdown(
        "# Qwen3-Embedding-0.6B\n"
        "Multilingual text embeddings from [Qwen/Qwen3-Embedding-0.6B]"
        "(https://huggingface.co/Qwen/Qwen3-Embedding-0.6B): 100+ languages, 32k context, "
        "vectors up to 1024 dims (truncatable down to 32). Queries take a one-line task instruction; "
        "documents don't."
    )
    dim = gr.Dropdown(DIMS, value=1024, label="Embedding dimension (Matryoshka)")

    with gr.Tab("Semantic search"):
        with gr.Row():
            with gr.Column():
                q_in = gr.Textbox(label="Query", value="What is the capital of China?")
                task_in = gr.Textbox(label="Task instruction (applied to the query)", value=DEFAULT_TASK)
                docs_in = gr.Textbox(label="Documents (one per line)", value=DOCS, lines=8)
                search_btn = gr.Button("Search", variant="primary")
            results = gr.Dataframe(headers=["Rank", "Score", "Document"],
                                   datatype=["number", "number", "str"], wrap=True, label="Ranked results")
        gr.Examples(
            [["What is the capital of China?"], ["Explain gravity"], ["Who made Python?"], ["How do plants make food?"]],
            inputs=[q_in],
        )
        search_btn.click(search, [q_in, docs_in, task_in, dim], results, api_name="search")

    with gr.Tab("Similarity matrix"):
        with gr.Row():
            with gr.Column(scale=1):
                sent_in = gr.Textbox(label="Sentences (one per line)", value=SENTENCES, lines=8)
                sim_btn = gr.Button("Compare", variant="primary")
            heat = gr.Plot(label="Cosine similarity")
        sim_btn.click(similarity, [sent_in, dim], heat, api_name="similarity")

    with gr.Tab("Raw embedding"):
        with gr.Row():
            with gr.Column():
                text_in = gr.Textbox(label="Text", value="Hello, world!", lines=3)
                as_query = gr.Checkbox(label="Encode as query (prepend task instruction)")
                task2 = gr.Textbox(label="Task instruction", value=DEFAULT_TASK)
                emb_btn = gr.Button("Embed", variant="primary")
            vec = gr.JSON(label="Embedding")
        emb_btn.click(embed, [text_in, dim, as_query, task2], vec, api_name="embed")

    demo.load(search, [q_in, docs_in, task_in, dim], results, api_visibility="private")

demo.queue().launch(
    mcp_server=True,
    app_kwargs={"routes": [Route("/embed", embed_route, methods=["POST"])]},
)
