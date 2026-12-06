<div align="center">

# 🪑 Roundtable-Agent

**Seat your AI assistants at a round table — and let Claude chair the meeting.**

Ask Pickle, Muse, Vooy and Cue at once, let them argue and build on each other,<br/>
and get one clean summary from Claude. The assistants are the apps already on your phone.<br/>
<b>Everything in a room happens in real time.</b> The moment an assistant answers, or an outside assistant speaks up, it's on your screen.

English · [한국어](README.ko.md)

<img src="docs/media/roundtable-demo.gif" alt="Roundtable-Agent demo" width="820"/><br/>
<sub>A replay of two real runs: (1) ask all four assistants at once and Claude sums up, (2) an assistant on the phone (Pickle) picks a room on the hub, hands over a task and fetches the answer (<a href="#4-letting-another-assistant-talk-to-a-room">section 4</a>). Nicknames, names and account details are removed, and wait times are shortened.</sub>

</div>

---

## Contents

1. [What you can do](#1-what-you-can-do)
2. [How it works](#2-how-it-works)
3. [Giving each assistant an identity](#3-giving-each-assistant-an-identity)
4. [Letting another assistant talk to a room](#4-letting-another-assistant-talk-to-a-room)
5. [Adding a new app (assistant)](#5-adding-a-new-app-assistant)
6. [Setup](#6-setup)
7. [Safety](#7-safety)
8. [For developers](#8-for-developers)

---

## 1. What you can do

Write in a **room** on the web page as you would to a person. Claude decides which assistants to call.

| You say | What happens |
|---|---|
| "Find a lunch place in Gangnam for 2 tomorrow" | Asks the single best assistant and summarizes |
| "Everyone, ideas for a weekend trip?" | Asks all assistants **at once** and compares them in a table |
| "Ask Pickle whether the place Muse found can be booked" | Passes one assistant's answer to the next (**relay**) |
| "Pickle argues for remote work, Muse against — debate" | Claude **moderates**: each side rebuts the other |
| "Hold a meeting and settle on one team-dinner venue" | Collects views, pits only the disagreements against each other, reaches a **decision** |
| "Word-chain game, 5 rounds, everyone" | Runs the **game** and enforces the rules |
| Attach a photo with 📎: "make a video from this and pass it on to another assistant" | Hands the file to an assistant and **relays** the file it makes to the next one (assistants that accept files only) |
| "Have Pickle make a video from this photo, then get Muse's review" (takes minutes) | Even past the 4-minute limit the adapter keeps watching the assistant app, posts the result into the room as a **late answer** when it's done, and carries on to the next assistant (Pickle, Muse; up to 30 min) |
| Bot panel `⋯` → **Send DM**: "Pickle, show me yesterday's video again" | Sends to that one assistant without making a room and shows the answer (with files) in that window. The history, and answers that arrive after you close it, are kept. Claude stays out of it |
| On your phone, tell Pickle "send this to the roundtable room" | An outside assistant **posts into a room** and gets the answer back. Tokens are issued and revoked per assistant × device in the web UI, and the setup text is sent to the assistant as a DM |

Up to 5 files per message, 100 MB each, kept on the server for 30 days. The phone assistants (Pickle, Muse) accept any file type (refused if the assistant app's Share doesn't take
that type): the worker puts files into the assistant app with Android's Share, and brings back images in the answer by pressing the app's own save button, plus photos, videos,
audio and downloaded files the app saved on the phone (allow "photos and videos" in the worker
app; on Android 11+ also turn on "all files access" to bring back downloaded documents). Cue accepts any file type too (attached in the agent chat named by `CUE_CHAT_ROOM` in `.env`). Vooy doesn't take files yet, because its app does not accept the share sheet. Claude (API) doesn't take files yet either.

### ⚡ It runs in real time

The roundtable doesn't wait to collect every answer and show them at once — it draws things **as they happen** (WebSocket).

- **Answers land as they arrive**: each assistant's bubble appears as "answering…" with a running timer the moment it's called, and turns into the original answer in place. A slow assistant never holds back a fast one.
- **Claude's thinking, live**: who it calls and why it hands off show up as short grey notes while the run is going.
- **Anyone can chime in, any time**: an opinion an outside assistant sends from your phone, or a **late answer** that finished minutes later, drops straight into the open room and Claude picks it up from there.
- **Live assistant status**: the bot panel's answering / needs-check / re-login badges update the moment they change.
- **Nothing is missed**: every event is written to the database before it's sent. Refresh or reconnect and you pick up right where you left off.

Anything that costs money — payments, booking confirmations — is **always asked first.** The summary ends with
"Shall I proceed?" and a [Proceed] button; nothing is confirmed until you press it.

---

## 2. How it works

### At a glance

```mermaid
flowchart LR
  ME["🙋 You<br/>a room on the web"] -->|question| CH["🪑 Claude<br/>the chair"]
  CH -->|"decides who to ask, and what"| PH["📱 Your phone<br/>worker app"]
  PH -->|"opens the app and types for you"| B1["🥒 Pickle"]
  PH --> B2["🎨 Muse"]
  PH --> B3["🧭 Vooy"]
  PH --> B4["🤖 Cue"]
  CH -->|"straight to the API"| B5["✳️ Claude (API)"]
  B1 & B2 & B3 & B4 -->|"answers"| PH
  PH -->|"answers"| CH
  B5 -->|"answers"| CH
  CH -->|"summary · comparison · next step"| ME
```

- **Claude (the chair)** reads your message, decides which assistants to ask, in what order and with what
  question, reads each answer, chooses the next move, and writes the summary.
- **The phone worker app**: the assistant apps have no public API, so the worker opens them, types the message
  and reads the reply on your behalf (Android accessibility service). It keeps the CPU awake so the link survives
  a dark screen, and the server waits 20 s for a dropped phone to reconnect. The last drop reason and the drops in the
  past hour show under "Phone" in the bot panel.
- **A "원탁" chat in each assistant app**: if the app has a chat named 원탁 (a Muse side chat, a Pickle extra chat, a Cue agent), the hub switches to it before sending; otherwise it uses the open chat. Rename it with `MUSE_CHAT_ROOM`, `PICKLE_CHAT_ROOM`, `CUE_CHAT_ROOM` in `.env` (Vooy has a single chat).
- **Rooms** are conversations. Claude remembers what was said earlier in each room.

### One question, end to end

```mermaid
sequenceDiagram
  autonumber
  actor You
  participant C as 🪑 Claude
  participant W as 📱 Worker
  participant P as 🥒 Pickle
  participant M as 🎨 Muse
  You->>C: "Everyone, ideas for a weekend trip?"
  Note over C: choose a mode → ask all at once
  par at the same time
    C->>W: briefing for Pickle
    W->>P: open app, type, send
    P-->>W: answer
  and
    C->>W: briefing for Muse
    W->>M: open app, type, send
    M-->>W: answer
  end
  W-->>C: both answers (shown on screen as they arrive)
  C->>You: one-line conclusion + table + caveats + next step
```

On screen, each assistant's bubble first appears as "answering…" and is replaced in place by the original
answer. Claude's reasoning shows up live as short grey notes.

---

## 3. Giving each assistant an identity

The assistants **don't know each other and don't know what was said in the room.** So identity and role are
given in three layers.

```mermaid
flowchart TB
  subgraph L1["① Profile card — written once"]
    D["description in config.yaml<br/>strengths · weaknesses · response time · language"]
  end
  subgraph L2["② Nicknames — written once"]
    A["aliases in bots.yaml<br/>e.g. Pickle, 피클"]
  end
  subgraph L3["③ Briefing — assembled by Claude for every message"]
    R["role / stance you assigned<br/>'Pickle argues for'"]
    X["context needed<br/>people · date · place · budget"]
    O["what others said<br/>key point, with the source named"]
    T["task and limits<br/>'rebut briefly; don't book yet'"]
  end
  D --> CH["🪑 Claude picks<br/>who to call"]
  A --> CH
  CH --> MSG["one message to the assistant"]
  R & X & O & T --> MSG
  MSG --> BOT["🥒 assistant app"]
```

### ① Profile card (`description` in `adapters/<assistant>/config.yaml`)

The **only introduction** Claude has for that assistant. Be honest about what it is good and bad at and how
long it takes.

```yaml
description: |
  Personal AI assistant "Pickle", strong at everyday errands in Korea: phone calls on your behalf
  (restaurant or clinic bookings), domestic shopping and tickets, calendar and email.
  Simple answers take 10–30 s; real errands take minutes to hours.
  Asks for confirmation before payments or bookings. Not for coding or long documents.
```

### ② Nicknames (`aliases` in `hub/bots.yaml`)

The names you use in a room ("Pickle", "피클"). Claude uses your spelling in its summaries too.

### ③ The briefing (assembled by Claude)

Every message to an assistant is put together like this:

> **[Role]** You argue *for* remote work. **[Context]** A 5-person startup, in the office twice a week.
> **[Other side]** Another assistant (Muse) said "collaboration slows down". **[Task]** Rebut that in 3 lines.

**You** decide the roles. State roles, stances or tone in your message; since the assistants can't remember
the room, Claude repeats them on every turn.

- "Run a meeting: Pickle is a meticulous finance lead, Muse an idea-heavy planner"
- "Vooy only argues against. Don't be persuaded"
- "Everyone answers in one sentence"

---

## 4. Letting another assistant talk to a room

An assistant that can make HTTP requests (Pickle, for example) can **drop an opinion into a room at any time
and take the answer back.**

```mermaid
sequenceDiagram
  actor You as 🙋 You (phone)
  participant P as 🥒 Pickle
  participant RT as 🪑 Roundtable
  You->>P: "Tell the roundtable room 'Saturday works better'"
  P->>RT: POST /api/inbox (room, text, from)
  RT->>RT: bubble "(opinion from Pickle) …" in the room, Claude runs
  alt done within 15 s
    RT-->>P: answer
  else takes longer
    RT-->>P: "still running, fetch it here later"
    P->>RT: GET result URL
    RT-->>P: answer
  end
  P->>You: Claude's answer
```

### Give each assistant its own token (in the web UI)

In the bot panel, open **Inbox → Manage**, pick the assistant and the device (e.g. Pickle · Galaxy Note9) and **Issue**.

- Tokens are per assistant × device. Messages show in the room under the token's name, e.g. `(opinion from Pickle@Galaxy Note9)`, whatever `from` the assistant writes.
- The registration text with the token is shown once. **Send DM** makes the hub send it straight to that assistant's app (and shows its reply); for an outside assistant, **Copy** it and paste it there.
- The assistant can send file URLs along with the text (`files: [{"url": "https://…"}]`); the hub fetches them as attachments. If assistants in the run made files, the answer lists them with URLs to fetch using the same token.
- **Revoke** a token from the list if in doubt; only that assistant is cut off.
- With no issued token the inbox is closed (404). The old shared `.env` `HUB_INBOX_TOKEN` is gone; delete it from `.env` if it is still there.

> Response codes, polling and a script example: [external agent guide](docs/agent-inbox-guide.md) (Korean).

---

## 5. Adding a new app (assistant)

A chat-style AI app installed on the phone is added with **four files and two config entries**. The hub,
runner and web code do not change.

```mermaid
flowchart TB
  S1["① Install the app on the phone and sign in"] --> S2["② Create its profile folder<br/>adapters/new-assistant/"]
  S2 --> S3["③ Write its screen guide<br/>selectors.yaml<br/>how to find the input box and send button"]
  S3 --> S4["④ Register it on the server<br/>one service block in docker-compose.yml<br/>+ the app package the worker watches"]
  S4 --> S5["⑤ Add it to the roster<br/>one line in hub/bots.yaml + nicknames"]
  S5 --> S6["⑥ Start and check<br/>available in the bot panel → call it in a room"]
```

| Step | What to do | Notes |
|---|---|---|
| ① | Install the app on the phone and sign in | Your own account |
| ② | Copy `adapters/cue/` to `adapters/<name>/` (`__init__.py`, `__main__.py`, `config.yaml`, `selectors.yaml`) | Keep `__main__.py`; edit `name`, `description`, `android.package` in `config.yaml` |
| ③ | In `selectors.yaml`, describe the input box, send button, and text that is not an answer (timestamps, "read") | The other assistants' files are good examples |
| ④ | In `docker-compose.yml`, copy the `pickle:` service and rename it; add the app package to `PHONE_WATCH_PKGS` of `phone-gateway` | Add a volume too |
| ⑤ | Add `- {name: <name>, mcp_url: http://<name>:9000/mcp, admin_url: http://<name>:9100, aliases: [nickname]}` to `hub/bots.yaml` | This name becomes Claude's tool name |
| ⑥ | `docker compose up -d --build`, then check the bot panel | In a room: "say hi to the new assistant" |

**Apps on another phone** (say, Pickle on a tablet) can join the same rooms. Several phones connect to one server at once. When you copy the service in ④, set `PHONE_DEVICE` to part of that phone's name (e.g. `SM-X910`), and register it in ⑤ under a different name (e.g. `pickle-tab`). A phone's name is "model · first 6 characters of its device ID", so two phones of the same model are told apart. Without `PHONE_DEVICE` the adapter uses the default phone chosen in the web bot panel. Full example: [phone worker design, section 12](docs/proposals/phone-worker.md).

**Assistants that join over an API** work too. They answer by calling an API, with no phone or app, so steps ① and ③ don't apply. Today there is **Claude (API)** (`adapters/claude/`, nickname 클로드). Put `ANTHROPIC_API_KEY` in `.env` and run `docker compose up -d --build claude`; it shows up in the bot panel. With an empty or rejected key it shows as "login required". Change the model and thinking depth under `claude:` in `adapters/claude/config.yaml` (default `claude-opus-5-5`, `effort: medium`). It only answers (it does not operate apps), and API usage is billed. ChatGPT and Gemini can join the same way ([adapter design, section 12](docs/03-adapters.md)).

The profile card (`description`) *is* the assistant's identity — see [section 3](#3-giving-each-assistant-an-identity).

---

## 6. Setup

You need: a PC that runs Docker, a Claude subscription that can use Claude Code, an Android phone, and **your
own domain**.

```mermaid
flowchart LR
  A["① Download and<br/>fill in .env"] --> B["② Connect your domain<br/>DNS + router port 443"]
  B --> C["③ Start<br/>docker compose up -d"]
  C --> D["④ Create your account<br/>+ sign Claude in"]
  D --> E["⑤ Install the phone worker<br/>from a QR code"]
  E --> F["🎉 Open a room and talk"]
```

1. **Settings**: copy `.env.example` to `.env` and replace every `change-me` with a random value.
2. **Your domain**: point a domain (or dynamic-DNS name) at your public IP and forward TCP 443 on your router
   to this PC. Add to `.env`:
   ```
   PUBLIC_HOST=hub.your-domain.example
   COMPOSE_PROFILES=public
   HUB_COOKIE_SECURE=true
   ```
   No address is stored in the repository — **everyone uses their own domain**. The certificate is issued automatically.
3. **Start**: `docker compose up -d` (or `make up`).
4. **Account and Claude**: `make admin ARGS="create-operator --username me"` creates your account and shows a
   TOTP secret for your authenticator app. `make runner-login` signs Claude Code in (once).
5. **Phone**: `phone/release.sh` prints a one-time QR code valid for 30 minutes. Scan it on the phone, install,
   and enable notification access and the accessibility service. To add another phone, make a new QR and install
   the same way. Details: [phone/README.md](phone/README.md).
6. Open `https://<your domain>`, sign in, create a room — done.
7. (Optional) **Roundtable app**: to use Roundtable as a phone app, run `phone/client/release.sh` for a one-time
   QR code (30 minutes), scan it and install. It wraps the web UI, so sign-in is the same, and 📎 attachments and
   file downloads work. It is a separate app from the worker that drives the bots.

> Want to try it with fake assistants first? Stop after step 3, start them with
> `docker compose --profile mock up -d`, register `mock-a` and `mock-b` in `hub/bots.yaml`,
> then open `http://127.0.0.1:8080` and send "ask mock-a and mock-b about the weather".

---

## 7. Safety

| It does | It never does |
|---|---|
| **Always asks** before payments or booking confirmations ([Proceed] button) | Spend money without your confirmation |
| Shows the assistants' original answers | Rewrite an answer and present it as the original |
| Marks the phone "unavailable" when the screen is off or locked | **Unlock a secure lock screen** |
| Forwards only the length and type of notifications | Send notification titles or bodies to the server |
| Lets Claude use only the "ask an assistant" tools | Shell, file and web tools are blocked |

- The confirmation-before-payment rule is currently enforced by Claude's instructions; an additional code-level
  lock is planned.
- Single-user only. Claude runs on **your** subscription; sharing the hub would violate the Claude Code terms.
- Driving other companies' apps through accessibility features is unofficial — check each app's terms.
- Never commit or share `.env`, built APKs or anything in `phone/dist/` (they contain tokens).

---

## 8. For developers

<details>
<summary>Components and development commands</summary>

```mermaid
flowchart TB
  subgraph Internet
    BR["Browser"]
    X["Other assistant (inbox)"]
  end
  subgraph Host["Your server (Docker Compose, project roundtable)"]
    E["edge · Caddy HTTPS (profile: public)"]
    W["web · nginx + React"]
    H["hub-api · FastAPI"]
    DB[("postgres")]
    R["runner · claude -p"]
    AD["adapters · one MCP server per assistant (ask / status)"]
    G["phone-gateway"]
  end
  subgraph Phone["Android phone"]
    WK["Roundtable-Agent Worker"]
    APPS["Assistant apps"]
  end
  BR -->|HTTPS| E --> W -->|"/api, /ws"| H --- DB
  X -->|"POST /api/inbox"| E
  H -->|"one run per message"| R -->|MCP| AD -->|"screen commands"| G
  WK -->|"WSS /phone/ws (outbound)"| E
  WK --> APPS
```

| Folder | Contents |
|---|---|
| `hub/` | Login (password + TOTP), rooms, run queue, WebSocket events, bot status, inbox API |
| `runner/` | Runs Claude Code per message with the orchestrator prompt (`runner/orchestrator.md`), 600 s cap |
| `adapters/` | One MCP server per assistant. Errors are result fields, not exceptions. Mock assistants `mock-a/b/c` |
| `phone/` | Android worker (Java, no Gradle) and build/release scripts |
| `web/` | React + TypeScript UI |
| `edge/` | Caddy front door for your domain |
| `docs/` | Requirements, architecture, adapter contract, orchestrator, UI, roadmap (Korean) |

```bash
make test        # hub, runner, adapters (unit + contract), web
make eval        # orchestrator evaluation with the real claude -p against mock assistants
make types       # hub/app/events.py → web/src/types/events.ts
```

Stable contracts: the adapter `ask`/`status` schemas (docs/03), the WebSocket event envelope and type list
(docs/05 §6), and the runner interface. Working rules: [CLAUDE.md](CLAUDE.md).

</details>

---

## Roadmap: Grok (xAI) integration

> **Status: Planned — Building with Grok.** Nothing in this section is implemented yet. It is the design we intend to build next, written down so it can be reviewed before any code lands; none of it should be read as a shipped feature.

Roundtable already seats two kinds of participants: apps that the worker drives on your phone (`adapters/pickle`, `adapters/muse`, `adapters/cue` plus the worker in `phone/`) and a model that answers straight over an API (`adapters/claude`). Grok adds a **second model family** — and three different surfaces to reach it through. The goal is not "one more assistant". It is a chair that can **check its own reasoning against a model built by someone else**, and a file pipeline that can **make** images, video and speech instead of only passing them along.

| # | Piece | Where it lands | What it adds | Status |
|---|---|---|---|---|
| 1 | **Grok API adapter** | `adapters/grok_api/` | Grok answers as an independent MCP participant so Claude (the chair) can run multi-model debate and cross-verification | Planned |
| 2 | **Grok app & Grok Bot adapter** | `adapters/grok/` + `phone/` | The Grok app through the existing accessibility worker, and Grok Bot through the agent relay | Planned |
| 3 | **Grok Imagine & Voice relay** | the 📎 file pipeline | Generation of images, video and speech inside the relay, handed on to the other assistants | Planned |

```mermaid
flowchart LR
  CH["🪑 Claude<br/>the chair"] -->|"MCP ask"| GA["⚡ Grok API<br/>adapters/grok_api"]
  CH -->|"screen commands"| PH["📱 Worker"]
  PH -->|"opens and types"| GX["⚡ Grok app"]
  CH -->|"agent relay<br/>inbox token"| GB["⚡ Grok Bot"]
  CH -->|"📎 file relay"| GI["⚡ Grok Imagine · Voice"]
  GA & GX & GB & GI -->|"answers · files"| CH
```

### ① Grok API adapter (`adapters/grok_api`)

The same shape as `adapters/claude`: a small MCP server that implements the existing `ask` / `status` contract, its own `config.yaml` (model, effort, timeouts, queue), one service block in `docker-compose.yml` and one line in `hub/bots.yaml`. No phone and no app screen are in the way, so it answers in seconds and can take part in every mode a room already has.

What that adds to a room:

- **Cross-checking by default.** "Everyone, check this" can put Claude (API) and Grok (API) side by side; the chair is instructed to mark where the two models agree, where they differ, and which one it trusts and why — instead of averaging them into one confident-sounding answer.
- **A critic that is not the chair.** "Grok, find the weak point in Claude's plan" gives the chair a review from a model family outside its own; Claude then revises or defends, citing the objection by name.
- **A cheap second opinion before an errand.** When a phone assistant is about to be sent on a slow task, the room can stress-test the request with a fast API participant first, so a misunderstanding is caught before minutes of app-driving are spent on it.

`XAI_API_KEY` goes in `.env`; usage is billed per token, and the profile card says so, the way the Claude adapter's does.

### ② Grok app & Grok Bot adapter

Grok is also reachable as an app and as an agent that works on its own computer. Both routes reuse what the repository already has, which is why the estimate for them is small:

| Route | Reuses | Planned change |
|---|---|---|
| **Grok app** | `adapters/pickle/` as the template (`config.yaml`, and `selectors.yaml` with the input box, send button and non-answer text such as timestamps), the worker in `phone/`, and the gateway's `PHONE_WATCH_PKGS` | One adapter folder, its app package added to the watch list, and a `PHONE_DEVICE` value if it runs on a phone of its own |
| **Grok Bot** | The inbox (`POST /api/inbox`, per-assistant × device tokens, a result URL to poll) that already lets an outside agent post into a room and collect the answer | A Grok Bot side relay that uses that token to take a task with the room's context, work on it, and report back — including as a **late answer** when it takes minutes |

The app route behaves like Pickle or Muse: the room writes into the app's chat and reads the reply, files go both ways through Android Share (`accepts_files: ["*"]`), and a long task can be followed up to 30 minutes. The Bot route differs in one important way: the work happens away from the room, so its answer is asynchronous by nature — the room shows the bubble as "answering…" and fills it in when the report arrives.

Driving another company's app through accessibility is still unofficial, and Grok's terms apply to the app route exactly as they do to the others (see [Safety](#7-safety)).

### ③ Grok Imagine & Voice in the file relay

The 📎 pipeline already carries files: up to 5 per message, 100 MB each, 30 days on the server, an adapter that accepts files receives them, and any file an assistant produces comes back as an attachment the chair can hand to the next assistant. The planned multimodal step uses Grok's generation and voice models *inside* that pipe:

- **Imagine (image and video).** A photo attached to the room is passed to Grok Imagine with the room's instruction; the image or short video it returns becomes the attachment in the answer, and the chair relays it to the next assistant — the same path a phone assistant's video takes today. "Make a teaser from this photo and get Muse's review" needs no new plumbing beyond the adapter.
- **Voice.** An attached voice note is transcribed before it reaches text-only participants (Claude API and Vooy do not take files yet), and a finished summary can be read back as speech and delivered as an audio file. That lets a room carry an idea from a spoken note to a produced clip without leaving it.

Imagine and Voice are billed like the rest of the API, so the adapter reports that usage on the bot panel; the chair's rule "ask before anything that costs money" is unchanged.

### What this roadmap does not claim

- Nothing above is implemented. `adapters/grok_api/` and `adapters/grok/` do not exist yet, and no Grok model answers in a room today.
- No new contract per model: Grok joins through the same `ask` / `status` schema as every other adapter, so the hub, runner and web code stay untouched.
- No attempt to work around Grok's rate limits or sign-in requirements. Each participant keeps its own account, and the single-user nature of the project is unchanged.

---

## License

[MIT](LICENSE) — covers the whole repository, including the phone worker in `phone/`.
