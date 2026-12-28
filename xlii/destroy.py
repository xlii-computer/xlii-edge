"""Human-only destroy ladder — L0 dry-run inventory, L1 manifest-bound wipe.

Wave 1: this body only. The only function that mutates is ``run_destroy``.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from xlii.config import JOURNAL_COLLECTION_PREFIX, global_config_dir
from xlii.project_paths import user_home, xlii_user_root
from xlii.human_gate import (
    HumanGateError,
    confirm_typed_phrase,
    require_human,
    verify_fresh_admin,
)
from xlii.minted import Manifest, load as load_minted
from xlii.registry import REGISTRY_FILE, Registry
from xlii.vault import KEY_FILE, VAULT_FILE

PHRASE_L1 = "DESTROY THIS INSTALL"
AIMS = ("all", "throne", "node")

_MGMT_ENV = "XAI_MANAGEMENT_API_KEY"


def mgmt_key_residual(*, in_vault: bool, in_env: bool) -> str:
    """What still holds the management key after a wipe — and that no wipe can
    revoke it: a management key cannot delete itself server-side."""
    console = "revoke it in the xAI console (console.x.ai) if intended"
    if in_env:
        vault = "the management key was removed from the vault, but " if in_vault else ""
        return (f"{vault}{_MGMT_ENV} is still exported by your shell — remove the export "
                f"from your shell startup files; a management key cannot self-revoke, "
                f"so {console}")
    if in_vault:
        return ("the management key was removed from the vault with this install, "
                f"but a management key cannot self-revoke — {console}")
    return ""


def _state_root() -> Path:
    """``~/.xlii`` at call time (honors test HOME). Never freeze at import."""
    return xlii_user_root()


@dataclass
class DestroyReport:
    aim: str
    level: int
    dry_run: bool
    local_only: bool
    planned: list[dict]
    done: list[dict]
    failed: list[dict]
    residuals: list[str]
    journal_path: Path | None = None


def destroy_journal_path() -> Path:
    override = os.environ.get("XLII_DESTROY_JOURNAL")
    if override:
        return Path(override)
    return user_home() / ".local/share/xlii/destroy-journal.jsonl"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _append_journal(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")


def _is_provisioned_collection(name: str) -> bool:
    return name.startswith(("xlii/", "xli/", JOURNAL_COLLECTION_PREFIX))


def _list_tree_paths(root: Path) -> list[str]:
    if not root.exists():
        return []
    out: list[str] = []
    try:
        for p in root.rglob("*"):
            if p.is_symlink():
                continue
            out.append(str(p))
    except OSError:
        out.append(str(root))
    if root.is_dir() and not root.is_symlink():
        out.insert(0, str(root))
    return sorted(set(out))


def _node_on_paper(target: str, manifest: Manifest) -> bool:
    if not target:
        return False
    reg = Registry.load()
    if any((e.node or "").strip() == target for e in reg.entries):
        return True
    return any(
        (getattr(c, "team_id", "") or "").strip() and target in (getattr(c, "name", "") or "")
        for c in manifest.collections
    )


def _gate_level1(console: Any) -> Optional[str]:
    if console is None:
        return "level >= 1 requires a foreground console"
    try:
        require_human({"console": console})
    except HumanGateError as exc:
        return str(exc)
    if not verify_fresh_admin(console):
        return "fresh admin proof failed or admin secret not set"
    console.print(
        "[dim]Collections only; Pinecone namespaces need xlii memory gc.[/dim]"
    )
    if not confirm_typed_phrase(console, PHRASE_L1):
        return f"typed phrase mismatch (expected {PHRASE_L1!r})"
    return None


def _plan_local_paths() -> list[dict]:
    planned: list[dict] = []
    for root in (_state_root(), global_config_dir()):
        for path in _list_tree_paths(root):
            planned.append({"kind": "path", "path": path, "action": "delete"})
    reg = Registry.load()
    for entry in reg.entries:
        planned.append(
            {
                "kind": "project",
                "path": entry.path,
                "collection_id": entry.collection_id,
                "name": entry.name,
                "action": "remove",
            }
        )
    return planned


def _plan_manifest(manifest: Manifest) -> list[dict]:
    planned: list[dict] = []
    for key in manifest.keys:
        planned.append(
            {
                "kind": "key",
                "id": key.key_id,
                "team_id": key.team_id,
                "label": key.label,
                "action": "revoke",
            }
        )
    for coll in manifest.collections:
        planned.append(
            {
                "kind": "collection",
                "id": coll.collection_id,
                "team_id": coll.team_id,
                "name": coll.name,
                "kind_hint": coll.kind,
                "action": "delete",
            }
        )
    return planned


def _prefix_residuals(
    manifest: Manifest,
    mgmt_key: str,
    team_id: str,
    *,
    clients: Any = None,
) -> list[str]:
    """Prefix-matching cloud ids not in minted → honest residuals."""
    from xlii.bootstrap import extract_api_key_id, is_provisioned_name, list_api_keys
    from xlii.storage_backend import CollectionsBackend

    minted_key_ids = {k.key_id for k in manifest.keys}
    minted_coll_ids = {c.collection_id for c in manifest.collections}
    residuals: list[str] = []

    try:
        server_keys = list_api_keys(mgmt_key, team_id)
    except Exception:
        return residuals

    extra_keys = []
    for row in server_keys:
        name = row.get("name") or ""
        kid = extract_api_key_id(row)
        if not kid or not is_provisioned_name(name):
            continue
        if kid not in minted_key_ids:
            extra_keys.append(kid)
    if extra_keys:
        residuals.append(
            f"{len(extra_keys)} key(s) match xlii-/xli- prefix but are not on minted paper "
            f"(reported, not deleted): {', '.join(extra_keys[:5])}"
            + (" …" if len(extra_keys) > 5 else "")
        )

    if clients is None:
        return residuals

    try:
        cloud = CollectionsBackend.list_collections(clients)
    except Exception:
        return residuals

    extra_colls = []
    for cid, cname in cloud.items():
        if not _is_provisioned_collection(cname):
            continue
        if cid not in minted_coll_ids:
            extra_colls.append(cid)
    if extra_colls:
        residuals.append(
            f"{len(extra_colls)} collection(s) match xlii prefix but are not on minted paper "
            f"(reported, not deleted): {', '.join(extra_colls[:5])}"
            + (" …" if len(extra_colls) > 5 else "")
        )
    return residuals


def _safe_unlink(path: Path) -> None:
    if not path.exists():
        return
    if path.is_symlink():
        path.unlink()
        return
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()


def _wipe_local_tree(
    *,
    dry_run: bool,
    journal_path: Path,
    done: list[dict],
    failed: list[dict],
) -> None:
    reg = Registry.load()
    for entry in list(reg.entries):
        proj_root = Path(entry.path)
        xli_dir = proj_root / ".xlii"
        item = {"kind": "project", "path": str(proj_root), "name": entry.name}
        if dry_run:
            continue
        try:
            if xli_dir.exists():
                _safe_unlink(xli_dir)
            done.append({**item, "status": "local_removed"})
        except OSError as exc:
            failed.append({**item, "error": str(exc)})

    if not dry_run:
        reg.entries = []
        try:
            reg.save()
        except OSError as exc:
            failed.append({"kind": "registry", "path": str(REGISTRY_FILE), "error": str(exc)})

    for root in (_state_root(),):
        if dry_run:
            continue
        try:
            if root.exists():
                _safe_unlink(root)
                done.append({"kind": "path", "path": str(root), "status": "removed"})
        except OSError as exc:
            failed.append({"kind": "path", "path": str(root), "error": str(exc)})

    if dry_run:
        return

    preserve = {journal_path.resolve(), VAULT_FILE.resolve(), KEY_FILE.resolve()}
    cfg_dir = global_config_dir()
    if cfg_dir.exists():
        for child in list(cfg_dir.iterdir()):
            try:
                resolved = child.resolve()
            except OSError:
                resolved = child
            if resolved in preserve:
                continue
            try:
                _safe_unlink(child)
                done.append({"kind": "path", "path": str(child), "status": "removed"})
            except OSError as exc:
                failed.append({"kind": "path", "path": str(child), "error": str(exc)})


def _remote_revoke(
    manifest: Manifest,
    mgmt_key: str,
    *,
    dry_run: bool,
    done: list[dict],
    failed: list[dict],
) -> bool:
    """Return False when any remote revoke failed (caller must halt local wipe)."""
    from xlii.bootstrap import BootstrapError, delete_api_key
    from xlii.client import Clients
    from xlii.config import GlobalConfig
    from xlii.storage_backend import CollectionsBackend
    from xlii.xai_mgmt import list_teams

    if dry_run:
        return True

    try:
        teams = list_teams(mgmt_key)
    except Exception as exc:
        failed.append({"kind": "remote", "error": f"list_teams failed: {exc}"})
        return False
    if len(teams) > 1:
        failed.append(
            {
                "kind": "remote",
                "error": "multiple teams visible — refuse without explicit team scope",
            }
        )
        return False

    cfg = GlobalConfig.load()
    cfg.management_api_key = mgmt_key
    try:
        clients = Clients.from_config(cfg)
    except Exception as exc:
        failed.append({"kind": "remote", "error": f"cloud client unavailable: {exc}"})
        return False

    ok = True
    for coll in manifest.collections:
        item = {
            "kind": "collection",
            "id": coll.collection_id,
            "team_id": coll.team_id,
        }
        try:
            CollectionsBackend.delete_collection(clients, coll.collection_id)
            done.append({**item, "status": "deleted"})
        except Exception as exc:
            failed.append({**item, "error": str(exc)})
            ok = False

    for key in manifest.keys:
        item = {"kind": "key", "id": key.key_id, "team_id": key.team_id}
        try:
            delete_api_key(mgmt_key, key.team_id, key.key_id)
            done.append({**item, "status": "revoked"})
        except BootstrapError as exc:
            failed.append({**item, "error": str(exc)})
            ok = False

    return ok


def child_nodes(cfg: Any) -> list[str]:
    """The children this throne holds on paper: nodes named on the house JID
    ledger (node / daemon / face accounts) and in ``fabric_nodes``."""
    from xlii.jid_house import accounts

    names: set[str] = set()
    for row in (accounts(cfg) or {}).values():
        if str(row.get("role") or "") in ("node", "daemon", "face") and row.get("node"):
            names.add(str(row["node"]).strip().lower())
    for name in (getattr(cfg, "fabric_nodes", None) or {}):
        names.add(str(name).strip().lower())
    return sorted(n for n in names if n)


def plan_child(cfg: Any, node: str) -> list[dict]:
    """What cutting ``node`` off from the throne touches — accounts and the
    connection — never anything on the child's own disk."""
    from xlii.jid_house import accounts

    node = node.strip().lower()
    out: list[dict] = []
    for local, row in sorted((accounts(cfg) or {}).items()):
        if str(row.get("node") or "").strip().lower() == node and \
                str(row.get("role") or "") in ("node", "daemon", "face"):
            out.append({"kind": "child-jid", "node": node, "localpart": local,
                        "jid": str(row.get("jid") or local)})
    spec = (getattr(cfg, "fabric_nodes", None) or {}).get(node)
    if spec is not None:
        out.append({"kind": "child-fabric", "node": node,
                    "remote": str((spec or {}).get("remote") or "")})
    return out


