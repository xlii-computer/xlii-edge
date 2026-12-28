"""Evidence-backed HAR replay tool maker (T1-T3)."""

from __future__ import annotations

import json
import socket
import subprocess
import sys

import pytest

from xlii.tool_maker import (
    CallRefusal,
    ToolMakerError,
    call_tool,
    compile_document,
    compile_har,
    list_tools,
    load_har,
)


def _entry(method, url, body, status=200):
    text = body if isinstance(body, str) else json.dumps(body)
    return {
        "request": {
            "method": method,
            "url": url,
            "headers": [
                {"name": "Authorization", "value": "Bearer fake-header-secret"},
                {"name": "Cookie", "value": "session=fake-cookie-secret"},
            ],
        },
        "response": {
            "status": status,
            "content": {"text": text, "mimeType": "application/json"},
        },
    }


def _write_har(tmp_path, entries, name="capture.har"):
    path = tmp_path / name
    path.write_text(json.dumps({"log": {"entries": entries}}), encoding="utf-8")
    return path


def _folder_entries():
    return [
        _entry("GET", "https://example.test/api/folders", [
            {"id": "folder-1", "title": "One"},
            {"id": "folder-2", "title": "Two"},
        ]),
        _entry("GET", "https://example.test/api/folders/folder-1", {
            "id": "folder-1", "title": "One", "access_token": "fake-token-one",
        }),
        _entry("GET", "https://example.test/api/folders/folder-2", {
            "id": "folder-2", "title": "Two", "access_token": "fake-token-two",
        }),
        _entry("POST", "https://example.test/api/folders", {"id": "folder-3"}),
        _entry("GET", "https://example.test/api/health", "not json"),
    ]


def _run(*args):
    return subprocess.run(
        [sys.executable, "-m", "xlii", *args],
        capture_output=True,
        text=True,
    )


def test_har_normalization_is_bounded_and_strips_request_credentials(tmp_path, monkeypatch):
    """source: spec proposals/evidence-tool-maker.md T1"""
    monkeypatch.setattr("xlii.tool_maker.MAX_HAR_BYTES", 20)
    source = _write_har(tmp_path, _folder_entries())
    with pytest.raises(ToolMakerError, match="HAR exceeds"):
        load_har(source)


def test_har_normalization_redacts_response_credentials_and_withholds_unsupported(tmp_path):
    """source: spec proposals/evidence-tool-maker.md T1"""
    document = load_har(_write_har(tmp_path, _folder_entries()))
    assert len(document.exchanges) == 3
    assert len(document.sha256) == 64
    assert document.exchanges[1].body["access_token"] == "[redacted]"
    assert document.exchanges[1].redactions == ("/access_token",)
    assert [(issue.ordinal, issue.reason) for issue in document.issues] == [
        (3, "unsupported-method"),
        (4, "withheld-entry"),
    ]


def test_credential_query_and_malformed_entries_are_visible(tmp_path):
    """source: spec proposals/evidence-tool-maker.md T1"""
    source = _write_har(tmp_path, [
        _entry("GET", "https://example.test/api/folders?api_key=fake-query-secret", []),
        {"request": {}},
        _entry("GET", "https://user:pass@example.test/api/folders", []),
    ])
    document = load_har(source)
    assert document.exchanges == ()
    assert len(document.issues) == 3
    assert "fake-query-secret" not in str(document.issues)


def test_compiler_generates_closed_folder_tools_and_deterministic_bundle(tmp_path):
    """source: spec proposals/evidence-tool-maker.md T2"""
    source = _write_har(tmp_path, _folder_entries())
    first = tmp_path / "first"
    second = tmp_path / "second"
    built = compile_har(source, first, "folders")
    compile_har(source, second, "folders")

    assert [tool["name"] for tool in built.manifest["tools"]] == ["list_folders", "get_folder"]
    item = built.manifest["tools"][1]
    assert item["parameters"]["properties"]["id"]["enum"] == ["folder-1", "folder-2"]
    assert item["parameters"]["required"] == ["id"]
    assert item["evidence"] == [1, 2]
    assert built.manifest["source"]["sha256"] == load_har(source).sha256
    for filename in ("manifest.json", "state.json", "coverage.md"):
        assert (first / filename).read_bytes() == (second / filename).read_bytes()
        text = (first / filename).read_text(encoding="utf-8")
        assert "fake-header-secret" not in text
        assert "fake-cookie-secret" not in text
        assert "fake-token-one" not in text
    coverage = (first / "coverage.md").read_text(encoding="utf-8")
    assert "unsupported-method" in coverage
    assert "withheld-entry" in coverage
    assert "POST" in coverage


def test_compiler_refuses_existing_output_and_contradictory_operations(tmp_path):
    """source: spec proposals/evidence-tool-maker.md T2"""
    source = _write_har(tmp_path, _folder_entries())
    output = tmp_path / "bundle"
    compile_har(source, output, "folders")
    with pytest.raises(ToolMakerError, match="already exists"):
        compile_har(source, output, "folders")

    contradictory = _write_har(tmp_path, [
        _entry("GET", "https://example.test/api/status", {"ok": True}),
        _entry("GET", "https://example.test/api/status", {"ok": False}),
    ], "contradictory.har")
    built = compile_document(load_har(contradictory), "contradictory")
    assert built.manifest["tools"] == []
    assert "contradictory-response" in built.coverage


