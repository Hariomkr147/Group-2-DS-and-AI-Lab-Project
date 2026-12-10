BKT_VERSION = "pooled-v1"
BKT_INITIAL = 0.25
BKT_LEARN = 0.12
BKT_GUESS = 0.25
BKT_SLIP = 0.10
MIN_MASTERY_OPPORTUNITIES = 3


def mastery_step(probability, correct):
    known = probability * ((1 - BKT_SLIP) if correct else BKT_SLIP)
    unknown = (1 - probability) * (BKT_GUESS if correct else (1 - BKT_GUESS))
    posterior = known / (known + unknown)
    return posterior + (1 - posterior) * BKT_LEARN


def diagnostic_options(items, outline):
    by_skill = {}
    for item in items:
        if not item["essay"] and not item["completed"]:
            by_skill.setdefault(item["skill"], item["id"])
    return [by_skill[topic["id"]] for topic in outline if topic["id"] in by_skill][:3]


def diagnostic_status(stored, items, outline):
    if stored is not None:
        if stored["skipped"]:
            return {"status": "skipped", "item_ids": []}
        unanswered = {item["id"] for item in items if not item["completed"]}
        pending = [item for item in stored["items"] if item in unanswered]
        return {"status": "active" if pending else "complete", "item_ids": pending}
    candidates = diagnostic_options(items, outline)
    if candidates and not any(row["completed"] for row in items if not row["essay"]):
        return {"status": "offered", "item_ids": candidates}
    return {"status": "unavailable", "item_ids": []}


def recommend(items, outline, misses):
    candidates = {}
    titles = {row["id"]: row["title"] for row in outline}
    skills = {row["id"]: row for row in outline}
    estimates = {item["skill"]: item.get("estimate") for item in items}
    for item in items:
        if not item["essay"] and not item["completed"]:
            candidates.setdefault(item["skill"], item)
    if not candidates:
        return None

    for skill in sorted(misses, key=lambda key: (estimates.get(key) or BKT_INITIAL, key)):
        if skill not in skills or (estimates.get(skill) or 0) >= 0.75:
            continue
        count = misses[skill]
        evidence = f"You missed {count} unassisted {'item' if count == 1 else 'items'} on {titles[skill]}."
        for prerequisite in skills[skill].get("prerequisites", []):
            if prerequisite in candidates and (estimates.get(prerequisite) or 0) < 0.75:
                return {"item": candidates[prerequisite]["id"], "skill": prerequisite,
                        "reason": f"{evidence} Review its prerequisite, {titles[prerequisite]}."}
        if skill in candidates:
            return {"item": candidates[skill]["id"], "skill": skill, "reason": evidence}

    first = next(iter(candidates.values()))
    return {"item": first["id"], "skill": first["skill"],
            "reason": f"Try an unanswered question on {titles.get(first['skill'], first['skill'])}."}