def cut_child(cfg: Any, node: str, report: "DestroyReport") -> None:
    """The throne's half of parents-kill-children: the child's house accounts
    deleted on the server (or the exact command left as a residual), the
    fabric entry and the throne's connection to it removed. The child's own
    disk is untouched — a remote wipe waits on node enrollment."""
    from xlii.jid_house import remove_account
    from xlii.remotefs import remove_connection

    for step in plan_child(cfg, node):
        try:
            if step["kind"] == "child-jid":
                deleted, cmd = remove_account(cfg, step["localpart"])
                if deleted:
                    report.done.append({**step, "status": "deleted on the house server"})
                else:
                    report.done.append({**step, "status": "ledger + vault cleared"})
                    report.residuals.append(f"{step['jid']}: no admin remote — run on the "
                                            f"XMPP host: {cmd}")
            else:
                nodes = dict(getattr(cfg, "fabric_nodes", None) or {})
                nodes.pop(node, None)
                cfg.fabric_nodes = nodes
                save = getattr(cfg, "save", None)
                if callable(save):
                    save()
                if step.get("remote"):
                    remove_connection(step["remote"])
                report.done.append({**step, "status": "fabric entry and connection removed"})
        except Exception as e:  # noqa: BLE001 — journal the failure, keep cutting
            report.failed.append({**step, "error": f"{type(e).__name__}: {e}"})
    report.residuals.append(f"{node}: its own disk is untouched — a remote wipe waits on "
                            "node enrollment (fabric Layer A)")


