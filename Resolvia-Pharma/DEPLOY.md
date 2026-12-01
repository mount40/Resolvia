# Deploying Resolvia

A runbook for getting this running somewhere other than the machine it was
built on. Commands are given for **macOS/Linux** and **Windows PowerShell**
side by side; pick your column and ignore the other.

Path A below was walked end to end against a clean copy — fresh virtualenv, no
Node, no pre-existing database — so the steps are tested rather than assumed.

---

## What actually has to be there

| | Needed? | Why |
| --- | --- | --- |
| **Python 3.11+** | **Yes** | The backend. Built and tested on 3.12. |
| **Node.js** | **Only if you clone** | `frontend/dist/` is gitignored, so a clone needs one `npm run build`. Copy the folder with `dist/` included and you can skip Node entirely. |
| **An Anthropic API key** | **Yes, for the real thing** | Without it the app falls back to keyword matching and templated holding replies, and says so. |
| **A Gmail account + app password** | Only for real email | Without it, replies are written as `.eml` files to `backend/var/outbox`. |
| **A database server** | **No** | SQLite, created automatically. |

Everything runs as **one process** on `127.0.0.1:8001`, serving both the API
and the compiled UI.

---

## Which path do you want?

| | Path | Effort | Partner can... |
| --- | --- | --- | --- |
| **A** | Local on your PC | ~20 min | ...watch over your shoulder or a screen share |
| **B** | Local + temporary tunnel | +10 min | ...open a link themselves, for an hour |
| **C** | Actually hosted | Half a day+ | ...use it whenever |

**Start with A.** It is the whole app, with real email and real AI drafting.
B and C only change *who can reach it*.

---

# Path A — Local on your personal PC

## Step 0. Get the code across

### Option A: clone from git (recommended)

```bash
git clone <your-remote-url> ~/Resolvia-Pharma
cd ~/Resolvia-Pharma
```

`.gitignore` already keeps the virtualenv, `node_modules`, the database, the
outbox and `.env` out of the repository, so a clone is clean by construction.

**A clone does not include the built UI** — `frontend/dist/` is generated, so
it is gitignored. You therefore need Node once on the new machine:

```bash
brew install node          # macOS
cd frontend && npm install && npm run build && cd ..
```

`.env` is not in the repository either. Write a fresh one in Step 5.

### Option B: copy the folder directly

Copy everything **except** these:

```
.venv/                   Python virtualenv — recreate it on the other side
frontend/node_modules/   only needed to rebuild the UI
backend/var/             the database, outbox and maildrop — start fresh
.env                     contains secrets; make a new one instead
__pycache__/             compiled bytecode
```

Here, **keep `frontend/dist/`** — carrying the built UI across is what lets you
skip installing Node entirely. About **650 KB across 82 files**.

> If your employer has a policy on moving code off work machines, this is the
> point to check it.

### ⚠️ Windows only: put it somewhere with a short path

*(Not an issue on macOS or Linux — skip to Step 1.)*

**Use `C:\Resolvia-Pharma` or `C:\Users\you\Resolvia-Pharma` — not a deeply nested folder.**

Windows caps paths at 260 characters by default. The `anthropic` package ships
some very long filenames, and installing it into a deep folder fails with a
confusing error:

```
ERROR: Could not install packages due to an OSError: [Errno 2]
No such file or directory: '...\anthropic\types\beta\beta_managed_agents_...py'
```

followed by `ModuleNotFoundError: No module named 'anthropic.types.shared'`.

I hit this while testing this runbook: a 125-character project path failed, and
the same copy at `C:\rtest` installed cleanly. Either keep the path short, or
enable long paths once, as Administrator:

```powershell
New-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem" `
  -Name LongPathsEnabled -Value 1 -PropertyType DWORD -Force
