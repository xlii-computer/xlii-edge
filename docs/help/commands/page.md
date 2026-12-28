# xlii page

`xlii page` publishes a page from this box to your **pages onion**, a second
onion address xlii's tor publishes next to the face's door. It is like sharing
an artifact, but the page lives on your machine, and the link reaches it over
Tor with no server you rent, no domain and no public IP.

```
xlii tor setup --door 8780 --pages 8790 --force   # once: add the pages onion (then restart xlii's tor)
xlii page serve                                    # the read-only server the pages onion fronts
xlii page publish ./proposal --check               # nothing published: what would go up, what will break
xlii page publish ./proposal                       # a snapshot; prints its link and fingerprint
xlii page publish ./proposal --update <slug>       # the next version, same link
xlii page ls
xlii page deal <slug> --client sample-org          # sample-org's own link; the bare link closes
xlii page deal <slug> --revoke sample-org          # sample-org's link answers 404; others keep working
xlii page deal <slug>                              # the client links
xlii page inbox                                    # clients' answers (comment, changes, accept)
xlii page inbox --show <id>                        # one answer in full, its signature checked
xlii page key <slug> sample-org ~/sample-org.pub   # pin sample-org's public key (confirm its SHA256 with them)
xlii page pay <slug> --amount "0.015 BTC" --address bc1q…   # on an accepted version: what to pay, where
xlii page unpublish <slug>
```

- **publish** copies a file or folder (with an `index.html`) as a snapshot,
  and prints the page's link (`http://<pages-onion>.onion/<slug>/`, always the
  current version), the fixed link to this version (`…/<slug>/v<N>/`), and its
  **fingerprint**, a sha256 over every file. The slug is 128 random bits:
  nobody can guess a page, so the link is the key.
- Before anything is copied, publish reads every text file for strings that
  name you: your home path, user name and host, the house's addresses, and
  anything under `redact_also` (the same list as paranoid mode's `/redact`).
  A page that names you stops with each hit listed. Edit it, or publish with
  `--yes`.
- Hidden files and folders (`.git`, `.env`, any name starting with a dot) are
  left out, since the server never serves them. In a git folder, so is
  whatever `.gitignore` excludes (`node_modules/`, caches). Publish names
  what it left out.
- Only regular files are taken: a symlink among them refuses the publish.
  At most 2,000 files and 50 MB; over the cap, the refusal names the
  heaviest folders.
- Publish lists what **will break on the onion**, without stopping:
  - a link starting with `/` (`src="/app.js"`): a page lives under
    `/<slug>/`, so it lands on the onion's root and 404s. Write
    `src="app.js"` instead.
  - a script, style, font, image or frame loaded from another site (Google
    Fonts, a CDN): the page's policy blocks it. Copy what it serves into the
    page.

  A link someone clicks to another site (`<a href="https://…">`) is fine.
- `xlii page publish <folder> --check` publishes nothing: it prints what would
  go up, what is left out, what will break and what names you.
- **serve** answers on `127.0.0.1` only, GET and HEAD only. `/` and any slug
  nobody was given answer 404, and so does a folder with no `index.html`;
  nothing lists the pages. Every answer carries a strict content policy, so a
  page cannot load anything from outside, send anything out or be framed. The
  log never writes a path, since a path holds a slug.
- **unpublish** removes the page and every version of it; its link answers 404.
- **deal** gives each client their own link, `http://<pages-onion>.onion/c/<token>/`
  (a fresh 128-bit token, with a QR). The link holds no trace of the page's
  slug. Once a page has a client link it is a **deal**: its bare link answers
  404, so each client's link is the only way in, and revoking one really
  shuts that client out. Every client sees the current version; the bottom of
  each HTML page shows the version and its whole fingerprint, written by the
  server, so a client can name exactly what they read. `…/c/<token>/v<N>/`
  shows a fixed version. Revoking the last client leaves the bare link closed.
- **The form.** The footer links to `…/c/<token>/respond`, a form the server
  makes: **comment**, **ask for changes** or **accept**, and a text box. It
  names the version by its fingerprint. A sent answer is stored as one record
  for you to read, and nothing runs because of it: no command, no model, no
  seat. An answer about a version that is no longer current says so, and an
  accept of one is flagged. Answers are capped (16 KB, 4,000 characters, a few
  per link per hour, 500 per page), and tor's proof-of-work defense is on for
  the pages onion. Hidden characters (zero-width, bidi) are stripped and
  counted; an answer that carried several is marked **quarantined**. Your
  tape gets one note per answer, with who, which choice and which version,
  but never the client's text.
- **A signed accept.** The form also offers an optional signature: the client
  runs `ssh-keygen -Y sign -n xlii-deal` over one line,
  `xlii-deal:<deal id>:v<N>:<fingerprint>`, and pastes what it prints. The
  first time, they can also paste their **public** key; the form refuses
  anything shaped like a private key, and nothing here ever needs one. The
  deal id is a hash, so a signature shown to someone else never opens the
  page.
- **key** pins a client's public key on a deal: `xlii page key <slug> sample-org
  ~/sample-org.pub` (or the line itself), or `--from-answer <id>` for the key an
  answer offered. It prints the key's `SHA256:` fingerprint. Confirm it with
  the client over another channel (a call, in person), because anyone could
  have sent that key the first time. Pins outlive a revoked link.
  `xlii page key <slug>` lists them.
- The inbox checks each signature when you read it (`ssh-keygen -Y verify`
  against the pinned key, on your side, never in the pages server) and says
  **signed by SHA256:… on v<N>**, or names why not: another namespace,
  another key, another version's line, another deal's line, or altered text.
  A good signature is evidence that whoever holds that key accepted that
  exact version. It is not a legal signature.
- **pay** puts a payment block on an accepted deal: `xlii page pay <slug>
  --amount "0.015 BTC" --address <your receive address> [--reference …]`. It
  refuses unless a client accepted the current version, and it belongs to
  that version: publish a new one and the block stops showing until you set
  it again. Clients see a **payment** link at the bottom of the page. It
  leads to the amount, a reference (by default the deal id and version) and
  the address as text and as a QR. The page has no form and takes nothing.
  Use one fresh address per deal, so a payment in your wallet lines up with
  its deal. xlii only shows it; your wallet confirms the money. An address
  shaped like a private key or a seed phrase is refused, and so is an
  answer whose text holds a card number.
- **inbox** reads the answers: `xlii page inbox [slug]` lists them,
  `--show <id>` prints one in full, `--clear <slug>` deletes a page's answers
  once you have read them. Every answer is a stranger's text: read it as
  data, and never paste it to a seat as a request.

In a session, `/page …` runs the same commands (all but `serve`), and the
face's **Onion pages** panel (`onion://`) lists tor, your pages, their
clients, answers and payment blocks, with buttons that prefill those `/page`
lines. The panel shows names and summaries only. A client's link and an
answer's text appear only when you run the command.

Visitors open the link in Tor Browser. The page is up while this box and
xlii's tor run (`xlii tor service install` keeps tor up across reboots).