def app_removal() -> tuple[list[str], str]:
    """Level 2's last step: how to remove xlii from this body, or why not.

    An editable checkout is the owner's source tree — never deleted here. A
    pipx install leaves through ``pipx uninstall``; any other installed
    package through its own interpreter's pip. ``([], reason)`` refuses."""
    import sys

    try:
        from xlii.alt_version import DEV, divergence

        if divergence().state == DEV:
            return [], ("this xlii is an editable checkout — your source tree; level 2 will not "
                        "delete it (remove the checkout yourself)")
    except Exception:  # noqa: BLE001 — unknown provenance is refused below
        pass
    prefix = Path(sys.prefix)
    if "pipx" in prefix.parts and prefix.name == "xlii":
        return ["pipx", "uninstall", "xlii"], ""
    if prefix == Path(getattr(sys, "base_prefix", sys.prefix)):
        return [], ("xlii is installed into the system Python, not its own environment — "
                    "level 2 will not touch the system; uninstall it yourself")
    return [sys.executable, "-m", "pip", "uninstall", "-y", "xlii"], ""


def _remove_app(report: "DestroyReport") -> None:
    import subprocess

    cmd, why = app_removal()
    if not cmd:
        report.residuals.append(f"app not removed: {why}")
        return
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        report.failed.append({"kind": "app", "error": f"{' '.join(cmd)}: {e}"})
        return
    if out.returncode == 0:
        report.done.append({"kind": "app", "status": "uninstalled", "command": " ".join(cmd)})
    else:
        tail = (out.stderr or out.stdout or "").strip().splitlines()[-1:] or [""]
        report.failed.append({"kind": "app", "error": f"{' '.join(cmd)} exited "
                                                        f"{out.returncode}: {tail[0]}"})


