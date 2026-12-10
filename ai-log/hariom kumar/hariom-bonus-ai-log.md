# universal-tutor-bonus (2026-12-10)

## Prompts

1. Help prepare the Indian Polity textbook for retrieval and fix the cited hint for the 42nd Amendment in Appendix IV.
2. Add new and previous chats, use our fine-tuned 4B model, and keep the app limited to Linear Algebra and Indian Polity.
3. Test the supplied Linear Algebra examples and exam paper on Hugging Face. Fix missing hints, verification failures, and the 35B fallback.
4. Audit the final app, fix reproducible issues, and rerun the checks.

## Links

- [Universal AI Tutor (Study Desk)](https://21f1006125-universal-study-desk.hf.space/)
- [Group 2 fine-tuned tutor model](https://huggingface.co/IITM-2026T3-DSAI-GROUP2/final-socratic-llm)

## Tools and packages

- OpenAI Codex (GPT-6), Python, PyMuPDF, React, and Playwright.
- Hugging Face Spaces for deployment, Supabase (PostgreSQL) for retrieval and chat storage, and Gemini Decision 1 for checking generated hints.

## What the AI did

- Helped debug textbook retrieval and implement cited hints and reading steps in the tutor. Removed the 35B fallback and tested the group's fine-tuned 4B model in both subjects.
- Helped implement saved chats. The final audit fixed text loss while a new chat was opening and corrected how partial practice hints count toward mastery.
- Transcribed the 33 scored exam questions from the PDF and automated the live retest. The final build passed 93 local tests and 50 live question checks.

## Notes

- I set the two-subject scope, chose the group's model, reported failures from the live app, and supplied the example questions and exam paper. I used AI assistance for the specific fixes and checks listed above.
- The 4B model is part of the app's tutoring feature. This log records AI assistance used during development and testing.
- The final audit covered normal learner use. Peak-load capacity remains unmeasured.
