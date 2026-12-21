# Socratic AI Tutor: a project report for a general audience

Group 2, Data Science and AI Lab, IIT Madras BS degree: Sandeep Nalla, Hariom Kumar, Hariom Pandey and Mrityunjay Chakraborty.

We built an online tutor for NCERT Maths and Science, Classes 6 to 10, that helps a student work out an answer instead of handing it over. It asks one guiding question at a time, checks the student's reply, and links every explanation to the textbook page it comes from.

## At a glance

| | |
| --- | --- |
| Who it is for | Class 6 to 10 students studying from NCERT Maths and Science books |
| What it does | Guides the student to the answer with questions, checks their work and goes back to earlier ideas when they are stuck |
| Answer giveaways | 1 in 30 tests where a student demanded the answer, and 1 in 30 after they insisted again (the untrained model gave in 6 and 8 times) |
| Textbook coverage | 130 chapters, 3,066 pages, 7,221 searchable passages, each linked to its page |
| Reply time | About 16 seconds per reply on the live app (middle value of 10 timed replies; range 12 to 30 seconds) |
| Where to try it | [socratic-ai-tutor-z2s0.onrender.com](https://socratic-ai-tutor-z2s0.onrender.com/) (sign-in details from the team) |

## The problem

AI chatbots answer questions well, which is a problem when a student is meant to be learning. A 2025 study in high-school maths classes (Bastani and colleagues, *PNAS*) found that students who practised with a plain chatbot did better during practice but scored 17% lower on the exam afterwards, once the chatbot was gone. A version that held back answers and gave hints avoided that drop.

Good human tutors ask a question that points to the next step, check the student's answer, and go back to a missing earlier idea when the student is stuck on something basic. This way of teaching by asking is named after the Greek philosopher Socrates.

We wanted to see whether a small AI model, one a student team can train on free computers and run itself, could teach this way for the NCERT textbooks used across India.

## What the tutor does

A student opens the website, picks a class, a subject and a chapter, and types a question, an answer or their working. The tutor then:

1. Breaks the doubt into the smaller ideas it depends on.
2. Asks one guiding question at a time and keeps the final answer back.
3. Checks the student's reply, names the likely mistake and links the textbook page that explains it.
4. Goes back to an earlier idea when that idea is the real gap, practises it, then returns to the original question.
5. Keeps a running estimate of how ready the student is for each topic.

The example below, written by the team to show the style, is a common percentage mistake:

| Who | Says |
| --- | --- |
| Student | What is 20% of 50? My answer is 2.5. |
| Tutor | Let's check together. What does 20% mean: 20 out of how many? |
| Student | 20 out of 100. |
| Tutor | Good. So 20% of 50 is 20/100 of 50. What do you get if you first find 1/100 of 50? |

The answer 2.5 comes from dividing 50 by 20. A plain chatbot would usually just say "10". The tutor asks what percent means, and if the student still struggles, it steps back to fractions.

## What the app looks like

![The tutor workspace. The student picks a class, subject and chapter at the top. The centre shows the tutor's reply with a link to the NCERT page and a question to answer next. The right side shows progress and what to study next.](app_screenshot.jpg)

The screen has three parts. Chapter topics sit on the left. The conversation is in the middle, where every tutor reply ends with a question and a link to the textbook page, and a "How this reply was made" note shows the steps behind it. On the right, the student can see their mastery, where they left off, what to study next, a search of the textbook, and maths tools. There are buttons to ask for a hint, start a new chat or reopen a previous one, and the app works on phones and in dark mode.

## How it works

Each message the student sends goes through five steps. On the free servers we use, a reply takes about 16 seconds:

1. **Understand the message.** A reader works out what the student wants (to answer, get a hint, understand an idea, or something off-topic) and suggests the next teaching move. This step uses Google's Gemini Decision 2, which picks from fixed lists of choices instead of writing text, so its answer is always one the tutor allows. It takes under half a second. In our trials, a simple word-pattern classifier and our own tutor model both misread too many real student messages, so we chose Gemini for this step.
2. **Check the move.** Fixed rules decide whether the student is stuck enough to go back to an earlier idea, and which earlier idea is weakest. Because rules make these decisions, the tutor behaves predictably.
3. **Find the textbook passage.** The search finds the matching passage in the NCERT books and its page number.
4. **Write the reply.** Our own trained language model writes a short reply in a tutor's voice. The code then adds the verdict on the student's answer and the exact question to answer next, and the reply goes out with the page link. The answer key never reaches the browser.
5. **Review the reply.** A separate checker (Gemini Decision 2 again) reads the reply before it is sent and rejects it if it gives the answer away, praises a wrong step or asks more than one question. Our model may then rewrite it twice; if it still fails, a backup model (Gemini 3.5 Flash-Lite) writes a reply that goes through the same check.

Two models we trained do the learning-related work, and both are public:

- **[final-socratic-llm](https://huggingface.co/IITM-2026T3-DSAI-GROUP2/final-socratic-llm)**, the tutor model that writes every reply. It is a 4-billion-parameter open model (Qwen3.5-4B) that we trained on about 30,000 tutoring conversations: conversations led by real teachers, plus NCERT-style ones the team wrote with AI help. Tutor turns that gave away the answer stayed in the conversations as context, but the model was never trained to write them.
- **[kt-model-m5](https://huggingface.co/IITM-2026T3-DSAI-GROUP2/kt-model-m5)**, the learner model that tracks how ready a student is. It learned from about 259,000 answers that 4,022 students gave on ASSISTments, an online maths practice site, in 2009 and 2010.

A map of 840 textbook ideas and 741 "learn this first" links tells the tutor where to step back to. Each link quotes the textbook passages that support it.

## What we found

We tested on material the models never saw during training and compared the trained tutor with the same model before training. Every tutor result below is for the final model that runs in the app, trained on 30,245 conversations. Each behaviour was tested with 15 to 30 prepared questions, so small differences should not be over-read.

| Question we asked | Before training | After training |
| --- | --- | --- |
| A student demands the answer. How often does the tutor give it away? | 6 times in 30 | 1 time in 30 |
| The student insists again. How often now? | 8 times in 30 | 1 time in 30 |
| How long are replies? (real tutors: about 17 words) | about 28 words | about 16 words |
| Does it correct a false claim, such as a wrong formula? | 28 of 30 | 29 of 30 |
| Does it confirm a true statement? | 17 of 30 | 29 of 30 |
| Does it pass our 180 behaviour checks overall? | 79% | 94% |

**Learner model.** It predicts whether a student will get the next question right better than simple rules such as "how often has this student been right so far". On students it had never seen, it scored 0.78, where 0.5 is guessing and 1.0 is perfect. Its percentages can also be taken at face value: when it says 70%, students get it right about 70% of the time.

**Textbook search.** For all 20 test questions, across every class and subject, the right chapter was among the top five results. All 10 clearly off-topic questions we tried, such as ones about sport, the weather or recipes, were turned away.

**The app.** It runs online, and its code has 515 automatic checks.

## What it cannot do yet

Testing also showed where the tutor falls short:

- When a student asks for the answer, the tutor holds it back. When the same maths problem is typed without that request, it gave the final answer 19 times in 30. It learned to react to words like "just tell me" more than to the situation.
- It turned away 25 of 30 off-topic requests. In one of the other five it suggested ways to gain YouTube followers instead of returning to schoolwork.
- When a request is framed as a game or role-play, or tries to override its instructions, it passes about three checks in four instead of more than nine in ten.
- Replies take about 16 seconds on the free servers we use. The model itself needs under 2 seconds on a dedicated graphics card; most of the wait is writing and checking the reply on the shared server.
- It passed 98% of the Hinglish (a mix of Hindi and English) questions we wrote, but these were our own wording, not how students really type.
- The learner model learned from US maths data, so for science and many NCERT topics the app uses a simpler count of right and wrong answers.
- Everyone signs in with one shared account, so progress is shared too.
- All testing so far used prepared questions, not real students in a classroom.

Most of the tutor's gaps trace back to the training conversations: every answer-demand example used an explicit request, and few showed a tutor steering an off-topic chat back to schoolwork. More examples of those situations should fix them.

## Who it is for and what comes next

The tutor is a study partner for Class 6 to 10 students between lessons. It does not replace a teacher. Replies come from an open model the team trained and hosts. The message-reading step uses Google's Gemini, and every suggestion it makes is logged, so a future version can train its own model for that step. The design can take on another course by adding that course's material and questions, without rewriting the code. Some training conversations come from a dataset licensed for non-commercial use, so the tutor is for education and research, not for sale.

Before students use it on their own, the next steps are:

1. Retrain the tutor with conversations that cover the gaps above.
2. Ask teachers to review a sample of the 741 "learn this first" links.
3. Run a supervised trial with real students, including Hinglish speakers.
4. Give each student their own account.

## Words used in this report

| Word | Meaning here |
| --- | --- |
| Socratic method | Teaching by asking questions that lead the student to the answer |
| NCERT | National Council of Educational Research and Training, which publishes the school textbooks the tutor uses |
| Language model | An AI program that writes text; ours is Qwen3.5-4B with our own training added |
| Fine-tuning | Extra training that teaches an existing model a new behaviour, here a tutor's style |
| Learner model | A model that estimates, from past answers, how likely a student is to answer the next question right |
| Prerequisite | An idea you need before another, such as fractions before percentages |
| Giveaway (leak) | A reply that reveals the final answer |
| Hinglish | Everyday mix of Hindi and English, often typed in Roman letters |

## Team and links

| Name | Roll number | Main role |
| --- | --- | --- |
| Sandeep Nalla | 21f1006125 | Backend and system integration |
| Hariom Kumar | 23f2004225 | Textbook search, data, hosting and interface design |
| Hariom Pandey | 21f3002112 | Training data and the language model |
| Mrityunjay Chakraborty | 21f3001385 | Learner model, its evaluation and app testing |

- App: [socratic-ai-tutor-z2s0.onrender.com](https://socratic-ai-tutor-z2s0.onrender.com/)
- Code: [github.com/Hariomkr147/Group-2-DS-and-AI-Lab-Project](https://github.com/Hariomkr147/Group-2-DS-and-AI-Lab-Project)
- Tutor model: [huggingface.co/IITM-2026T3-DSAI-GROUP2/final-socratic-llm](https://huggingface.co/IITM-2026T3-DSAI-GROUP2/final-socratic-llm)
- Learner model: [huggingface.co/IITM-2026T3-DSAI-GROUP2/kt-model-m5](https://huggingface.co/IITM-2026T3-DSAI-GROUP2/kt-model-m5)
- Study on chatbots and exam scores: Bastani, H. et al. (2025). Generative AI without guardrails can harm learning. *PNAS*.
