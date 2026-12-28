---
id: gcal
name: Google Calendar
style: instrument
description: Your Google Calendar on its own grant — the primary calendar's events from now for N days, or a day's agenda, in this box's time zone; and, with the events grant, ONE event added on your line every time (no guests, nobody invited), its preview showing exactly the event
categories: [calendar, google, instrument]
effect: external-write
trust: always-confirm
risk: observe
plan: false
untrusted_label: calendar entries (Google Calendar)
probe:
  module: urllib
transport:
  kind: argv
actions:
  - id: upcoming
    description: The primary calendar's events from now for the next N days (7 by default, 90 at most) — when, title, place, who sent it
    risk: observe
    untrusted_output: true
    output: interpret
    timeout: 60
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gcal", "upcoming", "--days=${days}"]
    params:
      days: {default: "7", description: "How many days ahead, 1 to 90"}
  - id: agenda
    description: The events of one day — or of N days from it — from local midnight (today by default)
    risk: observe
    untrusted_output: true
    output: interpret
    timeout: 60
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gcal", "agenda", "--date=${date}", "--days=${days}"]
    params:
      date: {default: "today", description: "YYYY-MM-DD, today or tomorrow"}
      days: {default: "1", description: "How many days from it, 1 to 31"}
  - id: propose-event
    description: Add ONE event to the primary calendar — title, start (YYYY-MM-DD HH:MM in this box's time, or YYYY-MM-DD for all day), minutes or days, place, notes — no guests, nobody invited; the owner's line every time; needs the calendar connected with --events
    risk: capture
    plan: true
    output: raw
    timeout: 60
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gcal", "propose-event", "--title=${title}", "--start=${start}",
           "--minutes=${minutes}", "--days=${days}", "--location=${location}", "--notes=${notes}"]
    params:
      title: {required: true, description: "The event's title"}
      start: {required: true, description: "YYYY-MM-DD HH:MM in this box's time zone, or YYYY-MM-DD for an all-day event"}
      minutes: {default: "60", description: "How long a timed event is, in minutes"}
      days: {default: "1", description: "How many days an all-day event spans, 1 to 14"}
      location: {default: "", description: "Where (one line)"}
      notes: {default: "", description: "The event's notes"}
---

# Google Calendar

Your primary Google Calendar through Google's own API, on a grant of its own.

**Connect it once.** The Google OAuth client you stored with the `gdrive`
card (`gdrive.set`) signs this card in too. Enable the **Google Calendar API**
in the same Google Cloud project, then run, in a terminal:

```
xlii auth google calendar            # read only
xlii auth google calendar --events   # read, and add events (propose-event)
```

It prints the scopes it asks for, opens Google's consent page, and keeps the
grant in its own vault slot (`xlii:google:calendar`), which no card can read.

- `calendar.readonly` lets it see your calendars and their events.
- `calendar.events` (only with `--events`) lets it view and edit events on
  all your calendars. This card only ever adds one event to the primary
  calendar, on your approve, with no guests. Its token reaches nothing else.

**Actions.**

```
/play gcal upcoming days=7
/play gcal agenda date=tomorrow
/play gcal propose-event title='Dentist' start='2026-10-21 14:30' minutes=45 location='Main St'
```

`upcoming` lists the events from now for N days. `agenda` lists one day's
events from local midnight (`days=` for more). Each line shows when, the
title, the place, and who sent it when it is someone else's invitation.
Times are this box's time zone, and its offset is written out. A title or a
place is a stranger's words (anyone can invite you), so a seat reads them
fenced, as data.

`propose-event` adds one event: a timed one from `start=` for `minutes=`, or
an all-day one when `start=` is a date (`days=` for more than one day). It
never adds guests, so nobody is invited and no mail goes out. It is **your
line every time** (`plan: true`). The preview under a proposal shows exactly
the event. A grant connected without `--events` refuses it before anything is
sent.

**Who holds it.** The stock `secretary` seat holds it (speak-easy #67; moved
from `courier` so calendar has one holder; an installed seat gets updated on
`/seat restock`), and it adds a line to a seat's prompt only once its Google
compartment is signed in. It is also yours: `/play`, or `/plugin call
gcal.<action>`. `xlii watch calendar` is something else: the watch store's own
dated events, which read no Google calendar.

**Disconnect.** `xlii auth google calendar --disconnect` forgets the grant on
this install. Remove xlii's access at https://myaccount.google.com/permissions
to end it at Google, for every Google card at once.
