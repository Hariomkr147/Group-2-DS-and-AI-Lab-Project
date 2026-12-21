import io
import time

from app.request_log import logged, service_name
from app.services import trace


class _SlowBody(io.BytesIO):
    status = 200

    def read(self, *args):
        time.sleep(0.05)                       # the body arrives after the headers, as a Gradio result does
        return super().read(*args)


def test_outbound_calls_are_timed_per_turn_including_the_body():
    steps = []
    with trace.collect(steps.append):
        trace.emit("received", "Message received")
        with logged(lambda request, timeout=None: _SlowBody(b"{}"))("https://x.hf.space/gradio_api/call/predict/abc") as r:
            r.read()
        trace.emit("reply", "Reply ready")
        latency = trace.latency()
    (call,) = latency["calls"]
    assert call["service"] == "Qwen (reply)" and call["status"] == 200 and call["ms"] >= 50
    assert latency["external_ms"] == call["ms"] <= latency["total_ms"]
    assert steps[0]["ms"] <= steps[1]["ms"]
    assert trace.latency() is None                 # nothing is recorded outside a turn


def test_service_names_say_which_model_was_called():
    assert service_name("POST", "https://x.hf.space/gradio_api/call/predict_grounded") == "Qwen (send)"
    assert service_name("POST", "https://tunnel.example/predict") == "Qwen"
    assert service_name("POST", "https://emb.example/embed") == "NCERT embedder"
    assert service_name("POST", "https://generativelanguage.googleapis.com/v1beta/models/x") == "Gemini"
