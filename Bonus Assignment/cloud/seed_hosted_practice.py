"""Install practice questions on the two published Study Desk textbook editions."""

import argparse
from collections import Counter
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from dotenv import dotenv_values
from psycopg import connect
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from tutor.api import Item
from tutor.seed import DEMOS


LINEAR = [
    Item(skill="topic-45", prompt="The first two rows are (2, −1, 3) and (6, 1, 4). After R₂ ← R₂ − 3R₁, what is the new second row?",
         choices=["(0, 4, −5)", "(0, −2, 1)", "(4, 2, 1)"], answer=0,
         hint="Subtract three times each entry of the first row from the matching entry in the second.",
         explanation="Subtract (6, −3, 9) from (6, 1, 4). The new row is (0, 4, −5)."),
    Item(skill="topic-45", prompt="Which operation reverses R₃ ← R₃ + 5R₁?",
         choices=["R₁ ← R₁ − 5R₃", "R₃ ← R₃ − 5R₁", "R₃ ← R₃ ÷ 5"], answer=1,
         hint="The operation changed only the third row. Undo what was added to it.",
         explanation="The first row is unchanged. Subtracting five times it from the third row restores the original third row."),
    Item(skill="topic-45", prompt="Is multiplying one row by zero an elementary row operation?",
         choices=["Yes, for every row", "Yes, when the matrix is square", "No, because the operation is not reversible"], answer=2,
         hint="Ask whether the original row can always be recovered from the result.",
         explanation="Elementary scaling uses a nonzero scalar. Multiplying by zero can lose the original entries and has no inverse."),
    Item(skill="topic-45", prompt="Two rows have leading entries 3 and 12 in the same column. In R₂ ← R₂ − cR₁, what value of c clears the entry 12?",
         numeric={"value": "4"}, hint="Set the resulting entry, 12 − 3c, equal to zero.",
         explanation="Solving 12 − 3c = 0 gives c = 4."),
    Item(skill="topic-78", prompt="A 3 × 5 matrix has rank 3. What is its nullity?",
         numeric={"value": "2"}, hint="Use the number of columns as the dimension of the input space.",
         explanation="Rank plus nullity is the number of columns. The nullity is 5 − 3 = 2."),
    Item(skill="topic-78", prompt="A 6 × 7 matrix has nullity 2. What is its rank?",
         numeric={"value": "5"}, hint="The rank and nullity sum to 7 because there are seven columns.",
         explanation="Subtract the nullity from the number of columns. The rank is 7 − 2 = 5."),
    Item(skill="topic-78", prompt="What is the smallest possible nullity of a 2 × 4 matrix?",
         choices=["0", "2", "4"], answer=1, hint="To make nullity as small as possible, make rank as large as the row count allows.",
         explanation="The largest rank is 2, achieved when both rows are independent. Then the nullity is 4 − 2 = 2."),
    Item(skill="topic-78", prompt="If a square matrix is invertible, which vector is in its null space?",
         choices=["Every vector", "There is exactly one independent nonzero vector", "Only the zero vector"], answer=2,
         hint="Multiply both sides of Ax = 0 by the inverse of A.",
         explanation="An invertible matrix has full rank and nullity zero. Its null space consists only of the zero vector."),
    Item(skill="topic-132", prompt="Let v = (1, 1) and u = (3, 1). What is left after subtracting the projection of u onto v from u?",
         choices=["(1, −1)", "(2, 2)", "(2, 0)"], answer=0,
         hint="The projection coefficient is (u · v) divided by (v · v).",
         explanation="The coefficient is 4/2 = 2. Subtract the projection (2, 2) from u to get (1, −1), which is orthogonal to v."),
    Item(skill="topic-132", prompt="For u = (−1, 4) and v = (2, 0), find the scalar c such that the projection of u onto v is c times v.",
         numeric={"value": "-1/2"}, hint="Divide the dot product u · v by the squared length of v.",
         explanation="The dot product is −2 and the squared length is 4, so c = −1/2."),
    Item(skill="topic-132", prompt="A nonzero vector u is already orthogonal to v. What is the projection of u onto v if v is nonzero?",
         choices=["u", "v", "The zero vector"], answer=2,
         hint="Orthogonal vectors have a dot product of zero.",
         explanation="The projection coefficient is zero because its numerator is u · v = 0."),
    Item(skill="topic-132", prompt="In Gram–Schmidt, how do you make the next vector orthogonal to two previously constructed orthogonal vectors?",
         choices=["Normalize the next vector only", "Subtract its projection onto each previous vector", "Add both previous vectors to it"], answer=1,
         hint="Remove the parts that lie in each earlier direction.",
         explanation="Subtract both projections from the next vector. The remainder is orthogonal to both previous vectors and can then be normalized if nonzero."),
]

POLITY_SKILLS = {"topic-2": "topic-162", "topic-3": "topic-113", "topic-4": "topic-185"}
POLITY = [
    Item(skill=POLITY_SKILLS[skill], prompt=prompt, choices=choices, answer=answer, hint=hint, explanation=explanation)
    for skill, prompt, choices, answer, hint, explanation in DEMOS[1]["items"]
]

