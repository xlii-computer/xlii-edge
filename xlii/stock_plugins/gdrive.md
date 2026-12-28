---
id: gdrive
name: Google Drive
style: instrument
description: Google Drive on the node network — paste your own OAuth client here (it serves the gmail and gcal cards too), then /remote gdrive connect (or xlii auth google drive) signs Drive in, read-only; the drive lists under remote://, and export reads a Google Doc as markdown or text, a Sheet as CSV, Slides as text
categories: [storage, cloud, documents, google, instrument]
effect: read-only
trust: subscription
auth_type: oauth
risk: observe
plan: false
untrusted_label: a Google Drive file's words
probe:
  module: urllib
transport:
  kind: argv
actions:
  - id: set
    description: Store your Google OAuth client (Desktop app) id and secret in the vault — the one client Drive, Gmail and Calendar each sign in with
    risk: act
    params:
      GDRIVE_CLIENT_ID: {store: true, required: true, description: "OAuth client ID — ends in .apps.googleusercontent.com"}
      GDRIVE_CLIENT_SECRET: {secret: true, store: true, required: true, description: "OAuth client secret"}
    output: raw
  - id: export
    description: Read a Google Doc as markdown or text, a Sheet as CSV (its first sheet) or a Slides deck as text — named by its path in My Drive, id:<its id> or its docs.google.com link (a bare value is always a path); at most 4 MiB, 16,000 characters shown, or kept whole as a NEW file (to=)
    risk: observe
    untrusted_output: true
    output: interpret
    timeout: 90
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gdrive", "export", "--file=${file}", "--as=${as}", "--to=${to}"]
    params:
      file: {required: true, description: "Its path in My Drive (Notes/Story), id:<its id>, or its docs.google.com link — a bare value is always a path"}
      as: {default: "auto", enum: [auto, markdown, text, csv], description: "auto (a Doc → markdown, a Sheet → csv, Slides → text), markdown, text or csv"}
      to: {default: "", kind: dest, description: "A NEW file to keep the whole export in (a seat's own area); unset shows it"}
---

# Google Drive

Google Drive as a cloud drive on the node network (`remote://`, then
`gdrive://<folder>/<file>`). It signs in with Google's own method for desktop
apps. xlii ships no Google client of its own, so you bring one. It's a few
minutes in Google's console, once per Google account:

1. Open **console.cloud.google.com**, create or pick a project.
2. **APIs & Services → Library**: enable the **Google Drive API**.
3. **APIs & Services → OAuth consent screen**: user type *External*, fill the
   app name and your email, add yourself under **Test users**.
4. **APIs & Services → Credentials → Create credentials → OAuth client ID**,
   application type **Desktop app**. Copy the client ID and client secret.
5. In xlii: `/plugin subscribe gdrive`, then run `gdrive.set` and paste both.
   They go to the vault, never to a file.
6. `/remote gdrive connect` opens Google's consent page in your browser. Approve
   it. xlii catches the reply on a local port and stores the refresh token in
   the vault.

After that, Google Drive lists under **cloud** in the Remotes panel. Docs,
Sheets and Slides read as plain text or CSV. Access is **read-only**
(`drive.readonly`). `/remote gdrive status` shows the state,
`/remote gdrive disconnect` forgets it on this install. `xlii auth google
drive` is the same sign-in from a terminal; `xlii auth google status` shows
every Google card's.

**One client, one grant per card.** The client you stored here is the only
one xlii uses for Google. The `gmail` and `gcal` cards sign in with it too,
each on its own (`xlii auth google gmail`, `xlii auth google calendar`), and
each grant is its own token in its own reserved vault slot
(`xlii:google:drive`, `…:gmail`, `…:calendar`). No card can read those slots,
and each card's script asks only for its own. Enable the **Gmail API** and
the **Google Calendar API** in the same project before you connect those.

**Export.** `/play gdrive export file=Notes/Story` reads a Google Doc as
Markdown (or `as=text`), a Sheet as CSV (`as=csv`, its first sheet) and a
Slides deck as text. `file=` takes the file's path in My Drive, `id:<its id>`, or its
`docs.google.com` link. At most 4 MiB is read and 16,000 characters are
shown. `to=<new file>` keeps the whole export as a new file instead, and it
never writes over anything; a seat may keep one only in its own area. What a
file says is a stranger's words, so a seat reads it fenced, as data.

A drive rclone already mounts (for example `~/gdrive`) lists under **drives**
without any of this. This card is for an install that has no such mount.
