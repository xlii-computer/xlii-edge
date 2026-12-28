"""Stock music trivia and discovery cards for dj (proposals/mojo-widgets-and-dj-cards.md):
musicbrainz, lrclib, jamendo, archive-audio, and soundcloud — read-only HTTP
manifests with untrusted_output fencing, deterministic schema renderers, and
dj's updated stock loadout."""

from __future__ import annotations

import json

import xlii.plugin as plugin_mod
from xlii.plugin import Plugin, parse_frontmatter
from xlii.plugin_call import render_schema_output
from xlii.plugin_manifest import parse_manifest
from xlii.seat_room import parse_loadout_plugins
from xlii.stock_seats import STOCK_SEATS

NEW_CARDS = ("musicbrainz", "lrclib", "jamendo", "archive-audio", "soundcloud")
KEYLESS_CARDS = ("musicbrainz", "lrclib", "archive-audio", "soundcloud")


def _card(pid: str):
    raw = plugin_mod.stock_markdown(pid)
    assert raw is not None, f"missing stock card {pid}"
    return parse_manifest(raw)


def test_new_dj_music_cards_lint_clean_and_are_read_only_untrusted():
    """source: owner 2026-12-12 "expanding the current dj's cards of tools ... music brainz ... jamendo, soundcloud and youtube" """
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    for pid in NEW_CARDS:
        assert findings.get(pid) == [], (pid, findings.get(pid))
        m = _card(pid)
        assert m.effect == "read-only", pid
        assert m.trust == "subscription", pid
        assert m.style == "api", pid
        for act in m.actions:
            if act.id == "set":
                continue
            assert act.method == "GET", (pid, act.id)
            assert act.untrusted_output is True, (pid, act.id)


def test_keyless_vs_keyed_auth_declarations_on_dj_music_cards():
    """source: invariant keyless music cards need no vault slot and jamendo declares only JAMENDO_CLIENT_ID"""
    for pid in KEYLESS_CARDS:
        meta, _ = parse_frontmatter(plugin_mod.stock_markdown(pid))
        assert meta["auth_type"] == "none", pid
        assert meta.get("auth_env_vars") == [], pid

    j_meta, _ = parse_frontmatter(plugin_mod.stock_markdown("jamendo"))
    assert j_meta["auth_type"] == "query_param"
    assert j_meta["auth_env_vars"] == ["JAMENDO_CLIENT_ID"]
    jm = _card("jamendo")
    set_act = jm.get_action("set")
    assert set_act is not None and set_act.params["JAMENDO_CLIENT_ID"].secret is True
    assert set_act.params["JAMENDO_CLIENT_ID"].store == "JAMENDO_CLIENT_ID"


def test_musicbrainz_schema_renderers_transform_nested_fields():
    """source: spec proposals/mojo-widgets-and-dj-cards.md §1.1 (musicbrainz artist, recording, release tables)"""
    m = _card("musicbrainz")

    artist_body = json.dumps({
        "artists": [{
            "id": "b7c0c1f1-1111-2222-3333-444444444444",
            "name": "Violent Femmes",
            "type": "Group",
            "country": "US",
            "life-span": {"begin": "1980"},
            "disambiguation": "Milwaukee folk punk",
        }]
    })
    out_artist = render_schema_output(m.get_action("search-artist"), artist_body)
    assert "Violent Femmes" in out_artist and "1980" in out_artist and "Milwaukee folk punk" in out_artist

    rec_body = json.dumps({
        "recordings": [{
            "id": "c7c0c1f1-aaaa-bbbb-cccc-dddddddddddd",
            "title": "Blister in the Sun",
            "artist-credit": [{"name": "Violent Femmes"}],
            "releases": [{"title": "Violent Femmes"}],
            "first-release-date": "1983-04",
        }]
    })
    out_rec = render_schema_output(m.get_action("search-recording"), rec_body)
    assert "Blister in the Sun" in out_rec and "Violent Femmes" in out_rec and "1983-04" in out_rec

    rel_body = json.dumps({
        "releases": [{
            "id": "d7c0c1f1-1111-2222-3333-555555555555",
            "title": "Dirt",
            "artist-credit": [{"name": "Sample Band"}],
            "date": "1992-09-29",
            "label-info": [{"label": {"name": "Columbia"}}],
        }]
    })
    out_rel = render_schema_output(m.get_action("search-release"), rel_body)
    assert "Sample Band" in out_rel and "Dirt" in out_rel and "Columbia" in out_rel


def test_lrclib_renders_top_level_json_array_and_empty_state():
    """source: spec proposals/mojo-widgets-and-dj-cards.md §1.1 (lrclib search table over top-level JSON list)"""
    m = _card("lrclib")
    search = m.get_action("search")

    body = json.dumps([{
        "id": 4242,
        "artistName": "Violent Femmes",
        "trackName": "Blister in the Sun",
        "albumName": "Violent Femmes",
        "duration": 145,
        "instrumental": False,
    }])
    rendered = render_schema_output(search, body)
    assert "4242" in rendered and "Violent Femmes" in rendered and "Blister in the Sun" in rendered

    empty = render_schema_output(search, "[]")
    assert "(no lyrics found)" in empty


def test_jamendo_archive_audio_and_soundcloud_schema_renderers():
    """source: spec proposals/mojo-widgets-and-dj-cards.md §1.2 (jamendo, archive-audio, soundcloud renderers)"""
    jm = _card("jamendo")
    j_body = json.dumps({
        "results": [{
            "id": "190123",
            "artist_name": "Night Shift Trio",
            "name": "Steel & Coolant",
            "album_name": "Late Turn",
            "duration": 212,
            "releasedate": "2025-11-01",
            "audio": "https://prod-1.storage.jamendo.com/track/190123.mp3",
        }]
    })
    j_out = render_schema_output(jm.get_action("search-tracks"), j_body)
    assert "Night Shift Trio" in j_out and "Steel & Coolant" in j_out and "212" in j_out

    am = _card("archive-audio")
    a_body = json.dumps({
        "response": {
            "docs": [{
                "identifier": "gd1977-05-08.sbd",
                "creator": "Grateful Dead",
                "title": "Barton Hall, Cornell",
                "date": "1977-05-08",
                "downloads": 950000,
            }]
        }
    })
    a_out = render_schema_output(am.get_action("search"), a_body)
    assert "gd1977-05-08.sbd" in a_out and "Barton Hall, Cornell" in a_out and "1977-05-08" in a_out

    sm = _card("soundcloud")
    s_body = json.dumps({
        "title": "Midnight Tape 04",
        "author_name": "Crate Digger",
        "author_url": "https://soundcloud.com/sample-artist",
        "description": "Recorded live on two 1200s",
        "thumbnail_url": "https://i1.sndcdn.com/artworks-example.jpg",
    })
    s_out = render_schema_output(sm.get_action("oembed"), s_body)
    assert "Midnight Tape 04" in s_out and "Crate Digger" in s_out and "two 1200s" in s_out


def test_dj_stock_seat_loadout_and_charter_include_music_cards():
    """source: owner 2026-12-12 "expanding the current dj's cards of tools ... music trivia ... jamendo, soundcloud and youtube" """
    dj = STOCK_SEATS["dj"]
    meta, _ = parse_frontmatter(dj.persona_md)
    plugins = parse_loadout_plugins(meta)
    for pid in (*NEW_CARDS, "wikipedia", "youtube", "open-meteo"):
        assert pid in plugins, pid
        assert Plugin(id=pid).read_raw(), pid
    assert "TRIVIA AND DISCOVERY." in dj.role
    assert "hand the link to porter" in dj.role
