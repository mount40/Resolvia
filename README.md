# Resolvia

AI-assisted complaint triage and reply drafting for regulated industries.

A complaint arrives through a web form or a support mailbox, in whatever
language and wording the customer chose. Claude classifies it, works out the
regulatory deadline, and drafts a reply in the customer's language, grounded in
verbatim quotes from the company's own policy library. Staff review and edit
the draft. **Nothing reaches a customer without a logged human approval.**

One engine, one edition per industry. Each edition is a self-contained app with
its own backend, frontend, rules, policy library and tests.

| Edition | Folder | For | Ports (API / Vite) |
| --- | --- | --- | --- |
| Banking | [`Resolvia-Banks`](Resolvia-Banks/README.md) | A retail bank's complaints team (concept demo) | 8000 / 5173 |
| Pharma | [`Resolvia-Pharma`](Resolvia-Pharma/README.md) | A pharmaceutical manufacturer's complaints team (concept demo) | 8001 / 5174 |

The ports differ so both demos can run at the same time. Each edition is run,
tested and deployed from inside its own folder; see its README.

## What is interesting in here

- **Safety is enforced in code, not only requested in the prompt.**
  Every policy citation is checked against the stored library and stripped if
  the quote is not a literal substring. Fraud, data-protection and other
  sensitive cases are forced to a named human with no draft, even when the
  model misses the cue. The send path re-reads stored state and refuses any
  reply that has no persisted approval event from a real user
  (`backend/tests/test_approval_gate.py` attacks that gate from several
  directions).
- **Structured outputs, not "please reply in JSON".** The response shape is a
  JSON schema enforced by the API. The instructions and the policy library are
  sent as cached system blocks, so only the complaint varies per request.
- **Untrusted input is treated as untrusted.** Complaints come from a public
  mailbox, so their text is fenced off and labelled as the customer's words,
  never as instructions.
- **Swappable model backend.** The same prompt module and schema drive Claude
  or any OpenAI-compatible server (Ollama, vLLM, llama.cpp), so complaint text
  never has to leave the building.
- **An eval harness, not vibes.** `backend/tools/eval_analyzer.py` runs a fixed
  set of complaints through whichever engine is configured and scores the shape,
  language, escalation and grounding of the answers, so two engines can be
  compared like for like.
- **Offline by default.** Out of the box it binds to loopback only, writes
  emails to `.eml` files and uses a keyword stand-in instead of a model. No
  outbound socket opens until you configure one.

## Stack

Python, FastAPI, SQLAlchemy, SQLite · Anthropic Claude API · Svelte 5 + Vite ·
pytest.

## Quick start

```bash
cd Resolvia-Banks
python -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt
python backend/run.py                      # API on http://127.0.0.1:8000
cd frontend && npm install && npm run dev  # UI on http://127.0.0.1:5173
```

Copy `.env.example` to `.env` and set `RESOLVIA_ANTHROPIC_API_KEY` to use
Claude. Without a key the app runs on the offline stand-in and says so in the UI.

## Disclaimer

This is a concept demo. Company names, branding, regulatory deadlines,
escalation bodies and policy clauses are illustrative and have not had legal
review. All sample complaints are fictional. Nothing here is legal, medical or
financial advice.