```

(Then reboot.) Keeping the path short is easier.

## Step 1. Install Python

3.11 or newer.

**macOS** — check what you have first; the system Python is often too old:

```bash
python3 --version
brew install python@3.12      # only if it is older than 3.11
```

**Windows** — <https://www.python.org/downloads/>, and **tick "Add python.exe to
PATH"** on the first installer screen. Then, in a *new* terminal:

```powershell
python --version
```

## Step 2. Create the environment and install

From the project folder. **macOS/Linux:**

```bash
cd ~/Resolvia-Pharma
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
.venv/bin/python -c "import fastapi, anthropic, sqlalchemy; print('ok')"
```

**Windows:**

```powershell
cd C:\Resolvia-Pharma
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\python.exe -c "import fastapi, anthropic, sqlalchemy; print('ok')"
```

Two minutes or so. Everywhere below, `.venv/bin/python` on macOS is the
equivalent of `.\.venv\Scripts\python.exe` on Windows.

### Using conda instead of venv

If conda is what you already have, use `--prefix` so the environment is created
*at* `.venv` rather than in conda's central store. Every command in this runbook
then works unchanged, because a conda environment has the same `bin/python`
layout as a virtualenv:

```bash
cd ~/Resolvia-Pharma
conda create --prefix ./.venv python=3.12 -y
./.venv/bin/python -m pip install -r backend/requirements.txt
./.venv/bin/python -c "import fastapi, anthropic, sqlalchemy; print('ok')"
```

Install the dependencies with **pip, not conda**. The project pins exact
versions in `requirements.txt`, and conda would resolve different builds of the
same packages; mixing the two in one environment is the classic way to break it.
Conda here supplies only the interpreter.

You never have to `conda activate` — calling `./.venv/bin/python` directly is
what the rest of this runbook does anyway. If you do want to activate it:

```bash
conda activate ./.venv          # note the ./ — path form, not a name
conda config --set env_prompt '({name})'   # optional: stop the prompt showing the full path
```

`.venv/` is already gitignored, so a conda environment there is excluded too.

A named environment (`conda create -n resolvia python=3.12`) works just as well,
but then you must `conda activate resolvia` first and use a bare `python`
instead of `.venv/bin/python` throughout.

## Step 3. Get an Anthropic API key

1. <https://console.anthropic.com> → sign in
2. **Billing** → add a payment method (pay-as-you-go; no subscription)
3. **API keys** → *Create key* → copy it (shown once, starts `sk-ant-`)

Cost is small for a demo — see [Cost](#cost) below.

## Step 4. Get a Gmail app password

Skip this if you're happy with replies landing as files instead of real email.

1. The account must have **2-Step Verification** on:
   <https://myaccount.google.com/security>
2. <https://myaccount.google.com/apppasswords> → name it "Resolvia" → **Create**
3. Copy the 16-character password (spaces don't matter)

Your normal account password will not work for SMTP.

**Use a throwaway Gmail as the complaints mailbox**, not your main one. It is the
address replies are sent *from*.

## Step 5. Write `.env`

Create a file called `.env` in the project root (next to `README.md`):

```bash
# --- AI drafting -----------------------------------------------------------
RESOLVIA_ANTHROPIC_API_KEY=sk-ant-paste-yours-here
RESOLVIA_ANALYZER=auto
RESOLVIA_ANTHROPIC_MODEL=claude-opus-5
RESOLVIA_ANTHROPIC_EFFORT=high

# --- Real email ------------------------------------------------------------
# Change to "filesystem" to go back to writing .eml files instead of sending.
RESOLVIA_EMAIL_OUTBOUND_BACKEND=smtp
RESOLVIA_SMTP_HOST=smtp.gmail.com
RESOLVIA_SMTP_PORT=587
RESOLVIA_SMTP_STARTTLS=true
RESOLVIA_SMTP_USERNAME=your.throwaway@gmail.com
RESOLVIA_SMTP_PASSWORD=abcdefghijklmnop
RESOLVIA_EMAIL_FROM=your.throwaway@gmail.com
RESOLVIA_EMAIL_REPLY_TO=your.throwaway@gmail.com

# --- Inbound email ---------------------------------------------------------
# Left as maildrop on purpose. The Mail -> Test harness page writes a message
# into a local folder and "Poll inbound now" ingests it, which demonstrates the
# email-intake path with no risk of a poller reading a live inbox and turning
# unread mail into complaint cases.
RESOLVIA_EMAIL_INBOUND_BACKEND=maildrop
RESOLVIA_INBOUND_POLL_ENABLED=false

# --- Demo accounts ---------------------------------------------------------
# The default password is printed in the README. Change it.
RESOLVIA_SEED_DEMO_USERS=true
RESOLVIA_SEED_DEMO_PASSWORD=pick-something-else
```

`.env` is gitignored. Don't commit it or put it on a shared drive.

## Step 6. First run

```bash
.venv/bin/python backend/run.py                      # macOS/Linux
.\.venv\Scripts\python.exe backend\run.py            # Windows
```

You should see it bind to `127.0.0.1:8001`, seed four users and six policy
clauses, and report the analyzer. Open <http://127.0.0.1:8001>.

Leave that window open — closing it stops the app. `Ctrl+C` to stop.

## Step 7. Load demo data

Stop the app first — SQLite dislikes two writers:

```bash
.venv/bin/python backend/tools/seed_demo.py --reset              # macOS/Linux
.\.venv\Scripts\python.exe backend\tools\seed_demo.py --reset    # Windows
```

Ten cases across every status, with backdated deadlines so the queue shows a
real spread of urgency including one breached. Then start the app again.

Re-run with `--reset` any time to get back to a clean demo state.

## Step 8. Preflight — check these before the demo

**1. The AI is actually on.** Open <http://127.0.0.1:8001/api/health>. You want:

```json
"analyzer": { "state": "ready", "engine": "anthropic",
              "model": "claude-opus-5", "drafting": "generated" }
