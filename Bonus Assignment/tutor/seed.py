"""Install two original, illustrative study packs in the local pilot."""
from pathlib import Path
from time import monotonic, sleep
from uuid import NAMESPACE_URL, uuid4, uuid5

from psycopg.types.json import Jsonb

from tutor.essays import Criterion, bind_rubric
from tutor.importer import PARSER_KEY, run_once
from tutor.retrieval import INDEX_KEY
from tutor.storage import digest, pool, save_original, start, transaction

CURRICULUM = Path(__file__).resolve().parents[1] / "curriculum"
EDITION = "Foundations pilot · Expanded practice"

DEMOS = [
    {
        "title": "IITM BS · Statistics",
        "outline": """# Describing data
## Mean, median and outliers
## Variance and spread
# Probability
## Conditional probability
# Exploring data
## Frequency tables and charts
## Quartiles and the interquartile range
## Association and correlation
# Probability models
## Independence and disjoint events
## Bayes' rule
## Discrete random variables and expectation
## Binomial counts
""",
        "reading": (CURRICULUM / "statistics.md").read_text(encoding="utf-8"),
        "url": "https://study.iitm.ac.in/ds/course_pages/BSMA1002.html",
        "revision": "v4",
        "replaces": "v3",
        "numeric_items": [
            ("topic-2", "Find the new mean after replacing 28 with 128 in 20, 22, 24, 26, 28.",
             "44", "Only one value changes. How much does that add to the total?",
             "The total rises from 120 to 220. Dividing by five gives 44."),
            ("topic-2", "The ordered values are 10, 18, 24 and 32. Find their median.",
             "21", "Find the two central positions before doing any arithmetic.",
             "There are four observations, so take the mean of the two middle values. Their sum is 42 and their mean is 21."),
            ("topic-2", "What is the arithmetic mean of 6, 10, 14 and 18?",
             "12", "Add the observations and count how many observations there are.",
             "The sum is 48. Dividing it by the four observations gives a mean of 12."),
            ("topic-3", "A data set has variance 4. What is its variance after tripling every observation?",
             "36", "The distances from the mean triple. Variance averages their squares.",
             "Every squared distance grows by a factor of nine. The new variance is 36."),
            ("topic-3", "A data set has variance 9. What is its variance after adding 5 to every observation?",
             "9", "Compare how far each observation is from its mean before and after the addition.",
             "The mean also increases by 5, so each observation's distance from its mean stays fixed. The variance remains 9."),
            ("topic-3", "The variance of a group of weights is 16 square kilograms. What is the standard deviation in kilograms?",
             "4", "What operation brings a quantity from square kilograms back to kilograms?",
             "Take the nonnegative square root of the variance. The standard deviation is 4 kilograms."),
            ("topic-5", "Suppose P(A and B) is 0.12 and P(B) is 0.30. Give P(A given B) as a number.",
             "2/5", "The denominator is the probability of the event you already know happened.",
             "Divide 0.12 by 0.30 to get 0.4, equivalently 2/5 or 40%."),
            ("topic-5", "Of 36 flagged units, 9 are defective. Five other defective units were unflagged. What fraction of the flagged units are defective?",
             "1/4", "Identify the group named after 'of' in the final question.",
             "Among the 36 flagged units, 9 are defective. The fraction is 9/36, or 1/4."),
            ("topic-5", "Suppose P(A) is 0.50, P(B) is 0.40 and P(A and B) is 0.10. Give P(B given A) as a number.",
             "1/5", "Identify the event after 'given' before selecting the denominator.",
             "Use P(A) because A is the condition. The calculation is 0.10 divided by 0.50, which is 0.20."),
        ],
        "items": [
            ("topic-2", "Which statistic is most resistant to one unusually high salary?", ["Arithmetic mean", "Median", "Maximum"], 1, "Think about whether changing the largest value shifts the middle rank.", "The median is based on the middle rank. An already highest value can increase without moving that rank."),
            ("topic-3", "Which denominator gives the usual unbiased sample variance for n observations?", ["n", "n + 1", "n − 1"], 2, "The sample mean has already used one degree of freedom.", "The residuals around the sample mean sum to zero, leaving n − 1 degrees of freedom."),
            ("topic-5", "Assuming P(A) is positive, which denominator goes in the formula for P(B given A)?",
             ["P(B)", "P(A)", "P(A and B)"], 1, "Which event determines the group you are looking within?",
             "The condition is A, so the denominator is P(A). The intersection belongs in the numerator."),
        ],
    },
    {
        "title": "UPSC · Indian Polity",
        "outline": """# Constitutional government
## Parliamentary accountability
## Distribution of legislative powers
## Money Bills
## Ordinary Bills and joint sitting
## Constitutional amendments
# Rights and institutions
## Equality and reasonable classification
## Constitutional remedies
## Election administration
## Local government
## Audit and legislative scrutiny
""",
        "reading": (CURRICULUM / "polity.md").read_text(encoding="utf-8"),
        "url": "https://legislative.gov.in/constitution-of-india/",
        "revision": "v4",
        "replaces": "v3",
        "essays": [
            (
                "topic-4",
                "Compare the Rajya Sabha's role when considering an ordinary bill and a Money Bill in about 120 words.",
                "Start by distinguishing the normal passage rule from the special Money Bill procedure.",
                "An ordinary bill generally needs agreement of both Houses under Article 107. "
                "In some deadlocks, Article 108 permits a joint sitting. A Money Bill follows Article 109. "
                "It is introduced in the Lok Sabha. The Rajya Sabha may recommend amendments and has fourteen days to return it. "
                "The Lok Sabha may accept or reject these recommendations. If the bill is not returned within that period, "
                "it is deemed passed in the form adopted by the Lok Sabha. The joint sitting procedure does not apply to a Money Bill.",
                [
                    ("Ordinary bill procedure", "Describe bicameral agreement and explain the joint sitting provision for eligible deadlocks.", "Ordinary Bills and joint sitting"),
                    ("Special Money Bill procedure", "Give the fourteen-day window, the recommendation role and the Lok Sabha's decision power.", "Money Bills"),
                ],
            ),
            (
                "topic-9",
                "Explain the difference between writ jurisdiction under Articles 32 and 226 in about 100 words.",
                "Compare the court involved and the rights each provision can protect.",
                "Article 32 guarantees the right to move the Supreme Court for enforcement of fundamental rights. "
                "Article 226 empowers High Courts to issue writs for the enforcement of fundamental rights and for other purposes. "
                "A High Court can therefore consider a writ involving a legal right beyond the scope of Article 32. "
                "The availability of relief depends on jurisdiction and the facts and procedure of the case.",
                [
                    ("Forum and scope", "Identify the Supreme Court under Article 32 and High Courts under Article 226, and distinguish their scope.", "Constitutional remedies"),
                    ("Practical consequence", "Explain why Article 226 may reach other legal rights and mention jurisdiction.", "Constitutional remedies"),
                ],
            ),
        ],
        "items": [
            ("topic-2", "To which House is the Council of Ministers collectively responsible?", ["Lok Sabha", "Rajya Sabha", "Both Houses jointly"], 0, "Look at the institution called the House of the People.", "Article 75(3) names the House of the People, known as the Lok Sabha."),
            ("topic-2", "In this provision, what does the word 'collectively' describe?",
             ["A joint vote by the two Houses", "The ministry's accountability as a body", "A separate election for each minister"], 1,
             "Identify the group on which the provision places responsibility.",
             "Article 75(3) makes the Council of Ministers accountable as a body."),
            ("topic-2", "Rajya Sabha members question a minister about government business. What does this imply for the ministry's confidence relationship?",
             ["The relationship transfers to the Rajya Sabha", "The Council now needs the confidence of both Houses",
              "Scrutiny can occur in the Rajya Sabha while the confidence relationship stays with the Lok Sabha"], 2,
             "Distinguish parliamentary scrutiny from the confidence relationship.",
             "The Rajya Sabha may scrutinize government business. Article 75(3) places collective responsibility with the Lok Sabha."),
            ("topic-2", "Which provision establishes the Union Council of Ministers' collective responsibility to the House of the People?",
             ["Article 75(3)", "Article 109", "Article 246"], 0, "Look for the provision about the Union Council of Ministers.",
             "Article 75(3) establishes collective responsibility to the House of the People."),
            ("topic-3", "Where are the Union, State and Concurrent Lists set out?", ["Third Schedule", "Seventh Schedule", "Tenth Schedule"], 1, "Find the schedule linked to Article 246 and legislative subjects.", "The Seventh Schedule contains all three legislative lists."),
            ("topic-3", "Which pairing gives the general allocation of defence and public order in the Seventh Schedule?",
             ["Defence in the State List and public order in the Union List", "Both in the Concurrent List",
              "Defence in the Union List and public order in the State List"], 2, "Compare the national defence entry with the public-order entry.",
             "Defence is listed for the Union. Public order is in the State List, subject to the qualifications in the Constitution."),
            ("topic-3", "Which legislatures generally have power to legislate on matters in the Concurrent List?",
             ["Parliament and state legislatures", "Parliament only", "State legislatures only"], 0,
             "Consider what 'concurrent' says about the distribution of legislative power.",
             "Article 246 provides concurrent lawmaking powers to Parliament and state legislatures for List III."),
            ("topic-3", "Which article addresses certain conflicts between parliamentary and state laws on Concurrent List matters?",
             ["Article 109", "Article 254", "Article 324"], 1, "Look for the provision on conflicts in the legislative powers reading.",
             "Article 254 addresses these conflicts and includes a provision for a state law receiving presidential assent."),
            ("topic-4", "How long can the Rajya Sabha hold a Money Bill before the constitutional procedure treats it as passed?", ["Seven days", "Fourteen days", "Thirty days"], 1, "Look for the deadline in the procedure under Article 109.", "Article 109 allows fourteen days for the Rajya Sabha to return the Money Bill with recommendations."),
            ("topic-4", "In which House may a Money Bill be introduced?",
             ["Rajya Sabha", "Either House", "Lok Sabha"], 2, "Review the first step of the special procedure.",
             "Article 109 provides for introduction in the Lok Sabha."),
            ("topic-4", "The Rajya Sabha returns a Money Bill with recommended changes. What options does the Lok Sabha have?",
             ["It must accept every change", "It may accept or reject the recommendations", "It must refer the bill to a joint sitting"], 1,
             "Distinguish a recommendation from a binding amendment.",
             "The Lok Sabha can accept or reject the Rajya Sabha's recommendations."),
            ("topic-4", "Which article lays out the special procedure for passing a Money Bill?",
             ["Article 109", "Article 110", "Article 108"], 0, "Distinguish the procedure from the definition and the joint-sitting rule.",
             "Article 109 sets the special procedure. Article 110 defines Money Bills."),
        ],
    },
]


