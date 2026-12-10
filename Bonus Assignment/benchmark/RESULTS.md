# Bonus Assignment evaluation evidence

These development runs predate the submission packaging pass. The report gives the scope and limitations of each result. Generated replays and local recordings belong under `benchmark/results/` when you rerun the tools.

| Check | Recorded result | Evidence |
| --- | --- | --- |
| Geology ingestion | 31 passages and 25 proposed topics. An editor published 24 topics after removing a spurious entry. The original PDF download matched the uploaded bytes. | [Import](evidence/geology-onboarding.json) |
| Geology retrieval | All required evidence in the top five improved from 5/6 to 6/6 after multipart retrieval. The recorded live Ask turn used reading links while the model was unavailable. | [Initial run](evidence/geology-onboarding.json) · [Multipart rerun](evidence/geology-multipart.json) |
| Astronomy onboarding | Five nested topics, one diagram-only page recovered in review, and a byte-matched original. All six development turns matched their accepted routes. The three answerable Ask turns included all expected citations. | [Astronomy](evidence/astronomy-live-onboarding.json) |
| Hosted retrieval | 26/26 draft queries found all required evidence in the top five, including 5/5 Hindi queries. Warm retrieval p95 was 850.6 ms at concurrency 10. | [Hosted retrieval](evidence/hosted-retrieval-unicode-regression.json) |
| Learner library | On a clean database, two seed runs left two published editions. The committed evidence covers desktop and phone citation access, plus selection, pinning and original-file access for a third pack. | [Fresh setup](evidence/fresh-preloaded-setup.json) · [Browser checks](evidence/preloaded-library-browser.json) · [Third pack](evidence/third-preloaded-pack-smoke.json) |
| Knowledge tracing | On 25,454 learner-held-out ASSISTments responses, calibrated pooled BKT reached 0.18581 Brier loss versus 0.19012 for the fitted Beta baseline and 0.21197 for the fixed app parameters. | [Calibration run](evidence/kt-calibration-assistments.json) |
| Provider capacity | A ten-learner, 20-turn staged replay returned six checked answers and 14 cooldown responses. First progress was 228.1 ms p95. | [Paced replay](evidence/v12-paced-study-session.json) |

Geology materials were adapted for the recorded run under the MIT OpenCourseWare terms. Original course materials and raw learner records are outside the submission. [MIT lecture notes](https://ocw.mit.edu/courses/12-001-introduction-to-geology-fall-2013/pages/lecture-notes-and-slides/) · [MIT OCW terms](https://ocw.mit.edu/pages/privacy-and-terms-of-use/)

See [operations](../docs/OPERATIONS.md#model-and-benchmark) for replay, blind review and holdout commands. See the [technical report](../Report.md) for the distinction between these historical runs and submission verification.