```

If it says `"state": "degraded"` / `"drafting": "template"`, the key isn't being
read — the app is on the keyword fallback and will produce templated holding
replies rather than written ones. The status pill in the top bar says the same
thing at a glance.

**2. A real complaint drafts properly.** Submit one through the public form
using wording of your own, not a sample. Sign in as compliance, open the case,
and read the draft. This is the thing worth checking, because it's the part I
could never test without a key.

**3. Email actually arrives.** Approve that case with **your own** email as the
complainant. It should land within seconds. If it doesn't, check
**Mail → Outbox** — a failed send is recorded there with the SMTP error.

**4. Data-protection routing.** Submit something asking to delete personal data.
It must produce *no draft* and be invisible to the compliance account — only the
DPO account can open it.

---

## Running it day to day

**macOS/Linux:**

```bash
cd ~/Resolvia-Pharma
.venv/bin/python backend/run.py                        # start
caffeinate -i .venv/bin/python backend/run.py          # start, and block sleep
# Ctrl+C                                               # stop
.venv/bin/python backend/tools/seed_demo.py --reset    # back to clean demo data
rm backend/var/resolvia.db                             # wipe and start over
```

**Windows:**

```powershell
cd C:\Resolvia-Pharma
.\.venv\Scripts\python.exe backend\run.py
.\.venv\Scripts\python.exe backend\tools\seed_demo.py --reset
Remove-Item backend\var\resolvia.db
```

Rebuilding the UI (only if you change `frontend/src/`) needs Node — same on
both platforms:

```bash
cd frontend
npm install
npm run build
```

---

## Running it in the background (macOS)

### First: turn the reloader off

`RESOLVIA_DEBUG` defaults to `true`, which makes uvicorn run with `reload=True`.
That forks a file-watching supervisor plus a worker — useful while editing, wrong
for anything left running. Put this in `.env` before backgrounding it:

```bash
RESOLVIA_DEBUG=false
```

### Quick: detach from the terminal

Good enough for a demo that afternoon. Dies on reboot, does not restart itself.

```bash
cd ~/Resolvia-Pharma
nohup caffeinate -i .venv/bin/python backend/run.py > backend/var/resolvia.log 2>&1 &
```

`nohup` survives closing the terminal; `caffeinate -i` stops the Mac idle-sleeping
and killing your tunnel with it. Then:

```bash
tail -f backend/var/resolvia.log     # watch it
pkill -f backend/run.py              # stop it
```

### Proper: a launchd agent

Starts at login, restarts if it crashes, logs to files. The macOS equivalent of a
service. Create `~/Library/LaunchAgents/com.resolvia.app.plist`, replacing
`/Users/YOU/Resolvia-Pharma` with your actual path (launchd needs absolute paths — no `~`):

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.resolvia.app</string>

  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/caffeinate</string>
    <string>-i</string>
    <string>/Users/YOU/Resolvia-Pharma/.venv/bin/python</string>
    <string>/Users/YOU/Resolvia-Pharma/backend/run.py</string>
  </array>

  <key>WorkingDirectory</key>
  <string>/Users/YOU/Resolvia-Pharma</string>

  <key>EnvironmentVariables</key>
  <dict>
    <key>RESOLVIA_DEBUG</key>
    <string>false</string>
  </dict>

  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>

  <key>StandardOutPath</key>
  <string>/Users/YOU/Resolvia-Pharma/backend/var/resolvia.out.log</string>
  <key>StandardErrorPath</key>
  <string>/Users/YOU/Resolvia-Pharma/backend/var/resolvia.err.log</string>
</dict>
</plist>
```

Load and manage it:

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.resolvia.app.plist
launchctl print    gui/$(id -u)/com.resolvia.app     # status
launchctl kickstart -k gui/$(id -u)/com.resolvia.app # restart, e.g. after .env changes
launchctl bootout  gui/$(id -u)/com.resolvia.app     # stop and unload
```

*(On older macOS: `launchctl load -w <plist>` and `launchctl unload -w <plist>`.)*

Three things that catch people out:

- **`KeepAlive` means it restarts when you kill it.** `pkill` will not stop it —
  use `launchctl bootout`. Set `KeepAlive` to `false` if you would rather start it
  by hand.
- **Secrets stay in `.env`, not the plist.** The app resolves `.env` from its own
  location rather than the working directory, so it is found either way, and a
  plist is world-readable.
- **Logs land in `backend/var/`,** which is gitignored — they will not follow you
  into the repository.

### Checking it is alive

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8001/
```

