"""Tutor v2: one planner call (Gemini) decides the move, code checks it, our fine-tuned Qwen writes the reply.

v1 (services/tutor.py) is unchanged. v2 keeps its own state in session.pending["v2"] (state.py) and reuses the
v1 services for retrieval, prerequisites, the learner model, the controller and the guardrails.
"""
