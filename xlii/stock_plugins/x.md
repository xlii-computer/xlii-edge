---
id: x
name: X (your account)
style: instrument
description: Your own X account on its own sign-in — who is signed in, the posts that mention it, and ONE post or reply as it, your line every time (the preview shows exactly the text); paste your X app's client id here, then xlii auth x signs the account in
categories: [social, x, instrument]
effect: external-write
trust: always-confirm
auth_type: oauth
risk: observe
plan: false
untrusted_label: posts from strangers (X)
probe:
  module: urllib
transport:
  kind: argv
actions:
  - id: set
    description: Store your X app's OAuth 2.0 client id (and its secret, for a Web App) in the vault — xlii auth x signs the account in with it
    risk: act
    params:
      X_CLIENT_ID: {store: true, required: true, description: "OAuth 2.0 Client ID (developer.x.com → your app → Keys and tokens)"}
      X_CLIENT_SECRET: {secret: true, store: true, default: "", description: "OAuth 2.0 Client Secret — a Web App's only; leave empty for a Native App"}
    output: raw
  - id: me
    description: Who is signed in — handle, name, id, bio, follower and post counts
    risk: observe
    output: interpret
    timeout: 60
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.x_account", "me"]
  - id: mentions
    description: The newest posts that mention the signed-in account — id, date, author, the post it answers, its text, and ANSWERED when the posted log shows this account already replied ($0.001 a post read on X's meter)
    risk: observe
    untrusted_output: true
    output: interpret
    timeout: 60
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.x_account", "mentions", "--max=${max}", "--since=${since}"]
    params:
      max: {default: "10", description: "How many, 5 to 100"}
      since: {default: "", description: "Only posts newer than this post id"}
  - id: watch
    description: The mentions since the last watch read, as JSON (id, date, author, the post it answers, text) — the watch engine's x_mentions watcher reads it on a timer, with no model; a quiet hour reads nothing and costs nothing
    risk: observe
    untrusted_output: true
    output: interpret
    timeout: 60
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.x_account", "watch"]
  - id: reply
    description: Post ONE reply as the signed-in account to the post named — the owner's line every time, its preview showing exactly the text; needs xlii auth x --post ($0.015 on X's meter)
    risk: act
    plan: true
    output: raw
    timeout: 60
    stdin: text
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.x_account", "reply", "--to=${to}"]
    params:
      to: {required: true, description: "The post it answers — its id (mentions lists them), or its x.com/…/status/… link; a handle is not a post"}
      text: {required: true, description: "The reply, at most 280 characters, as it should read"}
  - id: post
    description: Post ONE new post as the signed-in account — the owner's line every time, its preview showing exactly the text; needs xlii auth x --post ($0.015 on X's meter)
    risk: act
    plan: true
    output: raw
    timeout: 60
    stdin: text
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.x_account", "post"]
    params:
      text: {required: true, description: "The post, at most 280 characters, as it should read"}
---

# X (your account)

Your own X account through X's API, on a sign-in of its own. It reads who you
are and the posts that mention you, and it posts **one** post or reply at a
time — **your line every time**.

The `xtwitter` card is the other half: public search and lookups on an
app-only token, which can never act as an account.

**Connect it once.**

1. At https://developer.x.com/en/portal/projects-and-apps open your app's
   **User authentication settings**: turn on **OAuth 2.0**, pick **Native
   App** (or Web App, which also gives a client secret), and add the callback
   URL **exactly** `http://127.0.0.1:8737/callback`. X matches it letter for
   letter, port included.
2. Store the app: `/play x set X_CLIENT_ID=…` (and `X_CLIENT_SECRET=…` for a
   Web App).
3. In a terminal, signed in to X as the account that should answer:

```
xlii auth x           # read: who you are, your mentions
xlii auth x --post    # read + post (tweet.write)
```

It prints the scopes it asks for, opens X's consent page, catches the answer
on `127.0.0.1:8737`, and keeps the sign-in in its own vault slot (`xlii:x`),
which no card can read. `--port N` uses another port; register that one
instead.

- `tweet.read`, `users.read` read the posts and accounts the account can see.
- `offline.access` keeps it signed in until you revoke it.
- `tweet.write` (only with `--post`) posts as the account.

**Actions.**

```
/play x me
/play x mentions max=20
/play x reply to=1858000000000000000 text='Thanks — the install guide is pinned.'
/play x post text='xlii v2 is on PyPI.'
```

`mentions` lists the newest posts that mention you: the id, when, who, the
post it answers, and the text. A mention you already answered says so
(`ANSWERED`, from `x-posted.jsonl`), and the watch never wakes a seat for it. Their words are strangers' words, fenced
before any brain reads them.

`reply` and `post` send **one** post. Each is **your line every time**
(`plan: true`): a seat can only propose it, and the preview under the
proposal shows exactly the text, its length and the post it answers. Your
approve posts it. A background ticket's spend grant never covers one. The
text is at most 280 characters, with no control or invisible characters, so
what the preview shows is what X gets.

**What the token can reach.** Every request goes through one gate. The token
reaches `users/me`, your own `mentions` and `POST /2/tweets` with only the
text and the post it answers. Nothing else: no DMs, likes, follows,
reposts, deletes or media. That wall holds for xlii's own code path. It is not
an operating-system boundary: any program running as you can unlock the
vault and read the sign-in.

**Cost.** X bills per request on your developer account: about $0.001 per
mention read and $0.015 per post (docs.x.com pricing, 2026-11). Set a
monthly cap in the developer console.

**Disconnect.** `xlii auth x --disconnect` forgets the sign-in on this
install and asks X to revoke it. If X does not confirm, remove the app at
https://x.com/settings/connected_apps.