`200` means running and unlocked. **`401` means running and locked** — that is the
access gate answering, so it is the healthy response once you have set
`RESOLVIA_ACCESS_PASSWORD`. Connection refused means it is not up.


---

# Path B — Partner opens a link

**Lock the app before you do this.** A tunnel hostname is guessable and gets
crawled. Set a passphrase in `.env` and restart:

```bash
RESOLVIA_ACCESS_PASSWORD=<generate one, see below>
```

```bash
python -c "import sys; sys.path.insert(0,'backend'); from app.gate import generate_passphrase; print(generate_passphrase())"
```

Every route then returns a passphrase page until it is supplied — the public
form, the admin panel, the API and `/docs` alike. Full detail, including why you
should pair it with Cloudflare Access, is in the README under
**Locking the whole app**.

Even locked, treat this as **for a scheduled demo, not for leaving up**: the
demo account passwords are in the README, there is no rate limiting on the
complaint form, and every submission costs an API call.

## Setup

1. Install `cloudflared`:

   ```bash
   brew install cloudflared          # macOS
   ```

   Windows/Linux downloads:
   <https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/>

2. Add to `.env` and restart the app:

   ```bash
   RESOLVIA_ENVIRONMENT=production   # marks the session cookie Secure
   ```

3. With the app running, in a second terminal:

   ```bash
   cloudflared tunnel --url http://127.0.0.1:8001
   ```

4. It prints a `https://something-random.trycloudflare.com` URL. Send that.

The app still binds to loopback — the tunnel reaches in, nothing is exposed
directly. `Ctrl+C` in the cloudflared terminal kills the link instantly.

## What breaks the link, in order of likelihood

**Your machine must be on, awake, and online the whole time.** The tunnel is a
process on your machine holding an outbound connection; there is no copy of the
app anywhere else.

| Cause | What happens | Avoid it |
| --- | --- | --- |
| **The Mac sleeps** | Tunnel drops instantly. This is the one that will bite you | `caffeinate` — see below |
| Lid closed | Sleeps regardless of settings, unless on power with an external display | Leave it open |
| Terminal window closed, or `Ctrl+C` | App or tunnel dies | Leave both windows open |
| Wi-Fi drop or network change | cloudflared reconnects, but a quick tunnel may come back on a **different URL** | Ethernet if you have it |
| Battery dies | Everything stops | Stay on the charger |
| Cloudflare cycles the tunnel | Link dies, new URL needed | Nothing you can do — see below |

### Keeping macOS awake

macOS sleeps on idle by default and that kills the tunnel. Run the app under
`caffeinate` so the machine stays awake for exactly as long as the app does:

```bash
caffeinate -i .venv/bin/python backend/run.py
```

`-i` prevents idle sleep. Add `-d` to also keep the display on. When you stop
the app, normal sleep behaviour returns. Belt and braces: **System Settings →
Lock Screen / Displays** → set the machine not to sleep on power adapter.

Note that **closing the lid still sleeps the machine** whatever you set, unless
it is on power *and* driving an external display. For a demo, leave the lid up.

### Is there a time limit?

Quick tunnels (`--url`, no account, random `trycloudflare.com` hostname) are
positioned by Cloudflare as a **testing convenience with no uptime guarantee**
— no SLA, and they can be rate-limited or cycled. I am not aware of a published
fixed lifetime, but I would not rely on the absence of one: **assume the link
can drop at any moment and that restarting gives you a new URL.**

That last part is the real limitation for anything but a scheduled call: the
hostname is random and changes on every restart, so a link you sent yesterday
is probably dead today. Check Cloudflare's current quick-tunnel docs when you
set this up — the terms of a free, unsupported feature are exactly the kind of
thing that changes.

### If you need it to stay up

Move to a **named tunnel**: free Cloudflare account, a domain on Cloudflare,
`cloudflared tunnel create` plus a DNS route. That gives you a stable hostname,
auto-reconnect, and it can run as a launchd service so it survives a reboot.
Your Mac still has to be on — a tunnel is not hosting.

