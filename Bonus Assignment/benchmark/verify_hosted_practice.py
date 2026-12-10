"""Grade the expanded banks on the live Space using isolated test profiles."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from fractions import Fraction
from time import sleep
from uuid import uuid4

import httpx
from huggingface_hub import get_token

from cloud.seed_hosted_practice import expanded_editions
from tutor.practice import MIN_MASTERY_OPPORTUNITIES


ORIGIN = "https://21f1006125-universal-study-desk.hf.space"


def request(client, method, path, **kwargs):
    for attempt in range(4):
        try:
            response = client.request(method, path, **kwargs)
            if response.status_code not in (502, 503, 504) or attempt == 3:
                return response.raise_for_status()
        except httpx.TransportError:
            if attempt == 3:
                raise
        sleep(2 ** attempt)


@contextmanager
def test_profile(token):
    with httpx.Client(base_url=ORIGIN, headers={"Authorization": f"Bearer {token}"}, timeout=30) as client:
        profile = request(client, "POST", "/v1/learners").json()
        client.headers["X-Study-Learner"] = profile["token"]
        try:
            yield client
        finally:
            request(client, "DELETE", "/v1/me/study-history")


def session_for(client, pack, edition):
    session = request(client, "POST", "/v1/sessions", json={"pack": pack, "resume": True}).json()["id"]
    path = f"/v1/sessions/{session}"
    state = request(client, "GET", path).json()
    assert state["version"] == str(edition), "The active edition changed."
    assert state["diagnostic"]["status"] == "offered"
    return path, {row["prompt"]: row for row in state["items"]}


def submit(client, path, item, scoring):
    body = {"request": str(uuid4()), "item": item["id"], **scoring}
    return request(client, "POST", path + "/attempts", json=body).json()


def verify_group(token, pack, edition, bank):
    with test_profile(token) as client:
        path, live = session_for(client, pack, edition)
        counts = defaultdict(int)
        wrong_checked = set()
        for question in bank:
            row = live[question.prompt]
            assert row["skill"] == question.skill
            if question.numeric:
                correct = {"value": question.numeric.value}
                wrong = {"value": str(Fraction(question.numeric.value) + 1)}
            else:
                assert row["choices"] == question.choices, f"Unexpected choices for {question.prompt}"
                correct = {"choice": question.answer}
                wrong = {"choice": (question.answer + 1) % len(question.choices)}
            result = submit(client, path, row, correct)
            assert result["correct"] and result["counted"], question.prompt
            counts[question.skill] += 1
            if bool(question.numeric) not in wrong_checked:
                result = submit(client, path, row, wrong)
                assert not result["correct"] and not result["counted"], question.prompt
                wrong_checked.add(bool(question.numeric))

        progress = request(client, "GET", "/v1/me/progress").json()
        by_skill = {row["skill"].split(":", 1)[1]: row for row in progress}
        assert set(by_skill) == set(counts)
        for skill, count in counts.items():
            assert by_skill[skill]["opportunities"] == count
            assert (by_skill[skill]["probability"] is not None) == (count >= MIN_MASTERY_OPPORTUNITIES)
        return len(bank)


def main():
    token = get_token()
    if not token:
        raise SystemExit("Sign in to the private Hugging Face Space first.")
    with test_profile(token) as client:
        packs = {row["title"]: row["id"] for row in request(client, "GET", "/v1/packs").json()}

    with ThreadPoolExecutor(max_workers=4) as executor:
        for title, (edition, items) in expanded_editions().items():
            chunks = [[] for _ in range(4)]
            destinations = {}
            for item in items:
                index = destinations.setdefault(item.skill, len(destinations) % len(chunks))
                chunks[index].append(item)
            tasks = [executor.submit(verify_group, token, packs[title], edition, bank) for bank in chunks]
            print(f"{title}: correctly graded {sum(task.result() for task in tasks)} published additions.", flush=True)


if __name__ == "__main__":
    main()