EDITIONS = {
    "IITM BS · Linear Algebra": (UUID("6be40e5c-dcd5-5c02-873c-fd61a87e5555"), LINEAR),
    "UPSC · Indian Polity (M. Laxmikanth)": (UUID("5cc4ac4e-6564-5d47-999b-7f15c32ab8c9"), POLITY),
}


def read_bank(path):
    items = []
    prompts = set()
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        try:
            skill, prompt, answer, first, second, hint, explanation = (cell.strip() for cell in line.split("|"))
            if prompt in prompts or not skill.isdecimal() or not answer or not prompt or not hint or not explanation:
                raise ValueError("expected a unique prompt and a complete question")
            if first or second:
                choices = [answer, first, second]
                if not first or not second or len({choice.casefold() for choice in choices}) != 3:
                    raise ValueError("expected two distinct distractors")
                offset = uuid5(NAMESPACE_URL, prompt).int % len(choices)
                choices = choices[offset:] + choices[:offset]
                scoring = {"choices": choices, "answer": choices.index(answer)}
            else:
                scoring = {"numeric": {"value": answer}}
            items.append(Item(skill=f"topic-{skill}", prompt=prompt, hint=hint, explanation=explanation, **scoring))
            prompts.add(prompt)
        except ValueError as error:
            raise ValueError(f"{path.name}:{lineno}: {error}") from error
    if not items:
        raise ValueError(f"{path.name} is empty")
    return items


def expanded_editions():
    curriculum = Path(__file__).resolve().parents[1] / "curriculum"
    return {
        title: (edition, read_bank(curriculum / filename))
        for (title, (edition, _)), filename in zip(
            EDITIONS.items(), ("linear-practice.txt", "polity-practice.txt"), strict=True
        )
    }


def install(db, *, apply, expand=False):
    editions = expanded_editions() if expand else EDITIONS
    rows = db.execute("""
        SELECT p.title,v.id,v.outline FROM packs p JOIN versions v ON v.id=p.active
        WHERE p.title=ANY(%s) ORDER BY p.title
    """ + (" FOR UPDATE OF p" if apply else ""), (list(EDITIONS),)).fetchall()
    if {row["title"] for row in rows} != EDITIONS.keys() or len(rows) != len(EDITIONS):
        raise ValueError("Expected both hosted study packs exactly once.")

    for row in rows:
        edition, items = editions[row["title"]]
        if row["id"] != edition or not {item.skill for item in items} <= {node["id"] for node in row["outline"]}:
            raise ValueError(f"The active edition or topic mapping changed for {row['title']}.")
        if expand:
            roots = {node["id"] for node in row["outline"] if not node.get("parent")}
            parents = {node["parent"] for node in row["outline"] if node.get("parent")}
            if "Linear Algebra" in row["title"]:
                required = {node["id"] for node in row["outline"] if node["id"] not in parents
                            and not node["title"].lower().startswith(("exercise", "introduction"))}
                minimum = 1
            else:
                required = {node["id"] for node in row["outline"] if node.get("parent") in roots
                            and node["title"].split()[0].isdigit()}
                minimum = 3
            coverage = Counter(item.skill for item in items + EDITIONS[row["title"]][1])
            missing = sorted(skill for skill in required if coverage[skill] < minimum)
            if missing:
                raise ValueError(f"Practice topics below {minimum} questions: {', '.join(missing)}")
        inserted = 0
        for item in items:
            if not apply:
                continue
            item_id = uuid5(edition, ("expanded-practice:" if expand else "starter-practice:") + item.prompt)
            result = db.execute("""
                INSERT INTO items(id,version,skill,prompt,choices,answer,hint,explanation,numeric_key)
                SELECT %s,%s,%s,%s,%s,%s,%s,%s,%s
                WHERE NOT EXISTS (SELECT 1 FROM items WHERE version=%s AND prompt=%s)
                ON CONFLICT (id) DO NOTHING
            """, (item_id, edition, item.skill, item.prompt, Jsonb(item.choices), item.answer if item.answer is not None else -1,
                  item.hint, item.explanation, Jsonb(item.numeric.model_dump()) if item.numeric else None, edition, item.prompt))
            inserted += result.rowcount
        print(f"{row['title']} — {'added ' + str(inserted) if apply else 'validated ' + str(len(items))} questions.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database_config", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expand", action="store_true", help="Install the expanded textbook question banks.")
    args = parser.parse_args()
    dsn = dotenv_values(args.database_config)["DATABASE_URL"]
    with connect(dsn, sslmode="require", connect_timeout=10, row_factory=dict_row,
                 options="-c search_path=universal,public,extensions") as db:
        if not args.apply:
            db.execute("SET TRANSACTION READ ONLY")
        install(db, apply=args.apply, expand=args.expand)


if __name__ == "__main__":
    main()
