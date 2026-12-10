"""Compare edition sources, extracted passages and practice references."""
from collections import defaultdict


SOURCE_FIELDS = ("filename", "title", "effective", "expires", "url", "missing_pages")
TOPIC_FIELDS = ("title", "parent", "aliases", "prerequisites")


def source_pairs(active, draft):
    old = {row["id"]: row for row in active}
    new = {row["id"]: row for row in draft}
    by_hash = {(row["scope"], row["sha"]): key for key, row in old.items()}
    for key, row in list(new.items()):
        previous = by_hash.get((row["scope"], row["sha"]))
        if previous is not None:
            yield old.pop(previous), new.pop(key)
    old_names, new_names = defaultdict(list), defaultdict(list)
    for row in old.values():
        old_names[(row["scope"], row["filename"])].append(row["id"])
    for row in new.values():
        new_names[(row["scope"], row["filename"])].append(row["id"])
    for key, ids in old_names.items():
        candidates = new_names.get(key, [])
        if len(ids) == len(candidates) == 1:
            yield old.pop(ids[0]), new.pop(candidates[0])
    for row in old.values():
        yield row, None
    for row in new.values():
        yield None, row


def passages_by_location(passages):
    grouped = defaultdict(lambda: defaultdict(list))
    for row in passages:
        grouped[row["source"]][row["locator"]].append(row)
    return grouped


def topic_value(row):
    return tuple(row.get(field, [] if field in ("aliases", "prerequisites") else None) for field in TOPIC_FIELDS)


def compare_editions(active_sources, draft_sources, active_passages, draft_passages, active_outline, draft_outline, items):
    old_locations, new_locations = passages_by_location(active_passages), passages_by_location(draft_passages)
    changes, affected_items, changed_topics = [], [], []
    changed_passages, affected_skills = set(), set()
    old_topics = {topic["id"]: topic for topic in active_outline}
    new_topics = {topic["id"]: topic for topic in draft_outline}
    for key in dict.fromkeys([*old_topics, *new_topics]):
        before, after = old_topics.get(key), new_topics.get(key)
        if before and after and topic_value(before) == topic_value(after):
            continue
        affected_skills.add(key)
        changed_topics.append({"id": key, "previous_title": before["title"] if before else None,
                               "draft_title": after["title"] if after else None})

    for before, after in source_pairs(active_sources, draft_sources):
        old = old_locations[before["id"]] if before else {}
        new = new_locations[after["id"]] if after else {}
        metadata = [field for field in SOURCE_FIELDS if before and after and before[field] != after[field]]
        changed_file = bool(before and after and before["sha"] != after["sha"])
        locators = []
        for locator in dict.fromkeys([*old, *new]):
            prior, incoming = old.get(locator, []), new.get(locator, [])
            text_changed = [row["body_hash"] for row in prior] != [row["body_hash"] for row in incoming]
            topics_changed = [sorted(row["topics"]) for row in prior] != [sorted(row["topics"]) for row in incoming]
            if text_changed or topics_changed:
                locators.append({"locator": locator, "status": "changed" if prior and incoming else "removed" if prior else "added",
                                 "text_changed": text_changed, "topics_changed": topics_changed})
            if text_changed or topics_changed or metadata or changed_file:
                affected_skills.update(topic for row in prior + incoming for topic in row["topics"])
                changed_passages.update(str(row["id"]) for row in prior)
        if locators or metadata or changed_file or before is None or after is None:
            source = after or before
            changes.append({"id": source["id"], "title": source["title"], "scope": source["scope"],
                            "status": "changed" if before and after else "removed" if before else "added",
                            "file_changed": changed_file, "metadata_changed": metadata,
                            "locator_count": len(locators), "locators": locators[:20]})

    for item in items:
        reasons = []
        if item["skill"] in affected_skills:
            reasons.append("topic_or_reading")
        if any(rule.get("passage") in changed_passages for rule in item["essay_rubric"] or []):
            reasons.append("rubric_citation")
        if reasons:
            affected_items.append({"id": item["id"], "prompt": item["prompt"],
                                   "topic": old_topics.get(item["skill"], {}).get("title", item["skill"]), "reasons": reasons})
    return {"sources": changes, "topics": changed_topics, "items": affected_items}
