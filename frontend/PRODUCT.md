# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Indian school students in Classes 6 to 10 studying NCERT maths and science, usually on their own at a desk or on a phone, stuck on a textbook question or a concept. The deployed app runs on a shared project sign-in for the IIT Madras BS Data Science and AI Lab (Group 2) evaluation, so teammates and evaluators are also users.

## Product Purpose

A Socratic tutor that guides a learner through a problem with questions, hints and prerequisite checks instead of giving the final answer, grounded in the NCERT textbook. Success is the learner reaching the answer themselves and their mastery rising.

## Positioning

The tutor never hands over the answer: it asks the next question, backtracks to a missing prerequisite, and cites the NCERT page it is drawing on. Replies come from the team's own fine-tuned Socratic model, with a knowledge-tracing model tracking mastery per concept.

## Operating Context

Textbook study is scoped by class, subject and chapter. Course packs add practice and diagnostic sets. Each reply can show the pipeline steps that produced it (guardrails, classifier, retrieval, learner model, reply). Maths renders with KaTeX.

## Capabilities and Constraints

- React 18 + Vite single page, served by FastAPI; no CSS framework.
- Playwright tests in `tests/learner.spec.js` find controls by accessible names; labels and roles are part of the contract.
- Sign-in, sessions and assessments persist per browser tab (sessionStorage).

## Brand Commitments

- Name: NCERT Socratic Tutor. Credit line: IIT Madras BS · Group 2.
- Visual direction chosen by the team (Dec 2026): "Bright classroom": clean white, saturated teal for actions with a marigold highlighter accent, a friendly rounded sans, energetic but readable for Class 6 to 10 learners. Light and dark themes both supported.

## Evidence on Hand

No testimonials, usage numbers or school partnerships. Do not invent any. Sample conversations on marketing surfaces must be labelled as samples.

## Product Principles

1. Questions before answers: the interface never makes the answer feel one click away.
2. Show the source: every textbook claim links back to its NCERT page.
3. Calm focus: one primary action per area; motion only reports state.
4. Readable on a cheap phone: fast, no sideways scroll, 44px touch targets.

## Accessibility & Inclusion

WCAG 2.1 AA contrast in both themes, full keyboard use, reduced-motion support. Young readers: plain words, 16px minimum body text.