If the answer is "it should be up whether or not my laptop is", you want
[Path C](#path-c--actually-hosted), not a tunnel.

## Before you send the URL

- [ ] `RESOLVIA_ACCESS_PASSWORD` set, and you have opened the gate yourself once
- [ ] `RESOLVIA_SEED_DEMO_PASSWORD` changed from the README default
- [ ] `RESOLVIA_ENVIRONMENT=production` set
- [ ] Running under `caffeinate`, lid open, on the charger
- [ ] Opened the URL yourself, on your phone off Wi-Fi, before sending it
- [ ] You know you'll close the tunnel when the call ends
- [ ] No real customer data anywhere in the database

---

# Path C — Actually hosted

Only worth it if people need to use it without you. Sketch, not a runbook:

- **Host:** a small VPS (Hetzner CX22 or similar, a few euro a month) is ample.
- **TLS and reverse proxy:** Caddy. It gets a certificate automatically and
  proxies to the app on loopback.
- **Process:** a systemd unit running `uvicorn app.main:app`, or a container.
- **Database:** move off SQLite —
  `RESOLVIA_DATABASE_URL=postgresql+psycopg://...` is already supported. Add
  `psycopg[binary]` to requirements.
- **Binding:** set `RESOLVIA_HOST=127.0.0.1` and let Caddy face the internet.
  Leave `RESOLVIA_ALLOW_PUBLIC_BIND=false`.
- **Secrets:** environment variables from the service manager, not a `.env`
  file on disk.

## Blockers to clear first

Honest list of what this build does not have, in the order they'd bite:

1. **No way to create user accounts.** Seeding is the only path, so turning off
   demo users leaves you unable to sign in. Needs a small CLI — ask and I'll
   write it.
2. **No rate limiting** on the public complaint form. Publicly reachable, that
   is an open door to both spam and API spend.
3. **No backups.** SQLite in `backend/var/` with no snapshot schedule.
4. **Local password auth only** — no SSO, no MFA, no lockout, no password reset.
5. **No retention or erasure schedule**, which matters for a product whose
   subject matter is partly GDPR requests.
6. **The regulatory figures are unverified.** Deadlines, escalation bodies and
   the applicable-law text need legal review before any real customer sees a
   reply built on them.

---

## Cost

**Anthropic.** Opus 5 is $5 per million input tokens and $25 per million
output. One complaint is roughly 3–4K input (instructions + policy library +
the complaint) and 1–2K output including thinking, so **very roughly 3–5 cents
per analysis**. The instructions and policy library are sent as cached blocks,
so repeat analyses bill most of the input at a tenth of that. A demo of fifty
complaints is under two dollars.

Set a monthly spend cap in the console under Billing if you want a hard stop.

**Gmail.** Free, with a ~500 messages/day send limit — irrelevant here.

**Hosting.** Nothing for paths A and B.

---

## When something goes wrong

| Symptom | Cause | Fix |
| --- | --- | --- |
| `pip install` fails with `OSError [Errno 2]` on a long `anthropic` filename | Windows 260-char path limit | Move the project to a short path like `C:\Resolvia-Pharma`, delete `.venv`, redo Step 2 |
| `ModuleNotFoundError: anthropic.types.shared` | Same — the install was truncated | As above |
| `python` not recognised | PATH box unticked during install | Reinstall, tick "Add python.exe to PATH", open a new terminal |
| Status pill says `fallback — templated drafts` | Key not read | Check `.env` is in the **project root**, the line has no quotes, and you restarted |
| Page says "The Svelte bundle has not been built" | `frontend/dist/` didn't come across | Copy it, or install Node and `npm run build` |
| SMTP auth fails | Using the account password | Generate an **app password**; needs 2-Step Verification on |
| Reply never arrives | Send failed silently | **Mail → Outbox** shows status and the exact SMTP error |
| `database is locked` | App running while seeding | Stop the app, seed, start it again |
| Analysis fails with `rate_limited` | New account, low limits | Wait a minute and re-run from the case page |
| Analysis fails with `not_granted` | Key invalid or no billing | Check the key, confirm a payment method is on file |
| Port 8001 in use | Something else has it | `RESOLVIA_PORT=8010` in `.env` |

Both logs go to the terminal the app runs in. `RESOLVIA_DEBUG=true` makes them
verbose.

---

## Before it ever touches a real customer

Not a deployment checklist — a *product* one. In rough priority:

1. Legal review of the regulatory text, deadlines and escalation bodies.
2. An eval set for draft quality, so prompt changes can be measured rather than
   eyeballed. This is the one I'd push hardest for.
3. Real authentication (SSO/MFA), user management, and audit export.
4. Rate limiting, backups, retention and erasure.
5. A human read of a large sample of generated drafts before any of them are
   sent unattended — including the refusal and low-confidence paths.
