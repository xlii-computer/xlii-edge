# /browser

Hand the agent a browser it may **act** in, not just read.

```
/browser                 posture, page, and whether the agent may act here
/browser work <url>      open a WORK session (a visible window)
/browser read            drop back to read-only; the session stays open
/browser close           close the browser
```

The agent's own `browser open` is always a **read** session: it can open
pages, read them, take snapshots — never click or type. Only your
`/browser work` line opens a **work** session, and even then the agent acts
only where you said it may, in `config.json`:

```json
"browser_work": {
  "sites": {"pandora.com": "auto", "evernote.com": "auto", "mybank.com": "ask"},
  "deny_paths": {"pandora.com": ["/account/billing", "/upgrade"]}
}
```

- **Allow list, strictly.** A site not listed (itself or a parent domain) stays
  read-only.
- **Deny paths** carve pages out of a listed site — billing, cancel, upgrade.
- **`auto`** — an innocent account: the agent clicks, types and submits.
- **`ask`** — real money: a button press or a form submit waits for your yes;
  following links and typing into fields do not.
- **Passwords are yours.** The agent never types into a password field; log in
  by hand in the window it is working.

In a work session the agent acts by ref from its latest snapshot — `click e3`,
`type e1 "hello"` (`submit` presses Enter), `select e6 "French"`, `press
Enter`, `scroll down` — and gets a fresh snapshot after each act. A ref that
is gone is refused; it snapshots again rather than guess.

See also: `/remote`, the `browser` tool's `snapshot`.
