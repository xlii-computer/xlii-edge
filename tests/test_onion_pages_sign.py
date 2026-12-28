"""Onion pages OP3 (proposals/onion-pages.md): a client signs the version's
fingerprint with their own SSH key; the owner's side checks it."""

from __future__ import annotations

import ast
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlencode

import pytest

from xlii import pages, pages_inbox, pages_sign
from xlii.pages_inbox import Refused, signed_line

pytestmark = pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="no ssh-keygen")


def _keypair(where: Path, name: str) -> tuple[Path, str]:
    key = where / name
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(key)],
                   check=True, stdin=subprocess.DEVNULL, capture_output=True)
    return key, (where / f"{name}.pub").read_text().strip()


def _sign(key: Path, line: str, ns: str = "xlii-deal", newline: bool = False) -> str:
    data = (line + ("\n" if newline else "")).encode()
    return subprocess.run(["ssh-keygen", "-Y", "sign", "-n", ns, "-f", str(key)], input=data,
                          capture_output=True, check=True).stdout.decode()


@pytest.fixture
def deal(tmp_path):
    src = tmp_path / "proposal"
    src.mkdir()
    (src / "index.html").write_text("<body>The plan</body>")
    store = tmp_path / "store"
    pub = pages.publish(src, base=store, allow_identity=True)
    pages.add_client(pub.slug, "sample-org", store)
    keys = tmp_path / "keys"
    keys.mkdir()
    key, pub_line = _keypair(keys, "sample-org")
    return {"src": src, "store": store, "slug": pub.slug, "fp": pub.fingerprint, "key": key, "pub": pub_line,
            "keys": keys}


def _accept(d, signature, fp=None, key=""):
    body = urlencode({"choice": "accept", "fingerprint": fp or d["fp"], "signature": signature, "key": key}).encode()
    return pages_inbox.receive(d["slug"], "sample-org", body, base=d["store"])


def test_a_good_signature_on_the_current_fingerprint_verifies_and_is_recorded(deal):
    """source: spec proposals/onion-pages.md (OP3 gate: a good signature on the current fingerprint verifies and is recorded)"""
    d = deal
    line = signed_line(d["slug"], 1, d["fp"])
    assert line.startswith("xlii-deal:") and d["slug"] not in line                 # the slug never travels
    assert pages_sign.pin_key(d["slug"], "sample-org", d["pub"], base=d["store"]) == pages_sign.key_fingerprint(d["pub"])
    rec = _accept(d, _sign(d["key"], line))
    assert rec["signature"].startswith("-----BEGIN SSH SIGNATURE-----") and rec["signed_line"] == line
    v = pages_sign.verify(rec, d["store"])
    assert v.ok and v.line.startswith(f"signed by {pages_sign.key_fingerprint(d['pub'])} on v1")
    assert pages_sign.verify(_accept(d, _sign(d["key"], line, newline=True)), d["store"]).ok   # signed via echo
    keygen = subprocess.run(["ssh-keygen", "-l", "-f", str(d["keys"] / "sample-org.pub")], capture_output=True, text=True)
    assert pages_sign.key_fingerprint(d["pub"]) in keygen.stdout                    # the same SHA256 ssh shows