def key(title):
    return uuid5(NAMESPACE_URL, f"universal-tutor:demo:{title}")


def seed():
    editions = [key(demo["title"] + ":" + demo.get("revision", "v2")) for demo in DEMOS]
    with transaction() as db:
        owner = key("owner")
        db.execute("INSERT INTO learners(id,token_hash) VALUES (%s,%s) ON CONFLICT DO NOTHING", (owner, digest(uuid4().bytes)))
        for demo in DEMOS:
            pack = key(demo["title"])
            version = key(demo["title"] + ":" + demo.get("revision", "v2"))
            db.execute("INSERT INTO packs(id,owner,title,public) VALUES (%s,%s,%s,true) ON CONFLICT DO NOTHING", (pack, owner, demo["title"]))
            db.execute("SELECT id FROM packs WHERE id=%s FOR UPDATE", (pack,))
            if db.execute("SELECT 1 FROM versions WHERE id=%s", (version,)).fetchone():
                continue
            db.execute("INSERT INTO versions(id,pack,edition,language,outline,index_key,parser_key) VALUES (%s,%s,%s,'English','[]',%s,%s)",
                       (version, pack, EDITION, INDEX_KEY, PARSER_KEY))
            files = [
                {"title": title, "filename": file_name, "sha": save_original(demo[scope].encode("utf-8")),
                 "scope": scope, "effective": None, "expires": None,
                 "url": demo["url"] if scope == "reading" else None}
                for scope, title, file_name in [
                    ("outline", "Pilot outline", "syllabus.md"),
                    ("reading", demo["title"] + " · Study notes", "study-notes.md"),
                ]
            ]
            db.execute("INSERT INTO imports(id,version,files) VALUES (%s,%s,%s)", (version, version, Jsonb(files)))
    deadline = monotonic() + 120
    while monotonic() < deadline:
        if run_once(editions):
            continue
        with transaction() as db:
            jobs = db.execute("SELECT status FROM imports WHERE version=ANY(%s::uuid[])", (editions,)).fetchall()
        if not any(job["status"] in {"queued", "running"} for job in jobs):
            break
        sleep(1)
    with transaction() as db:
        for demo in DEMOS:
            version = key(demo["title"] + ":" + demo.get("revision", "v2"))
            job = db.execute("SELECT status,notes FROM imports WHERE version=%s FOR UPDATE", (version,)).fetchone()
            if job["status"] == "published":
                continue
            if job["status"] != "review":
                raise RuntimeError(f"Demo indexing failed: {job['notes']}")
            for skill, prompt, choices, answer, hint, explanation in demo["items"]:
                db.execute("INSERT INTO items(id,version,skill,prompt,choices,answer,hint,explanation) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                           (uuid4(), version, skill, prompt, Jsonb(choices), answer, hint, explanation))
            for skill, prompt, answer, hint, explanation in demo.get("numeric_items", []):
                db.execute("""
                    INSERT INTO items(id,version,skill,prompt,choices,answer,hint,explanation,numeric_key)
                    VALUES (%s,%s,%s,%s,'[]',-1,%s,%s,%s)
                """, (uuid4(), version, skill, prompt, hint, explanation,
                      Jsonb({"value": answer, "absolute_tolerance": "0"})))
            for skill, prompt, hint, exemplar, standards in demo.get("essays", []):
                criteria = [
                    Criterion(title=title, standard=standard, source_title=demo["title"] + " · Study notes", locator=locator)
                    for title, standard, locator in standards
                ]
                db.execute("""
                    INSERT INTO items(id,version,skill,prompt,choices,answer,hint,explanation,essay_rubric)
                    VALUES (%s,%s,%s,%s,'[]',-1,%s,%s,%s)
                """, (uuid4(), version, skill, prompt, hint, exemplar, Jsonb(bind_rubric(db, version, criteria))))
            db.execute("UPDATE imports SET status='published' WHERE version=%s", (version,))
            prior = key(demo["title"] + ":" + demo["replaces"])
            db.execute("UPDATE packs SET active=%s WHERE id=%s AND (active IS NULL OR active=%s)",
                       (version, key(demo["title"]), prior))


if __name__ == "__main__":
    start()
    try:
        seed()
    finally:
        pool.close()