def run_destroy(
    aim: str,
    *,
    target: str = "",
    level: int = 0,
    dry_run: bool | None = None,
    local_only: bool = False,
    console: Any = None,
    journal_path: Path | None = None,
    proof: Any = None,
) -> DestroyReport:
    aim = (aim or "all").strip().lower()
    if aim not in AIMS:
        aim = "all"

    if dry_run is None:
        dry_run = level == 0

    journal = journal_path or destroy_journal_path()
    report = DestroyReport(
        aim=aim,
        level=level,
        dry_run=dry_run,
        local_only=local_only,
        planned=[],
        done=[],
        failed=[],
        residuals=[],
        journal_path=journal,
    )

    from xlii.config import GlobalConfig

    try:
        house_cfg = GlobalConfig.load()
    except Exception:  # noqa: BLE001 — no config → no children on paper
        house_cfg = None
    node_name = (target or "").strip().lower()
    if aim == "node" and not (
        _node_on_paper(target, load_minted())
        or (house_cfg is not None and node_name in child_nodes(house_cfg))
    ):
        report.residuals.append("not on paper")
        return report

    if level >= 1 and not dry_run:
        if proof is not None:
            from xlii.panic_mail import consume_panic_proof

            if not consume_panic_proof(proof):
                report.failed.append({"kind": "gate", "error": "invalid panic proof"})
                return report
        else:
            refusal = _gate_level1(console)
            if refusal:
                report.failed.append({"kind": "gate", "error": refusal})
                return report

    # Children first, the throne last (footprints P5): if the throne went
    # first, nothing would be left to cut the children off.
    children = (child_nodes(house_cfg) if (aim == "all" and house_cfg is not None)
                else ([node_name] if aim == "node" else []))
    child_steps = [st for n in children for st in plan_child(house_cfg, n)] if house_cfg else []

    if aim == "node":
        # A child aimed at from the throne is cut off from it — the throne's own
        # keys and files are never part of a node's destroy.
        report.planned = child_steps
        _append_journal(journal, {"ts": _now_iso(), "phase": "plan", "aim": aim,
                                  "target": target, "level": level, "dry_run": dry_run,
                                  "planned": report.planned})
        if level == 0 or dry_run:
            return report
        if local_only:
            report.residuals.append(f"{node_name}: --local-only — nothing to cut without the network")
        else:
            cut_child(house_cfg, node_name, report)
        _append_journal(journal, {"ts": _now_iso(), "phase": "complete", "done": report.done,
                                  "failed": report.failed, "residuals": report.residuals})
        return report

    manifest = load_minted()
    report.planned = child_steps + _plan_manifest(manifest) + _plan_local_paths()
    if level >= 2:
        cmd, why = app_removal()
        report.planned.append({"kind": "app", "command": " ".join(cmd)} if cmd
                              else {"kind": "app", "refused": why})
    if level >= 3:
        report.residuals.append(
            "level 3 (wipe the persistence partition) waits on the pocket image — this body "
            "has no persistence layout to wipe")

    if aim == "all" and children:
        report.residuals.append(
            f"children cut off from this throne first ({', '.join(children)}); their own "
            "disks are untouched — a remote wipe waits on node enrollment")

    from xlii.vault import management_key

    mgmt = management_key()
    mgmt_key = mgmt.value
    team_id = ""
    if manifest.keys:
        team_id = manifest.keys[0].team_id
    elif manifest.collections:
        team_id = manifest.collections[0].team_id

    clients = None
    if mgmt_key and team_id and not local_only:
        try:
            from xlii.client import Clients
            from xlii.config import GlobalConfig

            cfg = GlobalConfig.load()
            cfg.management_api_key = mgmt_key
            clients = Clients.from_config(cfg)
        except Exception:
            clients = None

    if mgmt_key and team_id:
        report.residuals.extend(
            _prefix_residuals(manifest, mgmt_key, team_id, clients=clients)
        )

    plan_record = {
        "ts": _now_iso(),
        "phase": "plan",
        "aim": aim,
        "target": target,
        "level": level,
        "dry_run": dry_run,
        "local_only": local_only,
        "planned": report.planned,
        "residuals": list(report.residuals),
    }
    if local_only and level >= 1:
        surviving = {
            "keys": [{"id": k.key_id, "team_id": k.team_id} for k in manifest.keys],
            "collections": [
                {"id": c.collection_id, "team_id": c.team_id} for c in manifest.collections
            ],
        }
        plan_record["surviving_cloud_ids"] = surviving
    _append_journal(journal, plan_record)

    if level == 0 or dry_run:
        return report

    if children:
        if local_only:
            report.residuals.append(
                f"--local-only: children not cut off ({', '.join(children)}) — run "
                "`xlii destroy-all --aim node --target <name> --keys-and-local` online")
        else:
            for child in children:
                cut_child(house_cfg, child, report)
            _append_journal(journal, {"ts": _now_iso(), "phase": "children",
                                      "done": [d for d in report.done
                                               if str(d.get("kind", "")).startswith("child-")],
                                      "failed": [f for f in report.failed
                                                 if str(f.get("kind", "")).startswith("child-")]})

    remote_ok = True
    if not local_only:
        if not mgmt_key:
            report.failed.append(
                {"kind": "remote", "error": "no management key (vault or "
                 "XAI_MANAGEMENT_API_KEY) — cannot revoke cloud"}
            )
            remote_ok = False
        else:
            remote_ok = _remote_revoke(
                manifest, mgmt_key, dry_run=False, done=report.done, failed=report.failed
            )

    if not remote_ok:
        report.residuals.append("halted before local wipe due to remote failure")
        _append_journal(
            journal,
            {
                "ts": _now_iso(),
                "phase": "halt",
                "failed": report.failed,
                "residuals": report.residuals,
            },
        )
        return report

    if mgmt_key:
        os.environ.pop(_MGMT_ENV, None)
    if mgmt.in_vault:
        # Named in the journal on its own: the vault file goes next, but the
        # privileged slot is removed first so a half-wiped vault never keeps it.
        from xlii.vault import VaultError, clear_management_key

        try:
            if clear_management_key():
                report.done.append({"kind": "mgmt-key", "status": "removed from vault"})
        except VaultError as e:
            report.failed.append({"kind": "mgmt-key", "error": f"vault: {e}"})

    _wipe_local_tree(
        dry_run=False,
        journal_path=journal,
        done=report.done,
        failed=report.failed,
    )

    from xlii.vault import clear_admin_secret, wipe_vault_verified

    wipe = wipe_vault_verified()
    if wipe.wiped:
        report.done.append({"kind": "vault", "status": "wiped"})
    else:
        report.residuals.extend(wipe.residuals)
    clear_admin_secret()

    residual = mgmt_key_residual(in_vault=mgmt.in_vault,
                                 in_env=mgmt.in_env or bool(os.environ.get(_MGMT_ENV)))
    if residual:
        report.residuals.append(residual)

    if level >= 2:
        # Last: the app goes after every key and file is gone, so a failed
        # uninstall never leaves secrets behind it (pocket-substrate P2).
        _remove_app(report)

    _append_journal(
        journal,
        {
            "ts": _now_iso(),
            "phase": "complete",
            "done": report.done,
            "failed": report.failed,
            "residuals": report.residuals,
        },
    )
    return report