def test_every_wrong_signature_fails_by_name(deal, tmp_path):
    """source: spec proposals/onion-pages.md (OP3 gate: another version, another deal, another namespace or another key fails by name; tampering with the line fails)"""
    d = deal
    pages_sign.pin_key(d["slug"], "sample-org", d["pub"], base=d["store"])
    v1_line = signed_line(d["slug"], 1, d["fp"])
    (d["src"] / "index.html").write_text("<body>The plan, revised</body>")
    fp2 = pages.publish(d["src"], update=d["slug"], base=d["store"], allow_identity=True).fingerprint
    other_src = tmp_path / "other"
    other_src.mkdir()
    (other_src / "index.html").write_text("<body>Another deal</body>")
    other = pages.publish(other_src, base=d["store"], allow_identity=True)
    stranger, _pub = _keypair(d["keys"], "stranger")

    def verdict(sig, fp=None):
        return pages_sign.verify(_accept(d, sig, fp=fp), d["store"])

    cases = {
        "signed v1's line, not v2's": verdict(_sign(d["key"], v1_line), fp=fp2),
        "another deal's line": verdict(_sign(d["key"], signed_line(other.slug, 1, other.fingerprint)), fp=fp2),
        "namespace 'git'": verdict(_sign(d["key"], signed_line(d["slug"], 2, fp2), ns="git"), fp=fp2),
        "signed by another key": verdict(_sign(stranger, signed_line(d["slug"], 2, fp2)), fp=fp2),
        "the signed text was altered": verdict(_sign(d["key"], signed_line(d["slug"], 2, fp2) + "0"), fp=fp2),
    }
    for reason, v in cases.items():
        assert not v.ok and reason in v.line, (reason, v.line)
    assert pages_sign.verify(_accept(d, _sign(d["key"], signed_line(d["slug"], 2, fp2)), fp=fp2), d["store"]).ok


def test_an_unpinned_key_is_named_and_pinned_only_by_the_owner(deal):
    """source: spec proposals/onion-pages.md (OP3: the deal records the client's public key once — trust on first use, said out loud)"""
    d = deal
    rec = _accept(d, _sign(d["key"], signed_line(d["slug"], 1, d["fp"])), key=d["pub"])
    v = pages_sign.verify(rec, d["store"])
    assert not v.ok and "no key pinned for sample-org" in v.line and f"--from-answer {rec['id']}" in v.line
    assert pages_sign.key_fingerprint(d["pub"]) in v.line
    pages_sign.pin_key(d["slug"], "sample-org", rec["key_offered"], base=d["store"])
    assert pages_sign.verify(rec, d["store"]).ok
    with pytest.raises(pages_sign.SignError, match="already has a pinned key"):
        pages_sign.pin_key(d["slug"], "sample-org", d["pub"], base=d["store"])
    pages.revoke_client(d["slug"], "sample-org", d["store"])
    assert pages_sign.verify(rec, d["store"]).ok                                  # an old accept still checks
    with pytest.raises(pages_sign.SignError, match="holds no link"):
        pages_sign.pin_key(d["slug"], "sample-org-2", d["pub"], base=d["store"])


def test_the_form_never_takes_a_private_key_and_a_signature_rides_only_an_accept(deal):
    """source: spec proposals/onion-pages.md (OP3 gate: no key is ever generated, held or asked for by xlii on the client's behalf)"""
    d = deal
    private = (d["keys"] / "sample-org").read_text()
    good = _sign(d["key"], signed_line(d["slug"], 1, d["fp"]))
    for fields in ({"choice": "accept", "fingerprint": d["fp"], "key": private},
                   {"choice": "accept", "fingerprint": d["fp"], "text": private},
                   {"choice": "comment", "fingerprint": d["fp"], "signature": good},
                   {"choice": "accept", "fingerprint": d["fp"], "signature": "-----BEGIN SSH SIGNATURE-----\nnope"},
                   {"choice": "accept", "fingerprint": d["fp"], "key": "ssh-ed25519 not base64!"}):
        with pytest.raises(Refused):
            pages_inbox.receive(d["slug"], "sample-org", urlencode(fields).encode(), base=d["store"])
    assert pages_inbox.records(d["slug"], d["store"]) == []
    root = Path(__file__).resolve().parents[1] / "xlii"
    for path in [*root.glob("pages*.py"), root / "cmds" / "page.py"]:
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.List) and any(isinstance(e, ast.Constant) and e.value == "ssh-keygen"
                                                  for e in node.elts):
                args = [e.value for e in node.elts if isinstance(e, ast.Constant)]
                assert args[:3] == ["ssh-keygen", "-Y", "verify"], (path.name, args)  # only ever verify
