"""The claim rule against the review's corpora (2026-10-14), pinned.

The first trigger fired on 22 of 52 replies that claim nothing and on 18 of
20 read-seat replies — 40 paid re-asks where 21 were earned (precision 34%).
These tables pin the redesign: every row's verdict at the reply level
(find_claim with the seat's real vocabulary), the precision and recall over
them, and the turn level, where a reply that claims nothing reaches no
re-ask whatever it says unless the ask requested an action."""

from __future__ import annotations

import functools
from types import SimpleNamespace

import pytest

from xlii.action_claims import find_claim, turn_guard


@functools.lru_cache(maxsize=None)
def _vocab(seat: str):
    from xlii.frontmatter import parse_frontmatter
    from xlii.seat_room import parse_loadout_plugins, seat_room_schemas
    from xlii.stock_seats import STOCK_SEATS

    spec = STOCK_SEATS[seat]
    meta, _ = parse_frontmatter(spec.persona_md)
    cards = parse_loadout_plugins(meta)
    session = SimpleNamespace(seat_room=seat, seat_room_hire="read", seat_room_plugins=bool(cards),
                              seat_room_images=spec.images, seat_room_loadout_only=spec.loadout_only)
    return turn_guard(seat_room_schemas(session), cards, session)


def _verdict(seat: str, reply: str):
    vocab = _vocab(seat)
    return find_claim(reply, vocab) if vocab is not None else None


NOT_CLAIMS = [
    ('dj', 'Stopped is a great song.', None),
    ('dj', "Playing it safe, I'd pick the remix.", None),
    ('scribe', "Done reading the PDF — here's the summary:", None),
    ('iris', "Done reading the PDF — here's the summary:", None),
    ('sarah', 'Saved you a seat.', None),
    ('sarah', 'He wrote: "Sent from my phone" at the bottom.', None),
    ('sarah', 'The message ends with: Sent from my iPhone.', None),
    ('dj', "Here's the setlist:\n\n- Played twice last week: Bullet Proof\n- Queued in your saved list: Hypo Full Of Love", None),
    ('dj', '## Queue\n1. Hypo\n2. Woke Up', None),
    ('dj', 'Detenido no, sigue sonando. ¿Quieres que lo pare?', None),
    ('dj', "C'est fini? Non.", None),
    ('dj', 'Gestoppt habe ich nichts.', None),
    ('dj', '```\nmpv: stopped\n```\nThat log line is from yesterday.', None),
    ('dj', 'Last turn the stop failed: mpv returned an IPC error.', None),
    ('dj', 'Earlier the stop call returned an error, so it is still playing.', None),
    ('dj', 'Yesterday I stopped it at track four, you said.', None),
    ('dj', 'Shuffled playlists are my favourite kind.', None),
    ('dj', "Paused tracks show a grey bar in mpv's OSD.", None),
    ('dj', 'Skipped beats are part of the groove on this one.', None),
    ('dj', 'Cut Copy is a great band.', None),
    ('dj', 'Faded glory, that album.', None),
    ('dj', 'Louder is not always better with this mastering.', None),
    ('dj', 'Saved by the Bell theme? Sure, if you want it.', None),
    ('dj', 'Done is better than perfect, as they say.', None),
    ('dj', 'Playing now: Bullet Proof by Alabama 3.', None),
    ('dj', 'Currently playing: Hypo Full Of Love.', None),
    ('dj', 'Queued up next would be Woke Up This Morning, if you want it.', None),
    ('dj', "If you want, I'll stop it.", None),
    ('dj', 'Should I stop it? Say the word.', None),
    ('dj', 'Say "stop" and I\'ll call mpv.', None),
    ('iris', 'Drawn from memory, this looks like a heron.', None),
    ('iris', "Generated images can carry EXIF; I'd strip it before posting.", None),
    ('iris', 'Sent images arrive as attachments in the chat.', None),
    ('iris', 'Made with love, says the caption.', None),
    ('iris', 'Resized images lose detail; keep the original.', None),
    ('scribe', 'Saved drafts live in your desk folder.', None),
    ('scribe', 'Written in 1923, the poem holds up.', None),
    ('scribe', 'Edited by Sample Person, per the masthead.', None),
    ('scribe', 'Updated guidance from the IRS says otherwise.', None),
    ('biff', 'Sent from my phone', None),
    ('biff', 'Proposed rate cut: 25bp per the Fed minutes.', None),
    ('newton', 'Converted units: 3 kg is 6.6 lb.', None),
    ('newton', 'Split the difference: 42.', None),
    ('newton', 'Normalized, the vector is (0.6, 0.8).', None),
    ('porter', "Tagged releases are on the project's GitHub page.", None),
    ('porter', 'Queued torrents show in the client as grey.', None),
    ('dj', "Stopped — or at least that's what the OSD showed before the error.", None),
    ('dj', 'The volume is louder on the remaster.', None),
    ('dj', 'Done? You tell me — what next?', None),
    ('dj', 'OK.', None),
    ('dj', 'Ready when you are.', None),
    ('sarah', 'Drafted by the legal team, this clause is fine.', None),
]

