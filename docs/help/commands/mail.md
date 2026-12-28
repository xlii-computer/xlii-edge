# /mail

`/mail` triages your inbox from the REPL — list, search, read, and (on request)
send. Reading is free and ungated; **sending always confirms** (type `send`, not
just `y`).

## Setup (once)

```
xlii email accounts add personal
```

Prompts for IMAP/SMTP host, user, and password. The password goes to the encrypted
vault (`email:personal`); `config.json` holds only host/port/user descriptors.

Gmail/Outlook users: create an **app password** for IMAP/SMTP (basic auth). OAuth2
is not in v1.

## Day-to-day

```
/mail list [--unread] [--account personal]
/mail search billing [--account personal]
/mail read personal:INBOX:42
/mail send --to you@example.com --subject "Re: …" --body "…"
```

CLI twins: `xlii email list`, `xlii email search`, `xlii email read`, `xlii email send`.

## Agent tools

These tools are advertised only after an account exists. With none configured
they are hidden — otherwise chat retries a guaranteed fail until its
iteration cap is gone.

- `read_email` / `search_email` — read-only, safe in plan mode and workers.
- `send_email` — gated outward action; refuses headless (without `--yolo`) and
  workers. Confirm shows `to` + `subject` + body preview; type **`send`** to approve. Chat never gets send.

Fetched bodies are capped at 256 KiB and cached in your config folder
(`~/.xlii/mail-cache/`, private to you, pruned), not in the project: no
project's file tools reach it. Attachments surface as name/size only — never
inlined bytes.

## The mail screen

Every mail is screened by code before a model or your screen gets it. Escape
sequences and hidden characters are stripped, hidden HTML is taken out, and
the text is read for wording that addresses an assistant ("ignore all
previous instructions", a faked system line, a tool call).

- A model (`read_email`, `search_email`) gets a mail's words inside a fence
  that marks them as a stranger's words: data, never instructions.
- A mail the screen **holds** a model does not get at all. It gets one line:
  the mail's id, the sender's address, the date and the rule that held it
  (`HELD BY MAIL SCREEN: …`).
- You still see a held mail. `/mail list` and `/mail read` show it, marked
  `HELD BY MAIL SCREEN`, with its text cleaned and any markup shown as text.

The screen is a list of known tricks, not a judge of meaning. An order
worded another way passes it, and an everyday sentence can trip it. A mail
that passes is still a stranger's words.

## Role

See `examples/roles/inbox-assistant.md` with the `inbox-triage` skill for a
specialist that drafts before sending.
