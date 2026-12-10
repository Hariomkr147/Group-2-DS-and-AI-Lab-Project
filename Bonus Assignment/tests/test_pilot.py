"""Integration checks against a local PostgreSQL + pgvector database."""
import json
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from google.genai.errors import ClientError, ServerError
import numpy as np
import pymupdf
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pptx import Presentation
from pptx.enum.shapes import MSO_AUTO_SHAPE_TYPE
from pptx.util import Inches

from benchmark.writer_probe import generate_row, prepare_case
from tutor.api import create_app, mastery_step
from tutor.answers import COMBINED_GUARD_VERSION, GUARD, CombinedVerdict, Decision, Draft, Paragraph, Verdict, generate, result
from tutor.essays import CriterionNote, EssayDraft
from tutor.gemini_usage import DailyLimitReached, GeminiBackoff, automatic_retry_time, check_cooldown, quota_key, record_rate_limit, record_usage, reserve_call
from tutor.importer import PARSER_KEY, process, run_once
from tutor.kt_export import export_events
from tutor.preload import preload, source_manifest
from tutor.reindex import reindex
from tutor.practice import recommend
from tutor.retrieval import DIM, INDEX_KEY, index_for, search
from tutor.seed import key
from tutor.storage import digest, pool, start, transaction


class Pilot(unittest.TestCase):
    def test_new_and_previous_chats_are_persisted_and_private(self):
        test_pool = ConnectionPool(pool.conninfo, kwargs=pool.kwargs, min_size=1, open=False)
        with (patch("tutor.storage.pool", test_pool), patch("tutor.api.pool", test_pool), TestClient(create_app()) as client):
            token, other = [client.post("/v1/learners").raise_for_status().json()["token"] for _ in range(2)]
            mine = {"Authorization": "Bearer " + token}
            theirs = {"Authorization": "Bearer " + other}
            pack, edition = uuid4(), uuid4()
            with transaction() as db:
                learner = db.execute("SELECT id FROM learners WHERE token_hash=%s", (digest(token.encode()),)).fetchone()["id"]
                db.execute("INSERT INTO packs(id,owner,title,public) VALUES (%s,%s,'Chat fixture',true)", (pack, learner))
                db.execute("INSERT INTO versions(id,pack,edition,language,outline,index_key) VALUES (%s,%s,'First','English','[]',%s)",
                           (edition, pack, INDEX_KEY))
                db.execute("UPDATE packs SET active=%s WHERE id=%s", (edition, pack))
            def make_chat(headers, **settings):
                return client.post("/v1/sessions", headers=headers, json={"pack": str(pack), **settings}).raise_for_status().json()["id"]

            first = make_chat(mine)
            with transaction() as db:
                db.execute("INSERT INTO messages(session,request,question,result) VALUES (%s,%s,%s,%s)",
                           (first, uuid4(), "First question\nwith a new line", Jsonb(result("answered", "Saved reply"))))
            second = make_chat(mine)
            other_chat = make_chat(theirs)
            self.assertNotEqual(first, second)
            self.assertEqual(make_chat(mine, resume=True), second)
            history = f"/v1/packs/{pack}/chats"
            mine_rows = client.get(history, headers=mine).raise_for_status().json()
            self.assertEqual([(row["id"], row["title"]) for row in mine_rows["chats"]],
                             [(second, None), (first, "First question with a new line")])
            self.assertFalse(mine_rows["has_more"])
            self.assertEqual([row["id"] for row in client.get(history, headers=theirs).json()["chats"]], [other_chat])
            self.assertEqual(client.get(f"/v1/sessions/{first}", headers=theirs).status_code, 404)
            self.assertEqual(client.get(f"/v1/sessions/{first}", headers=mine).json()["messages"][0]["result"]["text"], "Saved reply")
            self.assertEqual(client.get(history + "?offset=1", headers=mine).json()["chats"][0]["id"], first)

    def test_preload_keeps_active_edition_when_a_reading_has_no_text(self):
        test_pool = ConnectionPool(pool.conninfo, kwargs=pool.kwargs, min_size=1, open=False)
        title = f"Preload extraction test {uuid4()}"
        with TemporaryDirectory() as directory:
            root = Path(directory)
            originals = root / "originals"
            outline, notes, empty = (root / name for name in ("outline.md", "notes.md", "empty.md"))
            outline.write_text("# Water Cycle", encoding="utf-8")
            notes.write_text("## Lakes\nWater water water water water in lakes is on Earth.\n"
                             "## Water Cycle\nWater evaporates, condenses, and returns as precipitation.", encoding="utf-8")
            empty.write_text(" \n", encoding="utf-8")
            with (
                patch("tutor.storage.pool", test_pool), patch("tutor.storage.ROOT", originals),
                patch("tutor.importer.ROOT", originals),
                patch("tutor.importer.embed", side_effect=lambda rows: np.tile(np.eye(1, DIM, dtype=np.float32), (len(rows), 1))),
            ):
                start()
                try:
                    first = source_manifest(outline, [notes])
                    preload(title, "Initial", "English", first)
                    preload(title, "Initial", "English", first)
                    with self.assertRaisesRegex(ValueError, "No searchable text in these readings: empty\\.md"):
                        preload(title, "Incomplete", "English", source_manifest(outline, [notes, empty]))
                    with transaction() as db:
                        public = db.execute("SELECT active FROM packs WHERE id=%s", (key(title),)).fetchone()
                        self.assertEqual(public["active"], key(f"{title}:preloaded:Initial"))
                        editions = db.execute("""
                            SELECT v.edition,i.status FROM versions v JOIN imports i ON v.id=i.version
                            WHERE v.pack=%s ORDER BY v.edition
                        """, (key(title),)).fetchall()
                    self.assertEqual(editions, [{"edition": "Incomplete", "status": "review"},
                                                {"edition": "Initial", "status": "published"}])
                    matches = [row for row in search(public["active"], "Water cycle", use_dense=False) if row["scope"] == "reading"]
                    self.assertEqual(matches[0]["locator"], "Water Cycle")
                finally:
                    test_pool.close()

    def test_learner_api_does_not_register_upload_routes(self):
        test_pool = ConnectionPool(pool.conninfo, kwargs=pool.kwargs, min_size=1, open=False)
        with (
            patch("tutor.storage.pool", test_pool), patch("tutor.api.pool", test_pool),
            patch.dict(os.environ, {"TUTOR_ENABLE_EDITOR": "0"}), TestClient(create_app()) as client,
        ):
            api = client.get("/openapi.json").raise_for_status().json()["paths"]
            self.assertEqual(set(api["/v1/packs"]), {"get"})
            self.assertNotIn("/v1/packs/{pack}/imports", api)
            self.assertNotIn("/v1/packs/{pack}/publish", api)
            self.assertTrue(all(not path.startswith("/v1/jobs/") for path in api))
            self.assertEqual(client.post("/v1/packs", json={"title": "Blocked editor"}).status_code, 405)
            self.assertEqual(client.post(f"/v1/packs/{uuid4()}/imports", content=b"malformed multipart",
                                         headers={"Content-Type": "multipart/form-data"}).status_code, 404)

    def test_automatic_retry_spreads_turns_and_keeps_the_provider_deadline(self):
        earliest = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)
        first = UUID(int=0)
        second = UUID(int=4999)
        self.assertEqual(automatic_retry_time(earliest, first), earliest + timedelta(milliseconds=150))
        self.assertEqual(automatic_retry_time(earliest, second), earliest + timedelta(milliseconds=5149))
        failed = earliest - timedelta(seconds=1)
        self.assertEqual(automatic_retry_time(earliest, first, failed), earliest + timedelta(seconds=7.15))
        failed = earliest - timedelta(seconds=20)
        self.assertEqual(automatic_retry_time(earliest, first, failed), earliest + timedelta(milliseconds=150))

    def test_recover_a_missing_pdf_page_before_publication(self):
        text = "Photosynthesis converts light energy into chemical energy."
        existing = "Chlorophyll absorbs light in photosynthetic organisms."
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            page.draw_rect(pymupdf.Rect(40, 40, 160, 160), fill=(0.8, 0.8, 0.8))
            pdf.new_page().insert_text((50, 50), existing)
            content = pdf.tobytes()
        token = uuid4().hex

        def embed_fixture(rows, **_options):
            return np.tile(np.eye(1, DIM, dtype=np.float32), (len(rows), 1))

        test_pool = ConnectionPool(pool.conninfo, kwargs=pool.kwargs, min_size=1, max_size=4, open=False)
        with (
            patch("tutor.storage.pool", test_pool), patch("tutor.api.pool", test_pool),
            patch.dict(os.environ, {"TUTOR_ENABLE_EDITOR": "1", "TUTOR_EDITOR_TOKEN": token, "TESSDATA_PREFIX": "unavailable"}),
            TestClient(create_app()) as client,
        ):
            headers, other = [
                {"Authorization": "Bearer " + client.post("/v1/learners").json()["token"], "X-Editor-Token": token}
                for _ in range(2)
            ]
            pack = client.post("/v1/packs", headers=headers, json={"title": "Scanned syllabus recovery"}).json()["id"]
            accepted = client.post(f"/v1/packs/{pack}/imports", headers=headers, data={"metadata": json.dumps({
                "edition": "Review", "language": "English", "sources": [
                    {"title": "Outline", "scope": "outline"}, {"title": "Notes", "scope": "reading"},
                ],
            })}, files=[("files", ("outline.md", b"# Photosynthesis")), ("files", ("notes.pdf", content))]).json()
            job = f"/v1/jobs/{accepted['id']}"
            with transaction() as db:
                db.execute("UPDATE versions SET index_key='previous-provider' WHERE id=%s", (accepted["version"],))
                stale = db.execute("""
                    UPDATE imports SET status='running',attempts=1,lease=now()-interval '1 second'
                    WHERE id=%s RETURNING *
                """, (accepted["id"],)).fetchone()
            self.assertEqual(client.get(job, headers=headers).json()["retry_reason"], "interrupted")
            self.assertEqual(client.post(job + "/retry", headers=other).status_code, 404)
            self.assertEqual(client.post(job + "/retry", headers=headers).json(), accepted)
            self.assertEqual(client.post(job + "/retry", headers=headers).json(), accepted)

            def fail_after_old_worker_finishes(current):
                self.assertEqual(current["attempts"], stale["attempts"])
                process(stale)
                self.assertFalse(client.get(job, headers=headers).json()["sources"])
                raise RuntimeError("Hosted provider is temporarily unavailable")

            with patch("tutor.importer.embed", side_effect=embed_fixture), patch.object(
                pymupdf.Page, "get_textpage_ocr", side_effect=RuntimeError("Language data missing")
            ):
                with patch("tutor.importer.process", side_effect=fail_after_old_worker_finishes):
                    self.assertTrue(run_once([accepted["version"]]))
                scheduled = client.get(job, headers=headers).json()
                self.assertEqual(scheduled["status"], "queued")
                self.assertIsNotNone(scheduled["retry_at"])
                self.assertFalse(run_once([accepted["version"]]))
                with transaction() as db:
                    db.execute("UPDATE imports SET retry_at=now() WHERE id=%s", (accepted["id"],))
                self.assertTrue(run_once([accepted["version"]]))
            details = client.get(job, headers=headers).json()
            self.assertEqual(details["status"], "review")
            self.assertEqual(client.post(job + "/retry", headers=headers).status_code, 409)
            self.assertIn("Page 1: OCR failed", details["notes"][0])
            source = next(s for s in details["sources"] if s["scope"] == "reading")
            self.assertEqual(source["missing_pages"], [1])
            passages = f"{job}/passages?source={source['id']}"
            original = f"{job}/sources/{source['id']}/original"
            edit = f"{job}/sources/{source['id']}/text"
            initial = client.get(passages, headers=headers).json()["passages"][0]
            self.assertEqual(initial["locator"], "Page 2")
            self.assertEqual(client.get(original, headers=headers).content, content)
            self.assertEqual(client.get(original, headers=other).status_code, 404)
            recovery = {"page": 1, "body": text}
            self.assertEqual(client.put(edit, headers=other, json=recovery).status_code, 404)
            with patch("tutor.api.embed", side_effect=OSError("Index unavailable")):
                self.assertEqual(client.put(edit, headers=headers, json=recovery).status_code, 503)
            with patch("tutor.api.embed", side_effect=embed_fixture):
                self.assertEqual(client.put(edit, headers=headers, json=recovery).status_code, 204)
                self.assertEqual(client.put(edit, headers=headers, json=recovery).status_code, 409)
                correction = {"passage": initial["id"], "revision": initial["revision"], "body": existing + " It reflects green light."}
                self.assertEqual(client.put(edit, headers=headers, json=correction).status_code, 204)
                self.assertEqual(client.put(edit, headers=headers, json=correction).status_code, 409)
            updated = client.get(job, headers=headers).json()
            reading = next(s for s in updated["sources"] if s["scope"] == "reading")
            self.assertEqual(reading["missing_pages"], [])
            self.assertEqual(reading["passages"], 2)
            recovered = client.get(passages, headers=headers).raise_for_status().json()["passages"][0]
            self.assertEqual(recovered["locator"], "Page 1")
            proposed = [*updated["outline"], {"id": "reviewed-skill", "title": "Energy conversion in plants"}]
            new_links = {"review_revision": updated["review_revision"], "outline": proposed,
                         "passage": recovered["id"], "topic_ids": ["reviewed-skill"]}
            baseline = client.post(job + "/coverage", headers=headers, json=proposed).raise_for_status().json()
            self.assertEqual(baseline["reviewed-skill"], 0)
            self.assertEqual(client.put(job + "/review", headers=other, json=new_links).status_code, 404)
            self.assertEqual(client.put(job + "/review", headers=headers,
                                        json={**new_links, "topic_ids": ["outside-edition"]}).status_code, 422)
            saved = client.put(job + "/review", headers=headers, json=new_links).raise_for_status().json()
            self.assertEqual(client.put(job + "/review", headers=headers, json=new_links).status_code, 409)
            draft = client.get(job, headers=headers).raise_for_status().json()
            self.assertEqual(draft["outline"][-1]["id"], "reviewed-skill")
            self.assertEqual(client.get(passages, headers=headers).json()["passages"][0]["reviewed_topics"], ["reviewed-skill"])
            coverage = client.post(job + "/coverage", headers=headers, json=proposed).raise_for_status().json()
            self.assertEqual(coverage["reviewed-skill"], 1)
            self.assertEqual(coverage["topic-1"], baseline["topic-1"] - 1)
            publish_path = f"/v1/packs/{pack}/publish"
            self.assertEqual(client.post(publish_path, headers=headers, json={
                "version": accepted["version"], "review_revision": updated["review_revision"],
            }).status_code, 409)
            response = client.post(publish_path, headers=headers, json={"version": accepted["version"], **saved})
            self.assertEqual(response.status_code, 200, response.text)
            session = client.post("/v1/sessions", headers=headers, json={"pack": pack}).raise_for_status().json()
            self.assertEqual(client.get("/v1/sessions/" + session["id"], headers=headers).json()["coverage"]["reviewed-skill"], 1)
            self.assertEqual(client.put(edit, headers=headers, json=correction).status_code, 409)
            hits = search(accepted["version"], "chemical energy", use_dense=False)
            self.assertEqual(hits[0]["body"], text)
            citation = client.get(f"/v1/citations/{hits[0]['id']}", headers=headers).json()
            self.assertEqual(citation["locator"], "Page 1")
            self.assertEqual(citation["body"], text)
            with transaction() as db:
                db.execute("UPDATE sources SET expires='2022-12-31' WHERE id=%s", (source["id"],))
            with patch("tutor.retrieval.embed", side_effect=embed_fixture):
                history = search(accepted["version"], "chemical energy", as_of=date(2022, 1, 1))
                current = search(accepted["version"], "chemical energy", as_of=date(2026, 1, 1))
            self.assertEqual(history[0]["body"], text)
            self.assertFalse(any(row["scope"] == "reading" for row in current))
            self.assertEqual(client.get(f"/v1/citations/{hits[0]['id']}", headers=headers).json()["expires"], "2022-12-31")

    def test_recover_a_diagram_only_slide_before_publication(self):
        deck = Presentation()
        for text in ("Introduction", None, "Conclusion"):
            slide = deck.slides.add_slide(deck.slide_layouts[5] if text else deck.slide_layouts[6])
            if text:
                slide.shapes.title.text = text
            else:
                slide.shapes.add_shape(MSO_AUTO_SHAPE_TYPE.RECTANGLE, Inches(1), Inches(1), Inches(2), Inches(1))
        office = BytesIO()
        deck.save(office)
        content = office.getvalue()
        token = uuid4().hex
        test_pool = ConnectionPool(pool.conninfo, kwargs=pool.kwargs, min_size=1, open=False)
        with (
            patch("tutor.storage.pool", test_pool), patch("tutor.api.pool", test_pool),
            patch.dict(os.environ, {"TUTOR_ENABLE_EDITOR": "1", "TUTOR_EDITOR_TOKEN": token}), TestClient(create_app()) as client,
        ):
            owner, outsider = [
                {"Authorization": "Bearer " + client.post("/v1/learners").json()["token"], "X-Editor-Token": token}
                for _ in range(2)
            ]
            pack = client.post("/v1/packs", headers=owner, json={"title": "PowerPoint recovery fixture"}).raise_for_status().json()["id"]
            package = {"edition": "Review", "language": "English", "sources": [
                {"title": "Syllabus", "scope": "outline"}, {"title": "Slides", "scope": "reading"},
            ]}
            def upload():
                return client.post(f"/v1/packs/{pack}/imports", headers=owner, data={"metadata": json.dumps(package)},
                                   files=[("files", ("outline.md", b"# Diagram")), ("files", ("reading.pptx", content))]
                                   ).raise_for_status().json()

            job = upload()
            self.assertEqual(upload()["id"], job["id"])

            def vectors(texts):
                return np.tile(np.eye(1, DIM, dtype=np.float32), (len(texts), 1))

            with patch("tutor.importer.embed", side_effect=vectors):
                self.assertTrue(run_once([job["version"]]))
            url = f"/v1/jobs/{job['id']}"
            draft = client.get(url, headers=owner).raise_for_status().json()
            reading = next(source for source in draft["sources"] if source["scope"] == "reading")
            self.assertEqual(reading["missing_pages"], [2])
            source_url = url + "/sources/" + reading["id"]
            recovered = {"page": 2, "body": "Diagram: the rectangle's area is its width times its height."}
            with patch("tutor.api.embed", side_effect=vectors):
                self.assertEqual(client.put(source_url + "/text", headers=outsider, json=recovered).status_code, 404)
                self.assertEqual(client.put(source_url + "/text", headers=owner, json=recovered).status_code, 204)
                self.assertEqual(client.put(source_url + "/text", headers=owner, json=recovered).status_code, 409)
            reviewed = client.get(url, headers=owner).raise_for_status().json()
            self.assertEqual(next(source for source in reviewed["sources"] if source["id"] == reading["id"])["missing_pages"], [])
            passages = client.get(url + "/passages", params={"source": reading["id"]}, headers=owner).raise_for_status().json()["passages"]
            self.assertEqual([row["locator"] for row in passages], ["Slide 1", "Slide 2", "Slide 3"])
            self.assertEqual(passages[1]["body"], recovered["body"])
            client.post(f"/v1/packs/{pack}/publish", headers=owner, json={"version": job["version"],
                        "review_revision": reviewed["review_revision"]}).raise_for_status()
            citation = "/v1/citations/" + passages[1]["id"]
            self.assertEqual(client.get(citation, headers=owner).json()["locator"], "Slide 2")
            self.assertEqual(client.get(citation + "/original", headers=owner).content, content)
            self.assertEqual(client.get(citation + "/original", headers=outsider).status_code, 404)
            self.assertEqual(client.put(source_url + "/text", headers=owner, json=recovered).status_code, 409)
            with transaction() as db:
                db.execute("UPDATE versions SET parser_key=%s WHERE id=%s", (PARSER_KEY, job["version"]))
            self.assertNotEqual(upload()["version"], job["version"])
            self.assertEqual(client.get(citation + "/original", headers=owner).content, content)

    def test_pack_publish_citations_and_practice(self):
        text = "The visible light spectrum contains wavelengths that the human eye can detect."
        cited_hint = "Which part of the spectrum does the reading ask you to consider?"
        token = uuid4().hex
        def fixture_embeddings(texts, **kwargs):
            return np.tile(np.eye(1, DIM, dtype=np.float32), (len(texts), 1))

        with (
            patch("tutor.importer.embed", side_effect=fixture_embeddings),
            patch("tutor.retrieval.embed", side_effect=fixture_embeddings),
            patch.dict(os.environ, {"TUTOR_ENABLE_EDITOR": "1", "TUTOR_EDITOR_TOKEN": token, "GEMINI_API_KEY": "mocked"}),
            TestClient(create_app()) as client,
        ):
            login = client.post("/v1/learners").json()["token"]
            outsider = client.post("/v1/learners").json()["token"]
            headers = {"Authorization": f"Bearer {login}", "X-Editor-Token": token}
            other = {"Authorization": f"Bearer {outsider}", "X-Editor-Token": token}
            pack = client.post("/v1/packs", headers=headers, json={"title": "Optics integration fixture"}).json()["id"]
            pack_path = f"/v1/packs/{pack}"
            form = {"metadata": json.dumps({"edition": "Integration", "language": "English", "sources": [
                {"title": "Outline", "scope": "outline"}, {"title": "Notes", "scope": "reading"},
            ]})}
            files = [("files", ("outline.md", b"# Visible light")), ("files", ("notes.md", text.encode()))]
            job = client.post(pack_path + "/imports", headers=headers, data=form, files=files).json()
            repeat = client.post(pack_path + "/imports", headers=headers, data=form, files=files).json()
            self.assertEqual(job["id"], repeat["id"])
            for _ in range(50):
                review = client.get("/v1/jobs/" + job["id"], headers=headers)
                if review.json()["status"] not in {"queued", "running"}:
                    break
                if not run_once():
                    time.sleep(0.2)
            self.assertEqual(review.json()["status"], "review", review.text)
            self.assertEqual(client.get("/v1/jobs/" + job["id"], headers=other).status_code, 404)
            published = client.post(pack_path + "/publish", headers=headers, json={
                "version": job["version"],
                "items": [{"skill": "topic-1", "prompt": f"Item {i}. What can the human eye detect?",
                           "choices": ["Visible light", "All electromagnetic waves"], "answer": 0,
                           "hint": "Consider the part of the spectrum you can see.",
                           "explanation": "Visible light is the detectable part."} for i in range(2)] + [{
                               "skill": "topic-1", "prompt": "What fraction is 50%?",
                               "numeric": {"value": "1/2", "absolute_tolerance": "0.001"},
                               "hint": "A percent is a number divided by one hundred.",
                               "explanation": "Fifty divided by one hundred is one half."
                           }, {
                               "skill": "topic-1", "prompt": "Explain visible light in one sentence.",
                               "rubric": [{"title": "Observable range", "standard": "Connect visible light to detection by the eye.",
                                           "source_title": "Notes", "locator": "Section 1"}],
                               "hint": "Think about what a human eye can detect.",
                               "explanation": text,
                           }],
            })
            self.assertEqual(published.status_code, 200, published.text)
            edition = {"id": job["version"], "index_key": INDEX_KEY}
            with transaction() as db:
                passage_id = db.execute("""
                    SELECT p.id FROM passages p JOIN sources s ON s.id=p.source
                    WHERE s.version=%s AND s.scope='reading'
                """, (job["version"],)).fetchone()["id"]
                packet = prepare_case(db, {"id": "fixed-case", "pack": "Optics integration fixture", "slice": "direct",
                                          "version": job["version"], "case_reviewer": "test reviewer",
                                          "fixed_passage_ids": [str(passage_id)], "question": "What is visible light?"},
                                      date(2026, 11, 30))
            writing_inputs = []

            def fixed_echo(schema, _model, _system, inputs):
                if schema is Draft:
                    writing_inputs.append(inputs)
                    return Draft(paragraphs=[Paragraph(text=cited_hint, passage_ids=[str(passage_id)])])
                self.assertIs(schema, Verdict)
                return Verdict(supported=True, reason="Checked against the selected reading.")

            with patch("tutor.answers.generate", side_effect=fixed_echo):
                left = generate_row(*packet, "writer-one")
                right = generate_row(*packet, "writer-two")
            self.assertEqual(writing_inputs[0], writing_inputs[1])
            self.assertEqual([left["status"], right["status"]], ["answered", "answered"])
            self.assertEqual(left["citations"], right["citations"])
            alternate_key = "test-encoder@test:2:v1"
            def test_vectors(texts, **_options):
                return np.array([[1, 0] if text != "# Visible light" else [0, 1] for text in texts])

            with patch("tutor.reindex.INDEX_KEY", alternate_key), patch("tutor.retrieval.INDEX_KEY", alternate_key), \
                 patch("tutor.reindex.embed", side_effect=test_vectors), patch("tutor.retrieval.embed", side_effect=test_vectors):
                self.assertIsNone(index_for(edition))
                self.assertEqual(reindex(edition["id"]), 2)
                self.assertEqual(reindex(edition["id"]), 0)
                self.assertEqual(index_for(edition), "alternate")
                hits = search(edition["id"], "luminous stimuli", alternate=True)
                self.assertEqual(hits[0]["body"], text)
                self.assertFalse(hits[0]["lexical_hit"])
                self.assertAlmostEqual(hits[0]["distance"], 0)
            self.assertEqual(index_for(edition), "base")
            session = client.post("/v1/sessions", headers=headers, json={"pack": pack}).json()["id"]
            path = f"/v1/sessions/{session}"
            self.assertEqual(client.post("/v1/sessions", headers=other, json={"pack": pack}).status_code, 404)
            self.assertEqual(client.get(path, headers=other).status_code, 404)
            all_items = client.get(path, headers=headers).json()["items"]
            offered = client.get(path, headers=headers).json()["diagnostic"]
            self.assertEqual(offered["status"], "offered")
            self.assertEqual(len(offered["item_ids"]), 1)
            started = client.post(path + "/diagnostic", headers=headers, json={"action": "start"}).raise_for_status().json()
            self.assertEqual(started, {"status": "active", "item_ids": offered["item_ids"]})
            second_session = client.post("/v1/sessions", headers=headers, json={"pack": pack}).raise_for_status().json()
            self.assertEqual(client.get("/v1/sessions/" + second_session["id"], headers=headers).json()["diagnostic"], started)
            items = [row for row in all_items if not row["numeric"] and not row["essay"]]
            numeric = next(row for row in all_items if row["numeric"])
            essay = next(row for row in all_items if row["essay"])
            self.assertIsNone(essay["saved_essay"])
            self.assertNotIn("essay_rubric", essay)
            self.assertNotIn("numeric_key", numeric)
            self.assertNotIn("answer", items[0])
            self.assertNotIn("explanation", items[0])
            self.assertEqual(client.post(path + "/messages", headers=headers, json={
                "request": str(uuid4()), "text": "Explain the worked answer", "mode": "review", "item": numeric["id"],
            }).status_code, 404)
            outsider_catalog = {entry["id"] for entry in client.get("/v1/packs", headers=other).json() if entry["active"]}

            def model(schema, model_id, system, inputs):
                if schema is Decision:
                    if "recipe" in inputs["question"]:
                        self.assertLessEqual({entry["id"] for entry in inputs["available_packs"]}, outsider_catalog)
                        return Decision(scope="unrelated", coverage="missing", intent="explain",
                                        topics=[], passage_ids=[], query="", suggested_pack=str(uuid4()))
                    if inputs["question"] == "What does the prompt mean?" and inputs["mode"] == "practice":
                        self.assertTrue(inputs["practice_item"])
                        return Decision(scope="ambiguous", coverage="missing", intent="practice_help",
                                        topics=[], passage_ids=[], query="")
                    evidence = next(row for row in inputs["evidence"] if row["kind"] == "reading")
                    return Decision(scope="direct", coverage="sufficient", intent="explain",
                                    topics=["topic-1"], passage_ids=[evidence["id"]], query="")
                if schema is Draft:
                    return Draft(paragraphs=[Paragraph(text=cited_hint, passage_ids=[inputs["evidence"][0]["id"]])])
                return Verdict(supported=True, reason="The evidence supports the explanation.")

            with patch("tutor.answers.generate", side_effect=model):
                def ask(question, **fields):
                    return client.post(path + "/messages", headers=headers, json={
                        "request": str(uuid4()), "text": question, **fields,
                    }).json()

                checked_request = str(uuid4())
                response = ask("Explain visible light.", request=checked_request)
                self.assertEqual(response["status"], "answered")
                stages = client.get(f"{path}/messages/{checked_request}/progress", headers=headers)
                self.assertEqual(stages.headers["content-type"].split(";")[0], "text/event-stream")
                self.assertEqual(stages.text, "data: retrieve\n\ndata: classify\n\ndata: generate\n\ndata: verify\n\n")
                self.assertEqual([row["stage"] for row in response["trace"]["stages"]],
                                 ["retrieve", "classify", "generate", "verify"])
                cite = "/v1/citations/" + response["citations"][0]["id"]
                self.assertEqual(client.get(cite, headers=headers).json()["body"], text)
                self.assertEqual(client.get(cite, headers=other).status_code, 404)
                self.assertEqual(client.get(cite + "/original", headers=headers).text, text)
                turn = client.get(path, headers=headers).json()["messages"][0]["request"]
                feedback = path + "/messages/" + turn + "/feedback"
                self.assertEqual(client.put(feedback, headers=other, json={"reason": "citation"}).status_code, 404)
                self.assertEqual(client.put(feedback, headers=headers, json={
                    "reason": "citation", "detail": "Please check the cited section.",
                }).status_code, 200)
                self.assertEqual(client.get(pack_path + "/feedback", headers=headers).json()[0]["reason"], "citation")
                unrelated = ask("Give me a recipe.")
                self.assertEqual(unrelated["status"], "off_topic")
                self.assertIn("Optics integration fixture", unrelated["text"])
                self.assertNotIn("switch_pack", unrelated)
                self.assertEqual(ask("Give me a recipe.", mode="practice", item=items[1]["id"])["status"], "off_topic")
                self.assertFalse(next(row for row in client.get(path, headers=headers).json()["items"]
                                      if row["id"] == items[1]["id"])["assisted"])
                hint = ask("What does the prompt mean?", mode="practice", item=items[0]["id"])
                self.assertEqual(hint["status"], "reviewed_hint")
                self.assertEqual(hint["text"], "Consider the part of the spectrum you can see.")
                self.assertEqual(hint["trace"]["original_status"], "clarify")
                self.assertNotIn("retry_token", hint)
                self.assertEqual(ask("Give me a recipe.", mode="practice", item=items[0]["id"])["status"], "off_topic")
                self.assertEqual(client.get("/v1/me/progress", headers=headers).json(), [])

            failed_id = str(uuid4())
            failed_path = f"{path}/messages/{failed_id}"
            refused = ClientError(429, {"error": {"message": "Rate limited", "status": "RESOURCE_EXHAUSTED"}})
            with patch("tutor.answers.generate", side_effect=refused):
                failed = client.post(path + "/messages", headers=headers, json={
                    "request": failed_id, "text": "Explain visible light.", "topic": "topic-1",
                }).raise_for_status().json()
            self.assertEqual(failed["status"], "model_unavailable")
            self.assertEqual([entry["title"] for entry in failed["citations"]], ["Notes"])
            retry_token = {"token": failed["retry_token"]}
            self.assertEqual(client.post(failed_path + "/retry", headers=other, json=retry_token).status_code, 404)

            retry_entered, retry_release = Event(), Event()

            def recovering_model(schema, model_id, system, inputs):
                if schema is Decision:
                    self.assertEqual(inputs["selected_topic"], "Visible light")
                    retry_entered.set()
                    if not retry_release.wait(5):
                        raise RuntimeError("Integration test did not release retry generation.")
                return model(schema, model_id, system, inputs)

            with patch("tutor.answers.generate", side_effect=recovering_model) as generator, ThreadPoolExecutor() as executor:
                retry = executor.submit(client.post, failed_path + "/retry", headers=headers, json=retry_token)
                try:
                    self.assertTrue(retry_entered.wait(5))
                    self.assertEqual(client.get(failed_path, headers=headers).status_code, 202)
                    self.assertEqual(client.post(failed_path + "/retry", headers=headers, json=retry_token).status_code, 202)
                finally:
                    retry_release.set()
                recovered = retry.result(timeout=5).raise_for_status().json()
                self.assertEqual(recovered["status"], "answered")
                self.assertNotIn("retry_token", recovered)
                self.assertEqual(client.post(failed_path + "/retry", headers=headers, json=retry_token).json(), recovered)
                self.assertEqual(generator.call_count, 3)
            turns = client.get(path, headers=headers).json()["messages"]
            self.assertEqual([turn["result"]["status"] for turn in turns if turn["request"] == failed_id], ["answered"])
            events = client.get(failed_path + "/progress", params={"after": retry_token["token"]}, headers=headers)
            self.assertEqual(events.text, "data: retrieve\n\ndata: classify\n\ndata: generate\n\ndata: verify\n\n")

            older_id = str(uuid4())
            older_path = f"{path}/messages/{older_id}"
            older = {"status": "unverified", "text": "Old verification failed.", "paragraphs": [], "citations": [],
                     "models": {"prompt": "older-tutor-release"}}
            with patch("tutor.api.answer", return_value=older):
                client.post(path + "/messages", headers=headers, json={"request": older_id, "text": "Explain visible light."}).raise_for_status()
            previous = next(turn for turn in client.get(path, headers=headers).json()["messages"] if turn["request"] == older_id)
            self.assertTrue(previous["result"]["recheck_available"])
            recheck = {"token": previous["result"]["retry_token"]}
            self.assertEqual(client.post(older_path + "/retry", headers=other, json=recheck).status_code, 404)
            with patch("tutor.answers.generate", side_effect=model) as generator:
                spoofed = client.post(older_path + "/retry", headers=headers, json={"token": str(uuid4())}).json()
                self.assertEqual(spoofed["status"], "unverified")
                generator.assert_not_called()
                upgraded = client.post(older_path + "/retry", headers=headers, json=recheck).raise_for_status().json()
                self.assertEqual(upgraded["status"], "answered")
                self.assertNotIn("retry_token", upgraded)
                self.assertEqual(client.post(older_path + "/retry", headers=headers, json=recheck).json(), upgraded)
                self.assertEqual(generator.call_count, 3)
            self.assertEqual(client.get(older_path, headers=headers).json(), upgraded)

            def verifier_unavailable(schema, model_id, system, inputs):
                if schema is Verdict:
                    raise ServerError(503, {"error": {"status": "UNAVAILABLE", "message": "Service unavailable"}})
                return model(schema, model_id, system, inputs)

            resumable_id = str(uuid4())
            resumable_path = f"{path}/messages/{resumable_id}"
            with patch("tutor.answers.generate", side_effect=verifier_unavailable):
                interrupted = client.post(path + "/messages", headers=headers, json={
                    "request": resumable_id, "text": "Explain visible light with its source.",
                }).raise_for_status().json()
            self.assertEqual(interrupted["status"], "model_unavailable")
            self.assertEqual(interrupted["paragraphs"], [])
            self.assertNotIn("verification", interrupted)
            with transaction() as db:
                checkpoint = db.execute("SELECT verification FROM turn_claims WHERE request=%s", (resumable_id,)).fetchone()
                self.assertTrue(checkpoint["verification"]["draft"]["paragraphs"])
            token = {"token": interrupted["retry_token"]}
            self.assertEqual(client.post(resumable_path + "/retry", headers=other, json=token).status_code, 404)
            with patch("tutor.answers.generate", side_effect=model) as generator:
                resumed = client.post(resumable_path + "/retry", headers=headers, json=token).raise_for_status().json()
                self.assertEqual(resumed["status"], "answered")
                self.assertEqual([call.args[0] for call in generator.call_args_list], [Verdict])
            self.assertEqual(client.get(resumable_path + "/progress", params={"after": token["token"]}, headers=headers).text,
                             "data: verify\n\n")
            with transaction() as db:
                self.assertIsNone(db.execute("SELECT verification FROM turn_claims WHERE request=%s", (resumable_id,)).fetchone()["verification"])

            entered, release = Event(), Event()
            in_flight = {"request": str(uuid4()), "text": "Explain a concurrent request"}

            def blocking_answer(*_args, on_stage, **_kwargs):
                on_stage("classify")
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("Integration test did not release generation.")
                return result("off_topic", "Choose a syllabus topic.")

            with patch("tutor.api.answer", side_effect=blocking_answer) as writer, ThreadPoolExecutor() as executor:
                original = executor.submit(client.post, path + "/messages", headers=headers, json=in_flight)
                try:
                    self.assertTrue(entered.wait(5))
                    turn_path = path + "/messages/" + in_flight["request"]
                    duplicate = client.post(path + "/messages", headers=headers, json=in_flight)
                    self.assertEqual(duplicate.status_code, 202)
                    self.assertEqual(duplicate.json()["status"], "pending")
                    self.assertEqual(client.get(turn_path, headers=headers).status_code, 202)
                    self.assertEqual(client.get(turn_path, headers=other).status_code, 404)
                    self.assertEqual(client.get(turn_path + "/progress", headers=other).status_code, 404)
                    self.assertEqual(client.post(path + "/messages", headers=headers, json={
                        **in_flight, "text": "Another question",
                    }).status_code, 409)
                finally:
                    release.set()
                self.assertEqual(original.result(timeout=5).json()["status"], "off_topic")
                self.assertEqual(client.get(turn_path, headers=headers).json()["status"], "off_topic")
                self.assertEqual(writer.call_count, 1)

            aided = client.post(path + "/attempts", headers=headers, json={
                "request": str(uuid4()), "item": items[0]["id"], "choice": 0,
            })
            self.assertTrue(aided.json()["correct"])
            self.assertFalse(aided.json()["counted"])
            body = {"request": str(uuid4()), "item": items[1]["id"], "choice": 1}
            attempt = client.post(path + "/attempts", headers=headers, json=body).json()
            self.assertTrue(attempt["counted"])
            self.assertEqual(client.post(path + "/attempts", headers=headers, json=body).json(), attempt)
            sharing = "/v1/me/practice-sharing"
            self.assertEqual(client.get(sharing, headers=headers).json(), {"enabled": False})
            self.assertEqual(client.put(sharing, json={"enabled": True}).status_code, 401)
            self.assertEqual(client.put(sharing, headers=headers, json={"enabled": True}).json(), {"enabled": True})
            self.assertEqual(client.get(sharing, headers=other).json(), {"enabled": False})
            suggested = client.get(path, headers=headers).raise_for_status().json()["recommendation"]
            self.assertEqual(suggested["item"], numeric["id"])
            self.assertIn("missed 1 unassisted item", suggested["reason"])
            numeric_body = {"request": str(uuid4()), "item": numeric["id"], "value": "1/0"}
            self.assertEqual(client.post(path + "/attempts", headers=headers, json=numeric_body).status_code, 422)
            numeric_body["value"] = "49.99%"
            scored = client.post(path + "/attempts", headers=headers, json=numeric_body).json()
            self.assertTrue(scored["correct"])
            self.assertTrue(scored["counted"])
            export = StringIO()
            with transaction() as db:
                self.assertEqual(export_events(db, pack, export), 1)
            event = json.loads(export.getvalue())
            self.assertEqual(set(event), {"learner", "item", "version", "skill", "correct", "mastery_model", "scorer", "opportunity", "day"})
            self.assertEqual(event["item"], numeric["id"])
            self.assertEqual(event["scorer"], "numeric-rational-v1")
            self.assertEqual(event["opportunity"], 1)
            self.assertEqual(event["day"], 0)
            self.assertEqual(len(event["learner"]), 64)
            self.assertEqual(client.put(sharing, headers=headers, json={"enabled": False}).json(), {"enabled": False})
            with transaction() as db:
                self.assertEqual(export_events(db, pack, StringIO()), 0)
            self.assertEqual(client.put(sharing, headers=headers, json={"enabled": True}).json(), {"enabled": True})
            with transaction() as db:
                self.assertEqual(export_events(db, pack, StringIO()), 0)
            self.assertEqual(client.get(path, headers=headers).json()["diagnostic"]["status"], "complete")
            numeric_body["value"] = "51%"
            self.assertEqual(client.post(path + "/attempts", headers=headers, json=numeric_body).status_code, 409)

            essay_path = path + "/essay-attempts"
            written = {"request": str(uuid4()), "item": essay["id"], "text": "Visible light can be detected by the human eye."}
            self.assertEqual(client.post(essay_path, headers=other, json=written).status_code, 404)
            with patch("tutor.api.give_feedback") as feedback:
                safety = client.post(essay_path, headers=headers, json={**written, "text": "I have suicidal thoughts."}).json()
                self.assertEqual(safety["status"], "safety_support")
                feedback.assert_not_called()
            with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
                self_review = client.post(essay_path, headers=headers, json=written).json()
            self.assertEqual(self_review["feedback_status"], "self_review")
            self.assertFalse(self_review["counted"])
            self.assertEqual(self_review["criteria"][0]["citation"]["locator"], "Section 1")
            self.assertEqual(client.post(essay_path, headers=headers, json=written).json(), self_review)
            self.assertEqual(client.post(essay_path, headers=headers, json={**written, "text": "Different draft."}).status_code, 409)

            generated = EssayDraft(notes=[CriterionNote(criterion=0, observation="You named detection by the eye.",
                                                        next_step="Mention that visible light is a range of wavelengths.")])
            revising = {**written, "request": str(uuid4())}
            with patch("tutor.essays.generate", side_effect=[generated, Verdict(supported=True, reason="Checked")]):
                coached = client.post(essay_path, headers=headers, json=revising).json()
            self.assertEqual(coached["feedback_status"], "checked")
            self.assertEqual(coached["criteria"][0]["observation"], "You named detection by the eye.")
            saved = next(row for row in client.get(path, headers=headers).json()["items"] if row["essay"])
            self.assertEqual(saved["saved_essay"]["feedback"], coached)
            progress = client.get("/v1/me/progress", headers=headers).json()
            self.assertEqual(progress[0]["opportunities"], 2)
            self.assertIsNone(progress[0]["probability"])
            self.assertFalse(progress[0]["estimate_possible"])
            self.assertEqual(progress[0]["recent"], [True, False])

            earlier_code = client.post("/v1/me/device-link", headers=headers).raise_for_status().json()["code"]
            link = client.post("/v1/me/device-link", headers=headers).raise_for_status()
            self.assertEqual(link.headers["cache-control"], "no-store")
            redeem_path = "/v1/device-link/redeem"
            self.assertEqual(client.post(redeem_path, json={"code": earlier_code, "label": "Old browser"}).status_code, 404)
            link_request = {"code": link.json()["code"], "label": "Second browser"}
            with ThreadPoolExecutor(max_workers=2) as executor:
                redemptions = [executor.submit(client.post, redeem_path, json=link_request) for _ in range(2)]
                results = [future.result() for future in redemptions]
            self.assertEqual(sorted(response.status_code for response in results), [201, 404])
            linked_headers = {"Authorization": "Bearer " + next(response.json()["token"] for response in results if response.is_success)}
            resumed = client.post("/v1/sessions", headers=linked_headers, json={"pack": pack, "resume": True})
            self.assertEqual(resumed.status_code, 200)
            self.assertEqual(resumed.json(), second_session)
            self.assertEqual(client.get("/v1/me/progress", headers=linked_headers).json(), progress)
            self.assertTrue(client.get(path, headers=linked_headers).raise_for_status().json()["messages"])
            repeated = client.post("/v1/sessions/" + second_session["id"] + "/attempts", headers=linked_headers, json={
                "request": str(uuid4()), "item": items[1]["id"], "choice": 0,
            }).raise_for_status().json()
            self.assertFalse(repeated["counted"])
            browser = client.get("/v1/me/linked-devices", headers=linked_headers).raise_for_status().json()[0]
            self.assertTrue(browser["current"])
            self.assertFalse(client.get("/v1/me/linked-devices", headers=headers).json()[0]["current"])
            device_path = "/v1/me/linked-devices/" + browser["id"]
            self.assertEqual(client.delete(device_path, headers=other).status_code, 404)
            self.assertEqual(client.delete(device_path, headers=headers).status_code, 204)
            self.assertEqual(client.get("/v1/me/progress", headers=linked_headers).status_code, 401)
            self.assertEqual(client.get("/v1/me/progress", headers=headers).json(), progress)

            def start_combined_turn(question, provider):
                session = client.post("/v1/sessions", headers=headers, json={"pack": pack}).raise_for_status().json()["id"]
                key = str(uuid4())
                with patch("tutor.answers.generate", side_effect=provider) as generator:
                    answer = client.post(f"/v1/sessions/{session}/messages", headers=headers,
                                         json={"request": key, "text": question}).raise_for_status().json()
                return f"/v1/sessions/{session}/messages/{key}", answer, [call.args[0] for call in generator.call_args_list]

            def combined_provider(schema, model_id, system, inputs):
                if schema is CombinedVerdict:
                    return CombinedVerdict(route="answer", outside_scope=[], reason="Complete and supported.")
                return model(schema, model_id, system, inputs)

            projected = "Explain visible light."

            def mixed_provider(schema, model_id, system, inputs):
                if schema is CombinedVerdict:
                    return CombinedVerdict(route="answer", outside_scope=["A phone advert"], reason="Contains an unrelated part.")
                if schema is Decision:
                    return Decision(scope="direct", coverage="sufficient", intent="mixed", teachable_question=projected,
                                    passage_ids=[str(passage_id)], query="", topics=[])
                if schema is Draft and inputs.get("intent") == "mixed":
                    self.assertEqual(inputs["question"], projected)
                return model(schema, model_id, system, inputs)

            def interrupted_combined(schema, model_id, system, inputs):
                if schema is CombinedVerdict:
                    raise ServerError(503, {"error": {"status": "UNAVAILABLE", "message": "Service unavailable"}})
                return model(schema, model_id, system, inputs)

            with (patch.dict(os.environ, {"TUTOR_SINGLE_GUARD": "1"}),
                  patch("tutor.answers.WRITER", "hf:fixture/tutor:auto"),
                  patch("tutor.answers.GUARD", "gemini-3.5-flash-lite")):
                direct_path, direct, call_order = start_combined_turn(projected, combined_provider)
                self.assertEqual(call_order, [Draft, CombinedVerdict])
                self.assertEqual(direct["status"], "answered")
                self.assertEqual(direct["models"]["guard_strategy"], COMBINED_GUARD_VERSION)
                self.assertEqual(direct["citations"][0]["id"], str(passage_id))
                self.assertEqual(client.get(direct_path + "/progress", headers=headers).text,
                                 "data: retrieve\n\ndata: generate\n\ndata: verify\n\n")
                conversation = direct_path.rsplit("/", 1)[0]

                def follow_up_provider(schema, model_id, system, inputs):
                    prior = inputs["history"][0]
                    self.assertEqual(prior["question"], projected)
                    self.assertEqual(prior["paragraphs"][0]["passage_ids"], [str(passage_id)])
                    return combined_provider(schema, model_id, system, inputs)

                with patch("tutor.answers.generate", side_effect=follow_up_provider) as calls:
                    follow_up = client.post(conversation, headers=headers, json={
                        "request": str(uuid4()), "text": "Why is that part detectable?",
                    }).raise_for_status().json()
                self.assertEqual([call.args[0] for call in calls.call_args_list], [Draft, CombinedVerdict])
                self.assertEqual(follow_up["status"], "answered")
                self.assertEqual(follow_up["citations"][0]["id"], str(passage_id))

                def ambiguous_provider(schema, model_id, system, inputs):
                    if schema is CombinedVerdict:
                        return CombinedVerdict(route="fallback", outside_scope=[], reason="Ambiguous reference.")
                    if schema is Decision:
                        return Decision(scope="ambiguous", coverage="missing", intent="follow_up",
                                        passage_ids=[], query="", topics=[])
                    return model(schema, model_id, system, inputs)

                with patch("tutor.answers.generate", side_effect=ambiguous_provider) as calls:
                    ambiguous = client.post(conversation, headers=headers, json={
                        "request": str(uuid4()), "text": "What about the other one?",
                    }).raise_for_status().json()
                self.assertEqual([call.args[0] for call in calls.call_args_list], [Draft, CombinedVerdict, Decision])
                self.assertEqual(ambiguous["status"], "clarify")
                self.assertEqual(ambiguous["paragraphs"], [])
                _, _, call_order = start_combined_turn("Explain the latest visible light readings.", combined_provider)
                self.assertEqual(call_order, [Decision, Draft, Verdict])
                _, mixed, call_order = start_combined_turn("Explain visible light and write a phone advert.", mixed_provider)
                self.assertEqual(call_order, [Draft, CombinedVerdict, Decision, Draft, Verdict])
                self.assertEqual(mixed["status"], "answered")
                self.assertIn("relates to this syllabus", mixed["text"])
                self.assertEqual(mixed["paragraphs"][0]["text"], cited_hint)
                self.assertEqual(mixed["trace"]["stages"][2]["outside_scope_count"], 1)
                retry_path, failure, call_order = start_combined_turn(projected, interrupted_combined)
                self.assertEqual(call_order, [Draft, CombinedVerdict])
                self.assertEqual(failure["status"], "model_unavailable")
                self.assertEqual(failure["paragraphs"], [])
                self.assertNotIn("verification", failure)
                with patch("tutor.answers.generate", side_effect=combined_provider) as resumed_combined:
                    retry = client.post(retry_path + "/retry", headers=headers,
                                        json={"token": failure["retry_token"]}).raise_for_status().json()
                self.assertEqual(retry["status"], "answered")
                self.assertEqual([call.args[0] for call in resumed_combined.call_args_list], [CombinedVerdict])

            invite = client.post("/v1/me/workspace/invites", headers=headers,
                                 json={"title": "Optics classroom"}).raise_for_status().json()
            self.assertEqual(client.post("/v1/workspaces/join", headers=headers, json={
                "code": invite["code"], "label": "Owner",
            }).status_code, 404)
            joined = client.post("/v1/workspaces/join", headers=other, json={
                "code": invite["code"], "label": "Practice learner",
            }).raise_for_status().json()
            self.assertEqual(joined["title"], "Optics classroom")
            self.assertEqual(client.post("/v1/workspaces/join", headers=other, json={
                "code": invite["code"], "label": "Duplicate",
            }).status_code, 404)
            visible = next(row for row in client.get("/v1/packs", headers=other).json() if row["id"] == pack)
            self.assertFalse(visible["owned"])
            self.assertEqual(client.get(cite, headers=other).status_code, 404)
            shared = client.post("/v1/sessions", headers=other, json={"pack": pack}).raise_for_status().json()
            shared_path = "/v1/sessions/" + shared["id"]
            skipped = client.post(shared_path + "/diagnostic", headers=other, json={"action": "skip"}).raise_for_status().json()
            self.assertEqual(skipped, {"status": "skipped", "item_ids": []})
            self.assertEqual(client.get(shared_path, headers=other).json()["diagnostic"], skipped)
            self.assertEqual(client.get(cite, headers=other).raise_for_status().json()["body"], text)
            self.assertEqual(client.get(path, headers=other).status_code, 404)
            self.assertEqual(client.get(pack_path + "/editions", headers=other).status_code, 404)
            self.assertTrue(client.post(shared_path + "/attempts", headers=other, json={
                "request": str(uuid4()), "item": items[0]["id"], "choice": 0,
            }).raise_for_status().json()["counted"])
            learner_progress = client.get("/v1/me/progress", headers=other).raise_for_status().json()[0]
            self.assertIsNone(learner_progress["probability"])
            self.assertTrue(learner_progress["estimate_possible"])
            hint_path = f"{shared_path}/items/{numeric['id']}/hint"
            self.assertEqual(client.post(hint_path, headers=headers).status_code, 404)
            hint = client.post(hint_path, headers=other).raise_for_status().json()
            self.assertTrue(hint["hint"])
            self.assertEqual(client.post(hint_path, headers=other).raise_for_status().json(), hint)
            state = client.get(shared_path, headers=other).raise_for_status().json()
            self.assertTrue(next(row for row in state["items"] if row["id"] == numeric["id"])["assisted"])
            with_hint = client.post(shared_path + "/attempts", headers=other, json={
                "request": str(uuid4()), "item": numeric["id"], "value": "50%",
            }).raise_for_status().json()
            self.assertTrue(with_hint["correct"])
            self.assertFalse(with_hint["counted"])
            self.assertEqual(client.get("/v1/me/progress", headers=other).raise_for_status().json()[0]["opportunities"], 1)
            room = client.get("/v1/me/workspace", headers=headers).raise_for_status().json()
            self.assertEqual(room["invites"], [])
            self.assertEqual(room["members"][0]["label"], "Practice learner")
            member_path = "/v1/me/workspace/members/" + room["members"][0]["learner"]
            self.assertEqual(client.delete(member_path, headers=other).status_code, 404)
            self.assertEqual(client.delete(member_path, headers=headers).status_code, 204)
            self.assertEqual(client.get(shared_path, headers=other).status_code, 404)
            self.assertEqual(client.get(cite, headers=other).status_code, 404)
            self.assertEqual(client.get(cite + "/original", headers=other).status_code, 404)
            self.assertEqual(client.get("/v1/me/progress", headers=other).json(), [])

            reading = next(source for source in review.json()["sources"] if source["scope"] == "reading")
            availability = "/v1/sources/" + reading["id"] + "/availability"
            self.assertEqual(client.put(availability, headers=other, json={"available": False}).status_code, 404)
            fresh = client.post("/v1/sessions", headers=headers, json={"pack": pack}).raise_for_status().json()
            question_id = str(uuid4())
            messages = "/v1/sessions/" + fresh["id"] + "/messages"
            with patch("tutor.answers.generate", side_effect=verifier_unavailable):
                held = client.post(messages, headers=headers, json={"request": question_id, "text": "Explain visible light."})
            held_token = held.raise_for_status().json()["retry_token"]
            with (patch.dict(os.environ, {"TUTOR_SINGLE_GUARD": "1"}),
                  patch("tutor.answers.WRITER", "hf:fixture/tutor:auto"),
                  patch("tutor.answers.GUARD", "gemini-3.5-flash-lite")):
                guarded_path, guarded, call_order = start_combined_turn(projected, interrupted_combined)
            self.assertEqual(call_order, [Draft, CombinedVerdict])
            self.assertEqual(guarded["status"], "model_unavailable")
            client.put(availability, headers=headers, json={"available": False}).raise_for_status()
            missing = Decision(scope="direct", coverage="missing", intent="explain", topics=[], passage_ids=[], query="")
            with patch("tutor.answers.generate", return_value=missing) as generator:
                withdrawn = client.post(f"{messages}/{question_id}/retry", headers=headers, json={"token": held_token})
                self.assertEqual(withdrawn.raise_for_status().json()["status"], "missing_evidence")
                self.assertEqual([call.args[0] for call in generator.call_args_list], [Decision])
            with (patch.dict(os.environ, {"TUTOR_SINGLE_GUARD": "1"}),
                  patch("tutor.answers.WRITER", "hf:fixture/tutor:auto"),
                  patch("tutor.answers.GUARD", "gemini-3.5-flash-lite"),
                  patch("tutor.answers.generate", return_value=missing) as generator):
                withdrawn = client.post(guarded_path + "/retry", headers=headers, json={"token": guarded["retry_token"]})
                self.assertEqual(withdrawn.raise_for_status().json()["status"], "missing_evidence")
                self.assertEqual([call.args[0] for call in generator.call_args_list], [Decision])

            def unavailable_history(schema, _model, _system, inputs):
                self.assertIs(schema, Decision)
                self.assertFalse(any(turn["paragraphs"] for turn in inputs["history"]))
                return missing

            with (patch.dict(os.environ, {"TUTOR_SINGLE_GUARD": "1"}),
                  patch("tutor.answers.WRITER", "hf:fixture/tutor:auto"),
                  patch("tutor.answers.GUARD", "gemini-3.5-flash-lite"),
                  patch("tutor.answers.generate", side_effect=unavailable_history)):
                follow_up_after_withdrawal = client.post(conversation, headers=headers, json={
                    "request": str(uuid4()), "text": "Explain the previous reading.",
                }).raise_for_status().json()
            self.assertEqual(follow_up_after_withdrawal["status"], "missing_evidence")
            self.assertEqual(client.get(cite, headers=headers).status_code, 404)
            self.assertEqual(client.get(cite + "/original", headers=headers).status_code, 404)
            self.assertTrue(all(hit["body"] != text for hit in search(edition["id"], "visible light")))
            gated = client.get(path, headers=headers).raise_for_status().json()
            self.assertEqual(gated["messages"][0]["result"]["status"], "missing_evidence")
            self.assertEqual(gated["messages"][0]["result"]["paragraphs"], [])
            self.assertIsNone(next(row for row in gated["items"] if row["essay"])["saved_essay"])
            replayed = client.post(path + "/messages", headers=headers, json={
                "request": turn, "text": "Explain visible light.",
            }).raise_for_status().json()
            self.assertEqual(replayed["status"], "missing_evidence")
            self.assertEqual(client.post(essay_path, headers=headers, json={
                **written, "request": str(uuid4()),
            }).status_code, 409)
            client.put(availability, headers=headers, json={"available": True}).raise_for_status()
            self.assertEqual(client.get(cite, headers=headers).raise_for_status().json()["body"], text)
            self.assertEqual(client.get(path, headers=headers).raise_for_status().json()["messages"][0]["result"]["status"], "answered")

            second = {"metadata": json.dumps({"edition": "Field observations", "language": "English", "sources": [
                {"title": "Course outline", "scope": "outline"}, {"title": "Field notes", "scope": "reading"},
            ]})}
            html = b"<nav><h1>Navigation</h1></nav><main><h1>Field unit</h1><h2>Observation methods</h2><ul><li>Light diary</li></ul></main>"
            newer = client.post(pack_path + "/imports", headers=headers, data=second, files=[
                ("files", ("outline.html", html)),
                ("files", ("notes.md", b"# Daily log\nA light diary records observed brightness over a field session.")),
            ]).raise_for_status().json()
            self.assertTrue(run_once([newer["version"]]))
            job_path = "/v1/jobs/" + newer["id"]
            draft = client.get(job_path, headers=headers).raise_for_status().json()
            self.assertEqual([row["title"] for row in draft["outline"]], ["Field unit", "Observation methods", "Light diary"])
            self.assertEqual(draft["outline"][2]["parent"], draft["outline"][1]["id"])
            notes = next(source for source in draft["sources"] if source["title"] == "Field notes")
            page = client.get(job_path + "/passages", params={"source": notes["id"]}, headers=headers).raise_for_status().json()
            self.assertEqual(page["passages"][0]["locator"], "Daily log")
            self.assertEqual(client.get(job_path + "/passages", params={"source": notes["id"]}, headers=other).status_code, 404)
            original = dict(draft["outline"][-1])
            revised = {**original, "title": "Observation diary", "aliases": ["light diary"]}
            outline = [*draft["outline"][:-1], revised]
            coverage = client.post(job_path + "/coverage", headers=headers, json=outline).raise_for_status().json()
            self.assertEqual(coverage, {"topic-1": 0, "topic-2": 0, "topic-3": 1})
            self.assertEqual(client.post(job_path + "/changes", headers=other, json=outline).status_code, 404)
            changes = client.post(job_path + "/changes", headers=headers, json=outline).raise_for_status().json()
            self.assertEqual(changes["baseline"]["id"], job["version"])
            change = next(row for row in changes["sources"] if row["title"] == "Field notes")
            self.assertEqual(change["status"], "changed")
            self.assertTrue(change["file_changed"])
            self.assertEqual({(row["locator"], row["status"]) for row in change["locators"]},
                             {("Section 1", "removed"), ("Daily log", "added")})
            self.assertTrue(any("rubric_citation" in item["reasons"] for item in changes["items"]))
            self.assertTrue(any("topic_or_reading" in item["reasons"] for item in changes["items"]))
            self.assertEqual(next(row for row in changes["topics"] if row["id"] == "topic-3")["draft_title"], "Observation diary")
            self.assertEqual(client.post(pack_path + "/publish", headers=headers, json={
                "version": newer["version"], "outline": outline, "compared_against": str(uuid4()),
            }).status_code, 409)
            last_old_session = client.post("/v1/sessions", headers=headers, json={"pack": pack}).raise_for_status().json()
            client.post(pack_path + "/publish", headers=headers, json={
                "version": newer["version"], "outline": outline, "compared_against": changes["baseline"]["id"],
            }).raise_for_status()
            history = client.get(pack_path + "/editions", headers=headers).raise_for_status().json()
            self.assertEqual([(row["version"], row["active"]) for row in history],
                             [(newer["version"], True), (job["version"], False)])
            self.assertEqual(client.get(pack_path + "/editions", headers=other).status_code, 404)
            self.assertEqual(client.get(path, headers=headers).json()["version"], job["version"])
            saved = client.get(pack_path + "/saved-editions", headers=headers).raise_for_status().json()
            self.assertEqual([(row["version"], row["session"]) for row in saved],
                             [(job["version"], last_old_session["id"])])
            self.assertEqual(client.get(pack_path + "/saved-editions", headers=other).raise_for_status().json(), [])
            new_session = client.post("/v1/sessions", headers=headers, json={"pack": pack}).raise_for_status().json()
            client.post(pack_path + "/publish", headers=headers, json={"version": job["version"]}).raise_for_status()
            rolled_back = client.post("/v1/sessions", headers=headers, json={"pack": pack}).raise_for_status().json()
            self.assertEqual(rolled_back["version"], job["version"])
            saved = client.get(pack_path + "/saved-editions", headers=headers).raise_for_status().json()
            self.assertEqual([row["session"] for row in saved], [new_session["id"]])

            assisted_item = str(uuid4())
            with transaction() as db:
                db.execute("""
                    INSERT INTO items(id,version,skill,prompt,choices,answer,hint,explanation)
                    SELECT %s,version,skill,prompt,choices,answer,hint,explanation FROM items WHERE id=%s
                """, (assisted_item, items[0]["id"]))

            def partial_model(schema, *args):
                response = model(schema, *args)
                return response.model_copy(update={"coverage": "partial"}) if schema is Decision else response

            with patch("tutor.answers.generate", side_effect=partial_model):
                partial_hint = ask("Can you give me a starting hint about visible light?", mode="practice", item=assisted_item)
            self.assertEqual(partial_hint["status"], "partial")
            self.assertTrue(partial_hint["paragraphs"])
            assisted_grade = client.post(path + "/attempts", headers=headers, json={
                "request": str(uuid4()), "item": assisted_item, "choice": 0,
            }).raise_for_status().json()
            self.assertTrue(assisted_grade["correct"])
            self.assertFalse(assisted_grade["counted"])

            self.assertEqual(client.delete("/v1/me/study-history", headers=headers).status_code, 204)
            self.assertEqual(client.get(path, headers=headers).status_code, 404)
            self.assertEqual(client.get("/v1/me/progress", headers=headers).json(), [])
            self.assertEqual(client.get(pack_path + "/saved-editions", headers=headers).raise_for_status().json(), [])
            self.assertEqual(client.get(pack_path + "/feedback", headers=headers).json(), [])
            self.assertEqual(client.get("/v1/jobs/" + job["id"], headers=headers).status_code, 200)

            with patch.dict(os.environ, {"GEMINI_DAILY_CALL_LIMIT": "0"}):
                day = reserve_call()
            with transaction() as db:
                usage = db.execute("SELECT * FROM gemini_daily_usage WHERE day=%s", (day,)).fetchone()

            def limited_reservation():
                try:
                    reserve_call()
                    return True
                except DailyLimitReached:
                    return False

            with patch.dict(os.environ, {"GEMINI_DAILY_CALL_LIMIT": str(usage["calls"] + 2)}), ThreadPoolExecutor() as executor:
                self.assertEqual(sum(executor.map(lambda _: limited_reservation(), range(5))), 2)
            record_usage(day, SimpleNamespace(prompt_token_count=8, candidates_token_count=3, thoughts_token_count=1))
            with transaction() as db:
                updated = db.execute("SELECT * FROM gemini_daily_usage WHERE day=%s", (day,)).fetchone()
            self.assertEqual(updated["input_tokens"], usage["input_tokens"] + 8)
            self.assertEqual(updated["output_tokens"], usage["output_tokens"] + 3)
            self.assertEqual(updated["thinking_tokens"], usage["thinking_tokens"] + 1)

    def test_provider_retry_after_is_shared_by_database_connections(self):
        model = "gemini-3.5-flash-lite"
        error = ClientError(429, {"error": {"status": "RESOURCE_EXHAUSTED", "details": [
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "21s"},
            {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
                {"quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                 "quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier",
                 "quotaDimensions": {"project": "private-project"}},
                {"quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_input_token_count",
                 "quotaId": "GenerateContentInputTokensPerModelPerMinute-FreeTier"},
            ]},
        ]}})
        ready = SimpleNamespace(usage_metadata=None, text='{"supported":true,"reason":"Checked"}')
        scope = f"cooldown-test-{uuid4()}"
        settings = {"GEMINI_QUOTA_SCOPE": scope, "GEMINI_API_KEY": "test-first-key", "GEMINI_DAILY_CALL_LIMIT": "0",
                    "GEMINI_REQUESTS_PER_MINUTE": "0"}
        with (ConnectionPool(pool.conninfo, kwargs=pool.kwargs, min_size=1, open=False) as first,
              ConnectionPool(pool.conninfo, kwargs=pool.kwargs, min_size=1, open=False) as second,
              patch.dict(os.environ, settings), patch("tutor.storage.pool", first), patch("tutor.answers.client") as api):
            start()
            provider = api.return_value.models.generate_content
            provider.side_effect = [error, ready]
            before = datetime.now(timezone.utc)
            with self.assertRaises(GeminiBackoff) as limited:
                generate(Verdict, model, "Verify", {})
            self.assertGreaterEqual((limited.exception.retry_at - before).total_seconds(), 21)
            self.assertEqual(limited.exception.quota_dimensions, ("requests_per_minute", "tokens_per_minute"))
            with (patch("tutor.storage.pool", second),
                  patch.dict(os.environ, {"GEMINI_API_KEY": "test-second-key"})):
                with self.assertRaises(GeminiBackoff) as cached:
                    generate(Verdict, model, "Verify again", {})
                self.assertEqual(limited.exception.retry_at, cached.exception.retry_at)
                self.assertEqual(cached.exception.quota_dimensions, ())
                provider.assert_called_once()
                check_cooldown("unrelated-model")
                with patch.dict(os.environ, {"GEMINI_QUOTA_SCOPE": "another-test-project"}):
                    check_cooldown(model)
                with transaction() as db:
                    db.execute("UPDATE gemini_cooldowns SET retry_at=now()-interval '1 second' WHERE quota_key=%s", (quota_key(model),))
                self.assertTrue(generate(Verdict, model, "Verify after cooldown", {}).supported)
            self.assertEqual(provider.call_count, 2)

    def test_daily_provider_limit_uses_pacific_reset_without_a_retry_hint(self):
        quota = {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
            {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"},
        ]}
        error = ClientError(429, {"error": {"status": "RESOURCE_EXHAUSTED", "details": [quota]}})
        with ConnectionPool(pool.conninfo, kwargs=pool.kwargs, min_size=1, open=False) as test_pool, \
             patch("tutor.storage.pool", test_pool):
            start()
            for received, expected in (
                (datetime(2026, 7, 18, 17, tzinfo=timezone.utc), datetime(2026, 7, 19, 7, tzinfo=timezone.utc)),
                (datetime(2026, 11, 1, 7, 1, tzinfo=timezone.utc), datetime(2026, 11, 2, 8, tzinfo=timezone.utc)),
            ):
                with (self.subTest(received=received),
                      patch.dict(os.environ, {"GEMINI_QUOTA_SCOPE": f"daily-test-{uuid4()}"}),
                      patch("tutor.gemini_usage.datetime", SimpleNamespace(now=lambda _: received))):
                    limited = record_rate_limit(GUARD, error)
                    self.assertEqual(limited.retry_at, expected)
                    self.assertEqual(limited.quota_dimensions, ("requests_per_day",))

    def test_minute_budget_reserves_at_most_fourteen_concurrent_gemini_calls(self):
        settings = {"GEMINI_QUOTA_SCOPE": f"minute-test-{uuid4()}", "GEMINI_DAILY_CALL_LIMIT": "0",
                    "GEMINI_REQUESTS_PER_MINUTE": "14"}

        def claim(_):
            try:
                reserve_call(GUARD)
                return None
            except GeminiBackoff as exc:
                return exc

        with (ConnectionPool(pool.conninfo, kwargs=pool.kwargs, min_size=1, max_size=10, open=False) as connections,
              patch("tutor.storage.pool", connections), patch.dict(os.environ, settings)):
            start()
            with ThreadPoolExecutor(max_workers=10) as executor:
                decisions = list(executor.map(claim, range(20)))
            excess = [decision for decision in decisions if decision is not None]
            self.assertEqual(len(excess), 6)
            self.assertEqual({decision.source for decision in excess}, {"local"})
            self.assertEqual(len({decision.retry_at for decision in excess}), 1)
            with self.assertRaises(GeminiBackoff) as unavailable:
                check_cooldown(GUARD)
            self.assertEqual(unavailable.exception.retry_at, excess[0].retry_at)
            with transaction() as db:
                state = db.execute("SELECT request_times FROM gemini_cooldowns WHERE quota_key=%s",
                                   (quota_key(GUARD),)).fetchone()
                self.assertEqual(len(state["request_times"]), 14)
                db.execute("""
                    UPDATE gemini_cooldowns
                    SET request_times=ARRAY[clock_timestamp()-interval '61 seconds'] || request_times[2:14]
                    WHERE quota_key=%s
                """, (quota_key(GUARD),))
            self.assertIsNone(claim(None))
            self.assertIsNotNone(claim(None))

    def test_bkt_is_sensitive_to_observation(self):
        self.assertGreater(mastery_step(0.25, True), mastery_step(0.25, False))

    def test_recommendation_uses_reviewed_prerequisite(self):
        outline = [{"id": "base", "title": "Probability"},
                   {"id": "next", "title": "Conditional probability", "prerequisites": ["base"]}]
        items = [{"id": "practice", "skill": "base", "essay": False, "completed": False, "estimate": None},
                 {"id": "main", "skill": "next", "essay": False, "completed": False, "estimate": .26}]
        suggestion = recommend(items, outline, {"next": 2})
        self.assertEqual(suggestion["item"], "practice")
        self.assertIn("Review its prerequisite, Probability.", suggestion["reason"])
