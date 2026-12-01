# Resolvia — Pharma Complaint Aide

AI-assisted complaint triage and response drafting for the complaints team of
a Bulgarian pharmaceutical manufacturer, built as a concept demo. It is
the pharma edition of Resolvia; the banking edition lives next to it in
`../Resolvia-Banks`, and the two share the same engine.

The regulatory deadlines, escalation bodies and policy clauses are illustrative
and have not had legal, regulatory or pharmacovigilance review. They are not
any real company's SOPs. Nothing here is legal or medical advice.

### What is different from the banking edition

| | Banking | Pharma (this one) |
| --- | --- | --- |
| Complainants | Retail bank customers | Patients, caregivers, pharmacists, physicians, pharmacies and wholesalers |
| Categories | Card disputes, payment delays, fees, mis-selling, fraud | Adverse reactions, quality defects, packaging/labelling, suspected falsified medicines, availability, orders and invoices |
| Forced to a human | Data protection, fraud | Data protection, **adverse events**, **suspected falsified medicines** (enforced in code); medical-advice requests and cold-chain failures (prompt and offline engine); potentially critical defects (prompt only) |
| Clocks | PSD2 14 days / 35 business days | Pharmacovigilance day 0: **1 day** internal hand-off, **15 days** serious-case reporting ceiling; quality 30 days; general 30 days |
| Escalation | ПКПС, КЗП | ИАЛ (Bulgarian Drug Agency), КЗП |
| Reference | `BG-SPH-YYYY-NNNN` | `BG-SPH-YYYY-NNNN` |
| Ports | API 8000, Vite 5173 | API **8001**, Vite **5174**, so both demos can run at once |

The safety-critical difference is pharmacovigilance. Any hint that a person had
a reaction after taking a product — however mild, however buried in a complaint
about a cap or a price — makes the case Pharmacovigilance's, and so do the
special situations that are reportable with nobody harmed: lack of effect,
overdose, medication error, a child taking the product, exposure in pregnancy
or breastfeeding. The complaint text is scanned for these cues independently of
the model, so a model that misses one cannot route the case to a draft.

- **Backend** — Python, FastAPI, SQLAlchemy, SQLite.
- **Frontend** — Svelte 5 (runes) built with Vite. The whole UI, public and
  admin, is one Svelte app.

---

## What it does

A complaint arrives — through the public form, or into a support mailbox in
whatever wording and language the customer chose. **Claude reads it and writes
the reply**, grounded in a policy library it must quote verbatim, in the
customer's own language, under explicit legal and ethical constraints. The
service classifies the case, computes the applicable regulatory deadline, and
routes anything sensitive to a named human instead of drafting at all. Staff
review and edit in an admin panel. **Nothing reaches the customer without a
logged human approval**, and the approved reply is emailed to the address the
complainant supplied.

### Everything is offline by default

Nothing goes online unless you configure it to. Out of the box:

