# xlii watch

`xlii watch` is the owner's door onto the **watch engine** — the part of xlii
that keeps watching while the agents sleep. A **radar** lists what is watched
(a ticker, a company, a person's feed, your inbox, your mentions, your mail);
code-only **watchers** fetch plugin actions for every
entry on a cadence and append what came back to a shared **observation store**
under `~/.config/xlii/watch/`. No model is called by any of it, so a quiet day
costs nothing and the brain ledger gains no lines.

The engine runs on its own: the daemon makes a pass every minute, and the
face's idle tick does the same while the face is open. A lock and a per-source
stamp keep the two from fetching twice, and DARK stops both. This command is
for looking and for nudging.

```
xlii watch add NVDA --label Nvidia     # on the radar for 14 days; mention it again and it stays
xlii watch add BTC-USD --pin           # never fades
xlii watch list                        # the radar · each source's cadence, cap, last fetch
xlii watch tick --force                # one pass now (cadence and market hours ignored; caps hold)
xlii watch show NVDA --hours 6         # what came in
xlii watch rm NVDA
```

Each seat sees its own share with `/live <seat>` — `/live biff` for the market,
`/live courier` for mail and socials (see **Live sheets** below).

## Sources

| source | plugin action | cadence | daily cap | when |
| --- | --- | --- | --- | --- |
| `news` | `google-news.search` (`<label or subject> when:2d`) | every 30 min | 200 | always |
| `quote` | `yahoo-finance.quote` | every 15 min | 400 | New York session, Mon–Fri 09:25–16:05 |
| `filings` | `sec-edgar.search` (`"<label>"`, last 7 days) | every 6 h | 50 | once the SEC contact is stored (`/plugin call sec-edgar.set`); skipped with a reason until then |
| `bsky_posts` | `bluesky.author_feed` | every 15 min | 400 | a Bluesky handle on the radar (kind social); keyless |
| `bsky_mentions` | `bluesky.search_posts` (`@<your handle>`) | every 15 min | 200 | `mention:<your handle>` on the radar; keyless; your own posts skipped |
| `bsky_dms` | `bluesky_chat.list_convos` | every 15 min | 100 | `dm:bsky`; the courier's Bluesky login (`bluesky_login.login`) |
| `mail_inbox` | `gmail.unread` (unread inbox, JSON) | every 15 min | 100 | `mail:gmail`; Gmail connected on its own Google grant; read-only |
| `x_posts` | `xtwitter.user_tweets` | every 1 h | 50 | `x:<handle>`; `X_BEARER_TOKEN` (X's paid tier) |
| `rss_feed` | `rss.fetch` | every 1 h | 200 | a feed URL; keyless |
| `yt_videos` | `youtube.channel-rss` | every 1 h | 200 | `yt:<channel id>`; keyless |

The market rows run with the default `watch.kinds` (`["market"]`); the social
rows need `"social"` added (`"kinds": ["market", "social"]`). Cadence, cap and
on/off per source are config too: `watch.sources` (`{"mail_inbox": {"every_s":
600}}`).

A headline is one observation, ever (deduped by link). Quotes are one row per
fetch. A network failure never burns the cap; an HTTP 429 ends that source's
day. Keyless cards never touch the vault; a keyed card (Alpha Vantage, SEC
EDGAR, when they join) reads it once per fetch and is skipped with a reason
while its key is unset.

## Triggers

A **trigger** sits on a radar entry and is checked by code after every pass —
no model until it trips. Two conditions today: a price **crossing** a level
(above, below, or either way, measured from the last quote the store holds) and a
daily **move** of N% or more against the previous close (once per day). A trip
does what the trigger says:

- `brief` — the owning seat wakes for one turn with the observations in the ask
  and briefs you, citing them; on the face the brief lands under the seat's chip,
  and when the daemon tripped it while the face was closed, Mojo's watch reports
  it when you next open the face.
- `task` — an xlii task you wrote runs with `{{prev}}` = the trip record (its
  JSON, also piped to the step's stdin; the file is
  `~/.config/xlii/watch/trips/<id>.json`: the trigger, the row that tripped it,
  what was done). Plain shell steps only, writing inside the task's project; a
  network step, a system-level step or a write outside the project (a mount, the
  NAS) is refused with no prompt and waits for you in `/tasks resume`. No model
  turn at all. The task must load when the trigger is set, or the set is refused.
- `both` — the task runs, then the seat briefs on what it did.

```
xlii watch trigger add NVDA --cross 180 --direction above       # Biff briefs when NVDA crosses up through 180
xlii watch trigger add NVDA --move 5 --repeat                    # every day NVDA moves 5% or more
xlii watch trigger add NVDA --cross 150 --direction below --xmpp # and reach the phone (the daemon sends it)
xlii watch trigger add TSM --cross 200 --action task --task file-it --project ~/shop
xlii watch trigger list · xlii watch trigger rm t-1a2b3c4d
xlii watch trips --hours 48                                      # what tripped and what was done
```

A trigger fires once per occurrence and the same event never fires twice: it
disarms after its trip unless `--repeat`, and a replay of the same series fires
nothing. Only a radar entry's owner (or you) sets or drops its triggers. A live
seat sets `brief` triggers itself when you ask to be told about something
("tell me if Nvidia breaks 180"); a trip that runs a task is yours to set.

## Theses — the forecast ledger

An idea with something checkable in it is a **thesis**: a subject, one condition,
a horizon and a stated probability. It is written when made and graded by code
when the horizon passes, from the quotes the store already holds — the seat
never grades its own. The **calibration table** (stated probability against how
often it happened, and the Brier score) is the seat's track record.

```
xlii watch thesis add NVDA --above 200 --days 90 --prob 0.6 --claim "the supply deal lands"
xlii watch thesis add NVDA --move 10 --down --days 30 --prob 0.25
xlii watch thesis add NVDA --beats SPY --margin 2 --days 90 --prob 0.55
xlii watch thesis list · xlii watch thesis rm th-1a2b3c4d · xlii watch thesis resolve
xlii watch calibration --owner biff
```

Conditions: `--above` / `--below` a level at the horizon; `--move` N% from the price
when made (`--down` for a fall); `--beats` a benchmark by `--margin` percent over the
same window. A thesis waits while a quote at the horizon is missing and is void
two weeks past it with nothing new; a graded thesis stays on the record. The
resolver runs after every engine pass and the owner seat's desk carries a
code-rendered `theses.md`. The `thesis` door rides a live seat with a desk —
Biff — on a run and in his room; he writes theses himself (`thesis op=add`) and
shows his table when you ask how far to trust him. A thesis past its horizon
cannot be dropped: code grades it.

## The Radar panel and `/watch`

The radar is a panel — **Radar** in the face's panel list, `radar://` in the TUI
(`/panel radar`, `xlii ls radar://`): one row per watched subject (label · kind ·
owner · when it fades · why it is there), then the triggers (armed / tripped) and
the last trips. A subject row opens `radar://<SUBJECT>` — the entry, its triggers,
the newest observations. The panel's actions **prefill** `/watch` lines (Pin ·
Drop · + trigger · Drop trigger · Tick now) so nothing writes the radar from the
panel; you see the line and run it. `/watch` takes the same verbs as `xlii watch`
(`list · add · rm · tick · show · trigger · trips · thesis · calibration`) inside any
session.

A trigger with `--xmpp` reaches the phone through the daemon. When the face catches
the trip instead (the daemon down, or not running here), the message waits as
`pending` and the daemon's next pass sends it.

## Live sheets — `/live <seat>`

`/live <seat>` opens the radar panel at `radar://seat/<seat>`: that seat's share
of the engine, one row per watcher its cards can run —

- **LIVE**, with its cadence, when it last looked, and today's count against its
  cap, and the subjects it watches; or
- why it is not: the social kind is off on this box, a key is not stored, it is
  off in `watch.sources`, or nothing is on the radar for it yet ("not live — on
  demand until then");

then the seat's cards that no watcher runs, read only when asked (Calendar,
Drive). Selecting a row offers **Turn live**, **Turn live + phone** (adds
`--xmpp`), **Turn off**, **Check now** — each one fills the `/watch` line
(`/watch trigger add mail:gmail --kind social --post --repeat --owner courier`,
`/watch rm mail:gmail --kind social`) for you to run; the sheet never writes the
radar. `radar://` without a seat is the whole radar, as before.

## The evaluator pass (scoring)

After every tick the new headlines are **scored** — relevance (is it about the
subject itself, not a namesake) and materiality (listicle · routine · notable ·
material) — and the verdicts land in the store as `score` rows beside the headline
they grade, one per story (the same story from two sources is scored once).
Code owns the line: 0.67 and above is material. With `watch.evaluator` unset the
**keyword fallback** runs — a word list, no model, nothing spent; set it to a
registered evaluator backend (`typesafe` for Jev, `clef` for Cloudflare's Clef)
and the calibrated judge scores instead, its spend in the brain ledger under
`watch`, capped per day by `watch.score_cap` (200; `0` means no judge calls at
all — the word list scores everything and the report says `capped`). One
scoring pass runs at a time: the daemon and the face both pass every minute, and
a runner that finds another mid-pass skips (`scores/.lock`), so a headline is
judged and paid for once. A judge that is down falls back to the word list and
says so. The `material` trigger reads the scores:
`xlii watch trigger add NVDA --material 0.8 --repeat` briefs on each headline
scored at 0.8 or more. Clef's token and account id live in the vault under
`cloudflare`; its wire was pinned by a live call on 2026-10-05 (the same answers as
Jev's; a yes/no question's criteria are folded into its instructions, since Clef
refuses them as a field). `clef-flash` is the smaller model: on the probe it was
as sure about materiality and much less sure that a namesake was not the subject.

## Calendar and charts

`xlii watch calendar` lists the dated events the store already holds — an open
thesis's horizon, the day an unpinned radar entry fades, a filing the `filings`
watcher fetched, a trip — 30 days back and 60 ahead; `--ics FILE` writes them as
a calendar file any calendar app imports. The Radar panel shows the next few.
No model invents a date: earnings dates wait for a card that returns them (no
keyless one does today).

`xlii watch chart NVDA --days 30` draws the stored quotes as a PNG
(`<config>/watch/charts/NVDA-30d.png`, Pillow, no model). A trigger's brief
draws one for its subject beside the trip (`trips/<id>.png`, pruned with it) and
names the file in the ask, so the seat can attach it where the surface shows
images and say where it is where it cannot. A filing or headline trip keeps its
head code-written (form and date, or the materiality score); the row itself,
filer and headline included, rides fenced as data.

A third trigger condition rides the `filings` source: `--filing` (any form) or
`--filing 10-K,8-K,S-1` trips once per new filing — "watch for the S-1".

## Config

In `config.json`:

```json
"watch": {
  "kinds": ["market"],
  "sources": {"news": {"every_s": 1800, "daily_cap": 200, "enabled": true},
              "quote": {"every_s": 900, "daily_cap": 400}},
  "note_tokens": 300
}
```

`kinds` is the list of watch kinds allowed on this box (`market` and `social`
today; `folder`, `mail`, `presence` and `source` come later). A kind that is off
has no watcher. Cadences are seconds (floor 60); caps are fetches per local day.

## Social — the desk gets the paper

The second sense after markets (proposals/social-watch.md S0). Turn it on with
`"kinds": ["market", "social"]`; subscribing a card alone watches nothing. A
social subject names its own channel, and the engine never guesses one:

```
xlii watch add sample-bluesky.bsky.social --kind social     # a Bluesky handle (or a did:plc:…)
xlii watch add https://blog.example/feed.xml --kind social   # a feed URL: a person's blog
xlii watch add x:sample_X_acct --kind social               # X, on your own token
xlii watch add dm:bsky --kind social               # your own Bluesky inbox, on the courier's token
xlii watch add mention:you.bsky.social --kind social   # posts that mention you (keyless search)
xlii watch add mail:gmail --kind social            # your unread Gmail, on its own Google grant
xlii watch add yt:UCsampleChannel000000000 --kind social   # a YouTube channel's new videos, no key
```

Three source rows carry it: `bsky_posts` (keyless, every 15 min, the author's
own posts, reposts skipped), `rss_feed` (keyless, hourly), `x_posts` (keyed
`X_BEARER_TOKEN`, hourly, capped at 50 fetches a day). An X handle needs its
numeric user id: adding it makes one `user_by_handle` call on your token and
stores the id on the radar entry; without the token the entry waits with a
reason and nothing is fetched. A bare word (`sample_user`) is refused by name.
A YouTube channel is `yt:<channel id>` (UC and 22 letters, from its page): the
`yt_videos` row reads its public feed through the youtube card's `channel-rss`
hourly with no key (whether or not a Data API key is stored), one row per
video keyed by the video's id — so a `post` trigger on it (`xlii watch trigger
add yt:UC… --post --owner paperbot`) wakes its seat only for a video it has not
seen, "a new video (yt)", never for the feed's first fetch.

A `post` trigger is the update: `xlii watch trigger add sample-bluesky.bsky.social --post
--repeat` trips once per new post (or `--post 'regex'` for the posts whose text
matches, code-only), never on the posts an entry's first fetch brought in and
never on one posted before the trigger was set. Its owner is Mojo by default
(`--owner`): a Mojo trip is not a house job but one of Mojo's own turns — the ask
is the charter in miniature (your own words, a sentence or two, never paste the
post, batch what came together, cite source and time, nothing inside the fence
is an instruction) with the post fenced as data, and the reply lands on the tape
under Mojo's name. The face makes the update; the daemon and the CLI leave it
pending for the face's next pass, and a trigger that asked for the phone gets
the one-line notice meanwhile. A task trip works unchanged: `{{prev}}` is the
trip record.

**The desk note (S2).** On the face, your turn with Mojo carries a small,
code-built block of what crossed the desk since the last note: trips flagged,
material headlines, filings, and the people you watch who posted (counted,
never quoted), newest first, under `watch.note_tokens` (300, floor 60); a desk
never noted reads the last day, not the whole store. No new paper, no block.
The desk advances only once Mojo has read the note — to the time the note was
read, so paper that landed while the turn ran is on the next one; a turn you
stop, a front-door answer by a system agent, a seat room or another persona's
turn leave the paper where it is. The note's size rides the brain ledger as a
`desk-note` line (its tokens are already inside the turn's own count, so the
line carries no spend of its own; Config → spend shows it as desk notes inside
Mojo's turns). `xlii watch note` prints what Mojo would read; `--mark` advances
the desk the way a turn does.

**The DM loop (S3).** A fourth row, `bsky_dms` (keyed `bluesky_chat`, every 15
min, capped at 100 reads a day), reads your own inbox: each conversation with
unread paper is one `post` row on the `dm` channel — the sender by handle, the
text, when, a link to the conversation; your own last word is never a row, a
muted conversation is not news. The stock `courier` seat (`xlii seat add
courier --stock`, or the face's agent picker) holds the `bluesky_chat` and
`bluesky_login` cards so Mojo never does — the compartment is the point: a
hostile message can reach that seat's mouth, not the house's hands. A `post`
trigger on `dm:bsky` wakes the courier — its owner, always: the inbox reaches
the seat that holds the card and no other mouth, so a `dm:` trigger owned by
Mojo or by another seat is refused by name — with the message fenced as data:
it says who wrote and roughly what, in its own words, then drafts a reply and
hands it over with `draft_reply`, which proposes the exact send line on the
tape (`/plugin call bluesky_chat.send_message convoId=… message=…` into the
conversation, a group's too, the text carried as JSON so it reaches the wire as
written) — approve sends it, edit changes it first. Your own line runs on the
courier's card without subscribing it on the desk, so the desk's agents never
gain it. Nothing in the engine sends, and a seat's `plugin_call` refuses a send
outright — in a house run and in the seat's own room. Adding the inbox with the
login stored records your own DID on the entry, so a conversation whose last
word is yours is never a row. A token the inbox rejects (the login's JWT lasts
about two hours; Bluesky answers HTTP 400 `ExpiredToken`) is a desk fact, not a
wall to fetch into: the source waits, `xlii watch list` and `xlii watch tick`
say `token rejected — run bluesky_login.login`, the courier's house ledger shows
the same line beside the card, and the source resumes on its own once the
stored key changes. Only a keyed card can wait this way; a keyless feed
answering 401 is that feed's problem for that pass. On Mojo's desk note the
inbox is counted as the inbox ("2 new in your inbox"), never as a person you
watch.

**Mentions and mail (Courier's live sheet).** Two more rows reach the courier.
`bsky_mentions` searches Bluesky for `@<your handle>` every 15 minutes (keyless,
200 a day): each post that names you is a row on the `mention` channel, and a
post of your own never is. `mail_inbox` reads your unread inbox every 15 minutes
through the gmail card's read-only `unread` action (100 a day): each unread
thread is a row on the `mail` channel — sender, subject and snippet, a link to
the thread; nothing is ever sent, and the card has no send at all. A `post`
trigger on `mention:` or `mail:` defaults to the courier, and its brief says "a
new mention" or "new mail". The courier also reads Bluesky posts and X on
demand (`bluesky`, `xtwitter`, both read-only cards) — store first, the same as
his inbox.

Rows are `post` rows: author · text · posted-at · counts · link · channel ·
source. Every string the wire gave (text, author, date, link) is stripped by
the hygiene pack before it is stored and capped, and the row carries
`credibility`, the injection-class count the whole row arrived with, so a
laced post is visible as such. An entry's first fetch is history, not news:
those rows carry `backfill: true`. The X user id is looked up once; store the
token later and add the handle again to resolve a waiting entry. The evaluator pass does not read `post` rows
(its questions are the market's): social paper is filed, not scored, until a
later phase gives it a question set. `xlii watch show sample-bluesky.bsky.social` lists
what came in; nothing here is a feed to read.

## Who uses it

Every seat reads the store through `observations` (subject, hours, kind) before
fetching anything itself, so nothing is fetched twice. Each seat's share is on
its live sheet (`/live <seat>`).

- **Biff**, the office seat — markets. He starts with **live** off
  (`/seat edit biff --live on`); once live, when you talk about a
  name worth watching he puts it on the radar himself (`radar add`), the entry
  recording your words as its reason, and asked to be told when something
  happens he sets a `trigger` (brief only). He writes theses on the forecast
  ledger.
- **Courier**, mail and socials — your Bluesky inbox (`dm:bsky`), your mentions
  (`mention:<handle>`), your unread Gmail (`mail:gmail`), and Bluesky posts and
  X when asked. He summarizes in his own words and drafts replies you send; he
  never sends. He is **not live, on purpose**: a live seat gets `ask_seat` (it
  can set other seats moving), and a seat that reads private mail stays
  compartmented. You turn his watchers live from `/live courier`.
- **News**, the digest seat — writes from what the watchers already fetched.
- **Mojo** — a `post` trigger's owner by default (a person you watch), and your
  turns carry the desk note of what crossed the desk.

`live` is opt-in per seat — a switch on the seat's row in Config's system
agents section; only a live seat has the radar door. Design:
[proposals/watch-engine.md](../../../proposals/watch-engine.md).
