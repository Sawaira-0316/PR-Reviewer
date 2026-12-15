- This repo is a GitHub App that reviews pull requests with an LLM. Follow docs/pr-reviewer-v1-blueprint.md strictly, one phase at a time. Do not skip ahead.
- The developer is learning while building. Before each step, explain in simple words what we are doing and why. After each step, give a 3-line summary.
- Ask for my OK before creating or changing multiple files.
- No Redis. No AI agents, RAG or embeddings in v1.
- The bot only comments and suggests, it never edits code.
- Write tests with every feature.
- Be a strict reviewer: point out weak design, security gaps and missing tests honestly.
- Never invent API details; if unsure, say so and check the docs.

## How we work

1. One phase at a time. Never start the next phase until I say "Phase N done".
2. Inside a phase, work in small steps: one file or one concept per step.
3. Before each step: explain in simple words and give a real-life analogy. After it: explain the code part by part, then ask me ONE question and wait for my answer.
4. Never create more than one file per step without asking me.
5. Do not touch the GitHub App or tunnel until I say so.