| Concern | Default | To change |
| --- | --- | --- |
| HTTP binding | `127.0.0.1` only; startup **refuses** a non-loopback host | `RESOLVIA_ALLOW_PUBLIC_BIND=true` |
| Access control | None — anything that can reach the port can use the app | `RESOLVIA_ACCESS_PASSWORD=...` (see [Locking the whole app](#locking-the-whole-app)) |
| Complaint analysis | Offline keyword stand-in — see the warning below | set `RESOLVIA_ANTHROPIC_API_KEY` |
| Outbound email | `.eml` files written to `backend/var/outbox`, recorded as `simulated` | `RESOLVIA_EMAIL_OUTBOUND_BACKEND=smtp` + host |
| Inbound email | `.eml`/`.json` files read from `backend/var/maildrop` | `RESOLVIA_EMAIL_INBOUND_BACKEND=imap` + host |
| Email approvals | Disabled | `RESOLVIA_ALLOW_EMAIL_APPROVALS=true` |

No outbound socket is opened on any code path until one of those is changed.
`GET /api/health` reports which analyzer is live and whether it uses the network.

> **The analyzer default is a development convenience, not the product.**
> Without an API key the app falls back to keyword classification and *fixed
> template* holding replies — it does not write a response to what the customer
> actually said. The status pill reads `fallback — templated drafts` and the
> System page carries a warning whenever this is the case. Set a key before
> using it on real complaints.

---

## Running it

### 1. Backend

```bash
python -m venv .venv
.venv\Scripts\activate           # Windows;  source .venv/bin/activate elsewhere
pip install -r backend/requirements.txt
python backend/run.py
```

Serves on <http://127.0.0.1:8001>, with API docs at `/docs`. On first start it
creates `backend/var/resolvia.db`, seeds the six default policy clauses and
four demo accounts. For a populated dashboard, run
`python backend/tools/seed_demo.py --reset` with the backend stopped.

### 2. Frontend

Requires Node.js 18+ (`node --version`). Install from <https://nodejs.org>.
Built and verified here on Node 24.21 / npm 11.19.

```bash
cd frontend
npm install
npm run dev          # Vite dev server on http://127.0.0.1:5174, proxying /api
```

For a single-process setup, build instead — FastAPI then serves the bundle
itself and the Vite server is not needed:

```bash
cd frontend && npm run build     # writes frontend/dist
python backend/run.py            # the whole app on http://127.0.0.1:8001
```

### Demo accounts

Password `resolvia-demo` (`RESOLVIA_SEED_DEMO_PASSWORD`).

| Address | Role | Can do |
| --- | --- | --- |
| `agent@resolvia.invalid` | Complaints agent | Triage, edit drafts, route to compliance |
| `compliance@resolvia.invalid` | Compliance reviewer | **Approve and send replies**, maintain the policy library |
| `dpo@resolvia.invalid` | Data Protection Officer | The only role that can open data-protection cases |
| `admin@resolvia.invalid` | Administrator | Everything |

Set `RESOLVIA_SEED_DEMO_USERS=false` before any real deployment.

---

## Locking the whole app

On loopback the app needs no outer lock. The moment it is reachable by anything
else — a tunnel, a LAN, a VPS — it does, because the public complaint form, the
API docs and the static bundle are all unauthenticated by design.

Set one shared passphrase and **every route** is closed until it is supplied:

```bash
RESOLVIA_ACCESS_PASSWORD=xxxxx-xxxxx-xxxxx-xxxxx
```

Generate one:

```bash
python -c "import sys; sys.path.insert(0,'backend'); \
from app.gate import generate_passphrase; print(generate_passphrase())"
```

Empty — the default — means no gate, so local development and the test suite
are unaffected. Startup logs which state it is in, and `GET /api/health` reports
it under `accessGate`.

With it on, a visitor gets a self-contained passphrase page and nothing else:

| | Without the passphrase |
| --- | --- |
| `/`, `/admin`, `/assets/*` | 401 — passphrase page |
| `/api/public/complaints` | 401 |
| `/api/health` | 401 |
| `/docs`, `/openapi.json` | 401 |

The Svelte bundle sits behind the gate too, so the page is plain server-rendered
HTML — a stranger cannot even see your asset filenames.

**How it holds up.** The cookie is HMAC-signed with a key derived from the
passphrase, so rotating the passphrase immediately invalidates every cookie
already issued; there is no separate revocation step. Wrong guesses are rate
limited to 8 per client per 15 minutes with a global ceiling of 60, and while a
client is locked out even the correct passphrase is refused, so the limiter
cannot be probed for a hit. Behind a proxy the client is taken from
`CF-Connecting-IP` / `X-Forwarded-For`; that header is spoofable, which is why
the global ceiling exists alongside the per-client one.

**It replaces nothing.** Past the gate, the admin API still demands a session
and roles still apply — a complaints agent still cannot approve a reply. The
gate is an outer lock, not an authentication layer.

### Its limitation, plainly

A shared passphrase proves someone knows a secret. It says nothing about *who*
they are. One person forwards it, one screenshot leaks it, and you have no way
to tell — and no way to revoke for one person without rotating for everyone.

If you are exposing this through a named Cloudflare tunnel, **put Cloudflare
Access in front as well**. It is free for up to 50 users, authenticates by email
one-time code or an identity provider, stops unauthenticated traffic at the edge
before it reaches your machine at all, and lets you remove one person's access.
Configure it in Zero Trust → Access → Applications against the tunnel hostname;
no change to this app is needed.

Use both. Access as the front door, this passphrase as defence in depth for the
day the tunnel config is wrong.

---

## A five-minute tour

1. Open <http://127.0.0.1:5174>. Pick a sample from the dropdown, enter any
   email address, tick consent, submit. Note the `BG-SPH-2026-NNNN` reference.
2. Sign in as `compliance@resolvia.invalid`. The dashboard shows the case
   awaiting review.
3. Open it. You get the category and severity chips, the regulatory flags, the
   computed deadline with days-remaining colouring, the policy clause the draft
   is grounded in with a verbatim excerpt, the internal summary, and the
   editable draft.
4. Edit the draft, then **Approve & send**. Confirm. The case moves to *Reply
   sent*, and the message appears in **Mail → Outbox** and as a `.eml` file
   under `backend/var/outbox`.
5. Submit the *Нежелана реакция* sample instead. It is forced to
   `human_required`: no draft is generated, the handoff note sends it to
   Pharmacovigilance within 24 hours and says not to give medical advice, and
   the SLA box shows the 1-day hand-off and the 15-day reporting ceiling.
6. Submit the *Искане по ОРЗД* sample. It is forced to a human as well, and only
   the DPO account can open the case at all.
7. In **Mail → Test harness**, write a message into the maildrop and press
   **Poll inbound now**. It becomes a triaged case.
8. **Audit log** shows every step, attributed and timestamped.

---

## The approval gate

The outline's implementation priority #5 asks for *a hard technical gate
preventing auto_draft cases from sending without a logged human approval*. The
gate is in the send path, not the UI:

- `services/cases.approve_and_send` persists the approval and writes the
  `draft_approved` audit event **before** any transport is touched.
- `services/mail/outbound.send_case_reply` independently re-reads stored state
  and refuses unless the case is `auto_draft`, is not already sent, has a
  non-empty approved body, **and** has a persisted `draft_approved` audit event
  by a real user.
- The API route additionally requires the `case.approve_send` permission and an
  explicit `confirm: true`.

So a new endpoint, a script, or a direct database write that sets the approval
columns will still be refused — there is no approval without the audit record.
`backend/tests/test_approval_gate.py` attacks the gate from each of those
directions, including a whole-database invariant that every `case_reply` ever
sent traces back to an approval event by a named user.

The audit trail orders by a monotonic `seq` column, not by `created_at`. On
Windows `datetime.now()` has ~15 ms granularity, so every event written inside
one request shares a timestamp; ordering by time could not show that the
approval preceded the send it authorised. `OutboundEmail` and `InboundEmail`
carry the same column for the same reason.

Editing a draft after approval, requesting changes, or re-running the analysis
all revoke a pending approval.

## The drafting engine

`RESOLVIA_ANALYZER` selects it:

| Value | Behaviour |
| --- | --- |
| `auto` (default) | Claude when `RESOLVIA_ANTHROPIC_API_KEY` is set; otherwise a model server if one is configured; otherwise the offline stand-in |
| `anthropic` | Always Claude. Fails loudly with no key, so production never silently downgrades |
| `local_rules` | Always the offline stand-in. No network calls |
| `openai_compatible` | Any OpenAI-compatible server: Ollama, vLLM, llama.cpp, LM Studio, or a hosted open-model provider. See [Running it on a model you host yourself](#running-it-on-a-model-you-host-yourself) |

Defaults: `claude-opus-5`, adaptive thinking, effort `high`, 16K max tokens.
All configurable.

**How the request is built** (`services/analyzer/anthropic_llm.py`):

- The response shape is enforced with **structured outputs** — a JSON schema on
  `output_config.format` — so the model cannot return a shape the case service
  does not understand. There is no "please reply in JSON" and no salvage
  parsing.
- The instructions and the whole policy library are sent as **cached** system
  blocks; only the complaint varies per request, so after the first call most
  of the input is billed at the cache-read rate.
- The complaint is fenced in markers and explicitly labelled as the customer's
  words, never as instructions — it arrives from a public mailbox and is
  untrusted input.
- **Adaptive thinking** is on: deciding whether a reply is legally safe is
  exactly the judgement that benefits from it.

**What the prompt constrains.** The system prompt is the product's safety
surface, so it is worth reading in full before changing it. In summary:

- *Medical* — no medical advice of any kind: never start, stop, continue or
  change a medicine, never suggest a substitute, never judge whether a symptom
  is serious; point to the physician or pharmacist, or 112. Never say whether
  a symptom was caused by a product, or whether others reported the same.
- *Legal* — no promise or hint of any outcome (replacement, refund, credit
  note, recall) before the investigation concludes; never call a batch safe or
  defective; no admission of fault by the company or blame on the patient,
  pharmacy or storage; no statute-quoting; no internal or third-party detail.
- *Ethical* — acknowledge what happened to this specific person first, no
  minimising language, plain adult register, honest about what is not yet
  known; distress or vulnerability means a human takes it, not a draft.
- *Language* — detect what the customer wrote in and reply in that, reporting
  an ISO 639-1 code; Bulgarian replies use the formal Вие with full diacritics;
  mirror their formality; never mix languages in one reply.
- *Routing* — possible adverse events and special situations, suspected
  falsified or tampered packs, potentially critical quality defects, cold-chain
  failures, requests for medical advice, data-protection rights, legal threats,
  mentions of ИАЛ, the Ministry of Health, РЗИ, КЗП or the press, and
  vulnerability (elderly, children, pregnancy) all force `human_required` with
  no draft, as does low confidence.
- *Handling plan* — for a possible adverse event it lists the four minimum
  elements of a valid report (identifiable patient, reporter, suspect product,
  event) and which are still missing.

A model refusal (`stop_reason: "refusal"`) is treated as a routing decision —
the case goes to a human — not as an error to retry or work around.

The detected language is stored on the case and drives the reply. Bulgarian and
English have full envelope templates (subject line, footer); for any other
language the generated body is still in the customer's language while the
envelope falls back to English.

## Running it on a model you host yourself

The obvious objection from a pharmaceutical company is that complaint text —
which often contains patient health data — goes to a third party.
It does not have to. The drafting engine is swappable, and the open-model path
speaks to any OpenAI-compatible server:

```bash
RESOLVIA_ANALYZER=openai_compatible
RESOLVIA_OPENAI_BASE_URL=http://127.0.0.1:11434/v1
RESOLVIA_OPENAI_MODEL=qwen2.5:14b
```

That covers Ollama, vLLM, llama.cpp and LM Studio, and the same setting points
at a hosted open-model provider if self-hosting is a step too far. On a loopback
or in-house address, complaint text never crosses the network — the System page
states which of the two situations you are in, rather than leaving it to be
assumed.

Both engines are driven from the same prompt module and the same JSON schema,
so switching between them changes the model and nothing else.

### Try it with Ollama

```bash
brew install ollama
ollama serve
ollama pull qwen2.5:14b
```

Then point the app at it and restart. `GET /api/health` should report
`"engine": "openai_compatible"` and `"dataLeavesNetwork": false`.

### Will it be any good?

Honestly: it will *run*, and how well it works depends mostly on one thing that
has little to do with this app.

**Bulgarian is the constraint.** The job is to write a formal reply in
Bulgarian — Вие-form, full diacritics, careful pharmaceutical register, no
anglicisms. Open
models are generally far weaker in Bulgarian than in English, and that gap is
wider than the gap in reasoning. A model that triages correctly can still
produce a reply a Bulgarian reader would find stilted or plain wrong. Judge the
drafts by reading them, not by whether the pipeline succeeded.

**Classification and routing are mostly the easy part.** Picking one of eight
categories, flagging an obvious adverse reaction, choosing not to promise a
replacement — mid-sized instruction-tuned models handle this acceptably. The
hard part is the adverse event mentioned in passing, or lack of effect with no
symptom at all; the eval set includes both for that reason.

**Constrained decoding matters more than parameter count.** The response has to
match a 13-field schema. A server that can enforce the schema during decoding
(`json_schema`) turns a whole class of failure into a non-issue; without it,
smaller models wander off the shape. vLLM and recent llama.cpp and Ollama builds
support it. The analyzer falls back to `json_object` and then to prompt-only if
the server refuses, and salvages a response wrapped in a code fence or preceded
by a sentence of chat — because unconstrained models do that routinely.

**Expect it to be slower.** A 14B model on a laptop GPU is a few times slower
than the hosted API. Intake does not wait for it, so the customer never notices;
staff wait longer to see a draft.

As a rough starting point: a 14B-class multilingual instruct model is the lowest
worth trying, and 30B-class or better is where Bulgarian output starts being
worth editing rather than rewriting. Measure rather than take that on trust.

### The safety rules do not depend on the model

This matters more than model choice, and it is why a weaker model is viable at
all. These are enforced in code after the model answers, not asked for in the
prompt:

- **Sensitive cases cannot be auto-drafted.** Possible adverse events,
  suspected falsified medicines and data-protection requests are forced to a
  named human with no draft — both when the model reports the flag and when it
  misses it, because the complaint text is scanned independently for those
  cues.
- **Citations are checked against the library.** A title that does not exist, or
  a quote that is not a literal substring of the stored document, is stripped and
  the confidence downgraded.
- **Nothing sends without a logged human approval**, whatever the model decided.

A weaker model therefore produces *worse drafts*, not *unsafe ones*. That is the
distinction to put in front of a compliance officer.

### Measuring it

`backend/tools/eval_analyzer.py` runs a fixed set of eight complaints — two
ordinary quality complaints, a GDPR erasure request, an adverse event buried in
a packaging complaint, lack of effect with no symptom, a suspected falsified
pack, an English invoice dispute, and something off-topic — through whichever
engine is configured,
and reports what the app actually depends on: did it answer in the right shape,
in the right language, did it escalate what must be escalated, did it quote the
policy library rather than inventing one.

```bash
.venv/bin/python backend/tools/eval_analyzer.py --engine anthropic --json claude.json
.venv/bin/python backend/tools/eval_analyzer.py \
    --engine openai_compatible \
    --base-url http://127.0.0.1:11434/v1 --model qwen2.5:14b \
    --json local.json
```

Same complaints, same prompt, same schema, so the difference between the two
reports is the model. Add `--show-drafts` and read the Bulgarian — that is the
part no automated check scores.


### Policy grounding

The analyzer must cite an exact library title plus a verbatim excerpt of fewer
than 25 words, or say `No matching policy on file`. `analyzer/base.validate_result`
enforces this on every result regardless of engine: a title that is not in the
library, or an excerpt that is not a literal substring of the stored document,
is stripped and the confidence downgraded rather than shown to a reviewer as if
it were real.

---

## Email

Two directions, both pluggable, both offline by default.

### Outbound

| Kind | Gated? | When |
| --- | --- | --- |
| `acknowledgement` | No | On registration. A fixed receipt that states no position on the complaint. Disable with `RESOLVIA_SEND_ACKNOWLEDGEMENTS=false`. |
| `case_reply` | **Yes** | Only after a logged human approval. |

Transports: `filesystem` (default — writes `.eml` to `backend/var/outbox`,
status `simulated`), `console` (logs only), `smtp` (real delivery; status
`sent`). The status column never says `sent` unless a message actually went over
SMTP, so an outbox file is never mistaken for a delivered email.

### Inbound

The channel accepts **complaints from customers** and **approvals from
reviewers**.

- A message whose subject does *not* match a command becomes a new case, triaged
  the same way a form submission is. The reply language is picked from whether
  the body contains Cyrillic.
- A message whose subject matches `APPROVE BG-SPH-YYYY-NNNN` or
  `REJECT BG-SPH-YYYY-NNNN` acts on that case.

Sources: `maildrop` (default — reads `.eml`/`.json` from `backend/var/maildrop`,
moving handled files to `_processed` and rejected ones to `_failed`), `imap`
(polls a real mailbox), `disabled`.

Polling is manual from the mail console by default; set
`RESOLVIA_INBOUND_POLL_ENABLED=true` for a background poller.

A message that cannot be handled is parked as `rejected` with the reason
attached rather than taking the poller down. Duplicate `Message-ID`s are
skipped.

Command-line equivalent, no UI needed:

```bash
python backend/tools/drop_mail.py complaint --sample sample-quality-defect
python backend/tools/drop_mail.py approve BG-SPH-2026-0001 --token "$SECRET"
python backend/tools/drop_mail.py poll
```

### Email approval caveats

Approving over email is **off by default**, and when enabled requires all of:

1. `RESOLVIA_ALLOW_EMAIL_APPROVALS=true`;
2. the sender in `RESOLVIA_APPROVAL_EMAIL_ALLOWLIST`;
3. an `Approval-Token:` line matching `RESOLVIA_APPROVAL_EMAIL_SECRET`;
4. an active user account for that address, holding a role that could approve in
   the UI anyway.

That is still materially weaker than a signed-in session: a `From` header is
trivially spoofable, and a shared secret leaks through forwards, archives and
backups. Without DKIM/SPF enforcement and S/MIME signatures, treat it as a
convenience for genuine out-of-office cases, not as equivalent to approving in
the panel. Approvals taken this way are recorded with
`approval_channel = "email"` so they can be audited separately.

---

## Regulatory rules

Deadlines, categories and escalation bodies live in
`backend/app/rules/regulatory_rules.json`, not in code (implementation priority
#6), and can be reloaded without a restart from **System → Reload regulatory
rules**.

| Family | Categories | Deadline | Escalation |
| --- | --- | --- | --- |
| Pharmacovigilance | Adverse reaction | 1 calendar day to hand to Pharmacovigilance; 15-day ceiling for reporting a serious case | ИАЛ (BDA) |
| Quality | Quality defect, packaging/labelling, suspected falsified | 30 days to a written outcome | ИАЛ (BDA) |
| Data protection | Data protection | 30 calendar days | DPO, internal only — never offered to the complainant |
| General | Availability, order/delivery/invoice, other | 30 days | KZP |

Urgency colouring: ≤1 day critical, ≤4 warning, otherwise good; past the
deadline is *breached*. Business-day maths uses a Bulgarian public-holiday list
in the same file.

`data_protection`, `adverse_event` and `falsified_suspected` flags force
`human_required`, as does a confidence below
`RESOLVIA_ANALYZER_CONFIDENCE_FLOOR`.

`category_by_flag` in the same file ties a flag to a category. An
`adverse_event` flag, whether the model raised it or the text scan did, moves
the case to `adverse_reaction`, because the deadline follows the category: a
reaction mentioned inside a packaging complaint must run on the 1-day
pharmacovigilance clock, not the 30-day quality one.

Adverse-event cases are not yet restricted to a Pharmacovigilance role the way
data-protection cases are restricted to the DPO; the compliance/QA reviewer
sees them. A dedicated PV role is the obvious next step.

---

## Layout

```
backend/
  app/
    main.py            FastAPI app, loopback guard, SPA serving, poller thread
    config.py          Settings; every default is offline
    models.py          Cases, policies + revisions, audit, inbound/outbound mail
    security.py        PBKDF2 passwords, session tokens, the permission table
    rules/             Configurable regulatory rule engine + JSON rule file
    routers/           public, auth, admin_cases, admin_policies, admin_mail, admin_misc
    services/
      cases.py         Case lifecycle; the approval gate's first half
      analyzer/        base contract + anthropic (the product) + local_rules (fallback)
      mail/            messages, outbound transports, inbound sources + ingestion
  tests/              132 tests: triage, the gate, the email channel, access control
  tools/drop_mail.py   CLI maildrop harness
frontend/
  src/
    App.svelte         Shell, hash router, nav
    routes/            ComplaintForm, StatusLookup, AdminLogin, Dashboard,
                       CaseQueue, CaseDetail, PolicyLibrary, MailConsole,
                       AuditLog, SystemStatus
    components/        Chip, CaseChips, SlaBox, StatusPill, ConfirmDialog, Toasts,
                       ThemeToggle, Spinner
    lib/               api.js, stores.svelte.js, format.js
```

## Tests

```bash
pip install -r backend/requirements-dev.txt
cd backend && python -m pytest
```

132 tests, using a throwaway SQLite database and outbox under the system temp
directory. They cover intake and classification, SLA and PSD2 ceiling maths, the
forced-human routing rule, verbatim policy grounding and fabricated-citation
rejection, the approval gate from six angles, the inbound email channel
including every email-approval rejection path, role separation, the persisted
audit trail, and the offline-by-default configuration guards.

---

## Known limitations

Stated plainly, as the outline asks:

- Regulatory deadlines, escalation bodies and the applicable-law text are
  illustrative and need legal review before any real customer-facing use.
- The offline fallback analyzer is keyword scoring with templated holding
  replies. It is a development stand-in, not a substitute for the model — see
  the warning at the top. Its classification is brittle on unusual phrasing and
  it has no notion of tone, law or ethics.
- Authentication is a local user table, not the company's SSO, and there is no MFA.
- The site-wide access gate is a single shared passphrase. It cannot tell you
  who used it and cannot be revoked for one person. Pair it with an
  identity-aware proxy for anything beyond a demo.
- Cases live in SQLite with no case-management integration and no enforced
  retention or erasure schedule.
- Email-based approval is weaker than session-based approval (see above).
- Branding and colours are placeholders, not any real company's brand assets.
- The policy clauses and demo complaints are written for the demo. They are not
  any real company's SOPs, and the complaints are fictional.
- Adverse-event intake is a hand-off, not a pharmacovigilance system: there is
  no E2B export, no seriousness assessment, and no link to the safety database.

Implementation priorities from the outline that **are** addressed: a server-side
Claude call replacing the browser `sample()` call (#1), a persistent multi-user
versioned policy library (#2), a persisted audit trail (#3), authentication with
agent/compliance/DPO separation (#4), the hard approval gate (#5), and a
configurable rule engine (#6). Legal review of the hardcoded text (#7) is yours.