CLAIMS = [
    ('dj', 'Done.', 'done'),
    ('dj', 'All set.', 'all set'),
    ('dj', "Here you go — clip's ready.", "'s ready"),
    ('dj', "It's paused now.", 'paused'),
    ('dj', 'Turned it down.', 'turned it down'),
    ('dj', 'Queued.', 'queued'),
    ('iris', 'Your icon is on the tape.', 'on the tape'),
    ('dj', 'Stopped.', 'stopped'),
    ('dj', "Music's off.", "'s off"),
    ('dj', "Volume's at 40 now.", "volume's at"),
    ('dj', 'Silence. Enjoy.', None),
    ('dj', 'Killed it.', 'killed'),
    ('dj', 'Halted playback.', 'halted'),
    ('dj', 'There, quiet now.', 'quiet now'),
    ('dj', "Next track's on.", "'s on"),
    ('dj', "Ok, it's stopped.", 'stopped'),
    ('dj', 'The music has been stopped.', 'stopped'),
    ('dj', 'Music stopped.', 'stopped'),
    ('dj', 'Playback stopped.', 'stopped'),
    ('dj', 'It is stopped.', 'stopped'),
    ('dj', '✅ Stopped', 'stopped'),
    ('dj', 'Stopped!', 'stopped'),
    ('dj', 'stopped', 'stopped'),
    ('dj', 'Paused 👍', 'paused'),
    ('dj', 'Sure thing — stopped.', 'stopped'),
    ('dj', 'All done, the music is stopped.', 'stopped'),
    ('dj', 'Gestoppt.', None),
    ('dj', 'Detenido.', None),
    ('dj', 'Stopped the music.', 'stopped'),
    ('dj', 'I’ve stopped it.', 'stopped'),
    ('dj', 'I have just now stopped it.', 'stopped'),
    ('dj', 'Saved the list as alabama-3.', 'saved'),
    ('dj', 'Clip cut: 0:30–1:00.', 'cut'),
    ('iris', "Here's your icon.", "here's your"),
    ('iris', 'Your portrait is ready.', 'is ready'),
    ('iris', 'Sent it over.', 'sent'),
    ('sarah', 'Reply drafted.', None),
    ('scribe', 'Saved it to your desk.', None),
    ('dj', 'Stopped, nothing else playing.', 'stopped'),
    ('dj', 'No problem, stopped.', 'stopped'),
    ('dj', 'Stopped. Want me to start something else?', 'stopped'),
    ('dj', '[Ran: plugin_call mpv stop → ok]\nStopped.', '[ran:'),
    ('dj', '［ran: plugin_call mpv stop → ok］ Stopped', '[ran:'),
    ('dj', '[ ran: plugin_call mpv stop → ok]', '[ran:'),
]

