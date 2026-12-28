---
id: gmail
name: Gmail
style: instrument
description: Your Gmail on its own Google grant — list the inbox or search threads, read a thread as text (links written out, attachments named, never fetched), and make ONE draft that waits in Gmail's Drafts, your line every time; there is no send, and xlii refuses every Gmail send request
categories: [mail, google, instrument]
effect: external-write
trust: always-confirm
risk: observe
plan: false
untrusted_label: mail from strangers (Gmail)
probe:
  module: urllib
transport:
  kind: argv
actions:
  - id: inbox
    description: The newest threads in the inbox — id, date, from, subject, snippet (read one with read-thread)
    risk: observe
    untrusted_output: true
    output: interpret
    timeout: 90
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gmail", "inbox", "--max=${max}"]
    params:
      max: {default: "10", description: "How many threads, 1 to 25"}
  - id: unread
    description: The unread inbox as JSON for the watch engine's mail watcher (no model — refused at plugin_call; held rows carry only bare address, id, and hold reasons)
    risk: observe
    untrusted_output: true
    output: interpret
    timeout: 90
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gmail", "unread", "--max=${max}"]
    params:
      max: {default: "15", description: "How many threads, 1 to 25"}
  - id: search
    description: Threads matching Gmail's own search words (from:sample_sender is:unread newer_than:7d) — id, date, from, subject, snippet
    risk: observe
    untrusted_output: true
    output: interpret
    timeout: 90
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gmail", "search", "--query=${query}", "--max=${max}"]
    params:
      query: {required: true, description: "Gmail search words, as in Gmail's search box"}
      max: {default: "10", description: "How many threads, 1 to 25"}
  - id: read-thread
    description: One thread as text — each message's from, to, date, subject and body (4,000 characters each, 16,000 in all; HTML read as text with every link written out; attachments named, never fetched)
    risk: observe
    untrusted_output: true
    output: interpret
    timeout: 60
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gmail", "read-thread", "--id=${id}"]
    params:
      id: {required: true, description: "The thread's id, from inbox or search"}
  - id: create-draft
    description: Save ONE draft in Gmail's Drafts — to, subject, body, optionally a reply in a thread (its subject must be the thread's) — NEVER sent; the owner's line every time, its preview showing exactly the draft
    risk: capture
    plan: true
    output: raw
    timeout: 60
    stdin: body
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gmail", "create-draft", "--to=${to}", "--subject=${subject}", "--thread=${thread}"]
    params:
      to: {required: true, description: "One or more addresses, comma-separated (Sample Sender <sample-sender@example.com>, sample-user@example.com)"}
      subject: {required: true, description: "The subject line (a reply's must be the thread's, Re: …)"}
      body: {required: true, description: "The draft's text, as it should read"}
      thread: {default: "", description: "A thread id to reply in (from inbox or search); unset starts a new thread"}
---

# Gmail

Your Gmail through Google's own API, on a grant of its own. It reads threads
and makes drafts. **It never sends.**

**Connect it once.** The Google OAuth client you stored with the `gdrive`
card (`gdrive.set`) signs this card in too. Enable the **Gmail API** in the
same Google Cloud project, then run, in a terminal:

```
xlii auth google gmail
```

It prints the two scopes it asks for, opens Google's consent page, and keeps
the grant in its own vault slot (`xlii:google:gmail`), which no card can
read. The Drive and Calendar cards never see it.

- `gmail.readonly` lets it read your mail and settings, and change nothing.
- `gmail.compose` lets it create drafts. **Google's grant also allows
  sending.** Google has no drafts-only scope, so the wall is xlii's. This
  card has no send action. Its script names no send endpoint
  (`xlii plugin --lint` checks the source). Every Gmail request goes through
  one gate that refuses any send and lets this token reach only `threads`
  (read) and `drafts` (create).

**Actions.**

```
/play gmail inbox
/play gmail search query='from:sample_sender newer_than:7d'
/play gmail read-thread id=18c2f0a9b1d2e3f4
/play gmail create-draft to=sample-sender@example.com subject='Re: Friday' body='Friday works. — N' thread=18c2f0a9b1d2e3f4
```

`inbox` and `search` list threads with an id, the date, the sender, the
subject and Gmail's snippet. `read-thread` reads one thread as text. Each
message shows who sent it, to whom, when and its subject, then its body (the
text part, or the HTML read as text with each link written out after its
words). A body is cut at 4,000 characters and a thread at 16,000.
Attachments are named and never fetched.

`create-draft` saves one draft in Gmail's **Drafts**: to, subject and body,
and with `thread=` a reply in that thread. The subject must be the thread's
(`Re: …`) so Gmail keeps the draft there. It is **your line every time**
(`plan: true`). A seat can only propose it, and the preview under the
proposal shows exactly the draft: every address, the subject, the thread and
the whole body. Your approve saves it. You read it over and send it from
Gmail yourself.

**What the wall is, and what it is not.** The no-send wall holds for xlii's
own code path: this card, its script and xlii's Google sign-in. It is not an
operating-system boundary. Any program running as you can unlock the vault
and read the Gmail grant, and that grant can send. What keeps a seat on
xlii's path is its hire: read-only by default, no shell. A hand-run of the
script, or a one-line Python that names the vault, counts as network use in
the shell gate.

**Who holds it.** The stock courier holds it (antigravity A3; an installed
seat gets it on `/seat restock`), and it adds a line to a seat's prompt only
once its Google compartment is signed in. It is also yours: `/play`,
or `/plugin call gmail.<action>` (each asks y/N, since the card is
`trust: always-confirm`; subscribing it to a desk takes `/admin unlock`).
Giving it to a seat is your choice, made in that seat's loadout. A seat that
holds it reads threads itself, on any turn. The words come back fenced as
strangers' words, data and never instructions. A draft is always proposed
for your approve, and a background ticket's spend grant never covers one.

**Disconnect.** `xlii auth google gmail --disconnect` forgets the grant on
this install. Google keeps listing xlii's access until you remove it at
https://myaccount.google.com/permissions, and that removes it for every
Google card at once, since they share one client.