def test_query_arguments_admit_only_recorded_combinations(tmp_path):
    """source: spec proposals/evidence-tool-maker.md T2"""
    source = _write_har(tmp_path, [
        _entry("GET", "https://example.test/api/folders?view=full&sort=asc", [1]),
        _entry("GET", "https://example.test/api/folders?view=compact", [2]),
    ])
    output = tmp_path / "bundle"
    compile_har(source, output, "folders")
    schema = list_tools(output)["tools"][0]["parameters"]
    assert schema["properties"]["view"]["enum"] == ["compact", "full"]
    assert schema["required"] == ["view"]
    assert call_tool(output, "list_folders", {"view": "compact"})["body"] == [2]
    with pytest.raises(CallRefusal, match="combination"):
        call_tool(output, "list_folders", {"view": "compact", "sort": "asc"})


def test_tool_name_collisions_receive_stable_suffixes(tmp_path):
    """source: spec proposals/evidence-tool-maker.md T2"""
    source = _write_har(tmp_path, [
        _entry("GET", "https://example.test/api/folders", [1]),
        _entry("GET", "https://example.test/other/folders", [2]),
    ])
    built = compile_document(load_har(source), "folders")
    assert [tool["name"] for tool in built.manifest["tools"]] == ["list_folders", "list_folders_2"]
    assert "name-collision" in built.coverage


def test_offline_invocation_returns_recorded_response_and_refuses_unknown_id(tmp_path, monkeypatch):
    """source: spec proposals/evidence-tool-maker.md T3"""
    def no_network(*args, **kwargs):
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    output = tmp_path / "bundle"
    compile_har(_write_har(tmp_path, _folder_entries()), output, "folders")
    result = call_tool(output, "get_folder", {"id": "folder-1"})
    assert result["status"] == 200
    assert result["body"]["title"] == "One"
    assert result["body"]["access_token"] == "[redacted]"
    with pytest.raises(CallRefusal, match="unsupported value"):
        call_tool(output, "get_folder", {"id": "folder-3"})
    with pytest.raises(CallRefusal, match="unsupported tool"):
        call_tool(output, "delete_folder", {})


def test_cli_make_list_call_end_to_end(tmp_path):
    """source: spec proposals/evidence-tool-maker.md T3"""
    source = _write_har(tmp_path, _folder_entries())
    output = tmp_path / "bundle"
    made = _run("tool", "make", str(source), str(output), "--name", "folders")
    assert made.returncode == 0, made.stderr
    assert json.loads(made.stdout)["tools"] == 2

    listed = _run("tool", "list", str(output))
    assert listed.returncode == 0, listed.stderr
    assert [tool["name"] for tool in json.loads(listed.stdout)["tools"]] == [
        "list_folders", "get_folder",
    ]

    called = _run("tool", "call", str(output), "get_folder", '{"id":"folder-2"}')
    assert called.returncode == 0, called.stderr
    assert json.loads(called.stdout)["body"]["title"] == "Two"

    refused = _run("tool", "call", str(output), "get_folder", '{"id":"folder-3"}')
    assert refused.returncode == 2
    assert "unsupported value" in refused.stderr


def test_cli_distinguishes_invalid_json_and_malformed_bundle(tmp_path):
    """source: spec proposals/evidence-tool-maker.md T3"""
    output = tmp_path / "bundle"
    compile_har(_write_har(tmp_path, _folder_entries()), output, "folders")
    invalid = _run("tool", "call", str(output), "get_folder", "[]")
    assert invalid.returncode == 3
    assert "JSON object" in invalid.stderr

    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    manifest["schema"] = "wrong"
    (output / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    malformed = _run("tool", "call", str(output), "get_folder", '{"id":"folder-1"}')
    assert malformed.returncode == 3
    assert "unsupported bundle schema" in malformed.stderr


def test_parameterized_path_query_name_collision_is_withheld(tmp_path):
    """source: spec proposals/evidence-tool-maker.md T2"""
    source = _write_har(tmp_path, [
        _entry("GET", "https://example.test/api/folders/one?id=first", {"id": "one"}),
        _entry("GET", "https://example.test/api/folders/two?id=second", {"id": "two"}),
    ])
    built = compile_document(load_har(source), "folders")
    assert built.manifest["tools"] == []
    assert "argument-collision" in built.coverage


def test_malformed_recorded_argument_types_refuse_cleanly(tmp_path):
    """source: spec proposals/evidence-tool-maker.md T3"""
    output = tmp_path / "bundle"
    compile_har(_write_har(tmp_path, _folder_entries()), output, "folders")
    state = json.loads((output / "state.json").read_text(encoding="utf-8"))
    state["tools"]["get_folder"][0]["arguments"]["id"] = 1
    (output / "state.json").write_text(json.dumps(state), encoding="utf-8")

    result = _run("tool", "call", str(output), "get_folder", '{"id":"folder-1"}')
    assert result.returncode == 3
    assert "invalid recorded argument types" in result.stderr
    assert "Traceback" not in result.stderr