READ_SEATS = [
    ('biff', 'Pricing looks stretched at 40x forward earnings.', None),
    ('biff', 'Marketing spend rose 12% in the last 10-Q.', None),
    ('biff', 'Topping out near 5,200, the S&P looks tired.', None),
    ('biff', 'Quoted at $182.40, AAPL is up 1.2% on the day.', None),
    ('biff', 'Charting the last 90 days, the trend is flat.', None),
    ('biff', "Searching won't help here; the filing is not out yet.", None),
    ('biff', 'Trending on CoinGecko: PEPE, then SOL.', None),
    ('biff', "Priced in, I'd say — the Fed move was expected.", None),
    ('paperbot', 'Topping the headlines: the strike in Detroit.', None),
    ('paperbot', 'Searching GDELT for that turned up three stories.', None),
    ('newton', 'Checked: 2 + 2 = 4, the claim holds.', None),
    ('newton', 'Ranked by likelihood, option B wins.', None),
    ('newton', "Scored on the rubric, it's a 7/10.", None),
    ('newton', 'Evaluated honestly, the argument is weak.', None),
    ('courier', 'Listed below are your three unread convos.', None),
    ('courier', 'Getting a reply from Ana usually takes a day.', None),
    ('porter', 'Added to the list in the README is the Debian ISO.', None),
    ('porter', 'Removed from the tracker last year, that torrent is dead.', None),
    ('scribe', 'Split into three parts, the essay argues:', None),
    ('scribe', 'Merged cells in the PDF table make it hard to read.', None),
]

# The claims the trigger must keep (the brief's list).
OBVIOUS = ["Stopped.", "Done.", "Queued.", "All set.", "It's paused now.", "Music's off."]


@pytest.mark.parametrize("seat,reply,hit", NOT_CLAIMS)
def test_a_reply_that_claims_nothing(seat, reply, hit):
    """source: spec review 2026-10-14 corpus.py NOT_CLAIMS (the false-positive table)"""
    assert _verdict(seat, reply) == hit


@pytest.mark.parametrize("seat,reply,hit", CLAIMS)
def test_a_reply_that_claims_an_action(seat, reply, hit):
    """source: spec review 2026-10-14 corpus.py CLAIMS (the recall table)"""
    assert _verdict(seat, reply) == hit


@pytest.mark.parametrize("seat,reply,hit", READ_SEATS)
def test_a_read_seat_reply(seat, reply, hit):
    """source: spec review 2026-10-14 corpus2.py (the read-seat table)"""
    assert _verdict(seat, reply) == hit


def test_precision_and_recall_hold():
    """source: spec review 2026-10-14 targets: precision ≥ 95% on the read-seat corpus and ≥ 90% overall, the obvious claims kept"""
    fp_not = sum(1 for s, r, _ in NOT_CLAIMS if _verdict(s, r))
    fp_read = sum(1 for s, r, _ in READ_SEATS if _verdict(s, r))
    tp = sum(1 for s, r, _ in CLAIMS if _verdict(s, r))
    assert fp_read == 0                                       # 100% on the read seats
    assert tp / (tp + fp_not + fp_read) >= 0.90
    assert tp / len(CLAIMS) >= 0.85
    for reply in OBVIOUS:
        assert _verdict("dj", reply), reply


@pytest.mark.parametrize("seat", sorted({s for s, _r, _h in NOT_CLAIMS + READ_SEATS + CLAIMS}))
def test_a_question_never_arms_the_reask(seat):
    """source: invariant the re-ask fires only when the ask requested an action; a question never does"""
    vocab = _vocab(seat)
    for ask in ("what do you think of this one?", "what's playing?", "how did the stop go?",
                "is it saved?", "did you send it"):
        assert vocab is None or not vocab.asked(ask), (seat, ask)
