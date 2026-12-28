"""Move a project's memory to the drive store, and restore one from Drive —
proposals/drive-memory.md D2.

**Move** (``xlii memory move``): before anything changes, every document in
the project's xAI Collection is matched to a file in the project (relpath and
sha). A document with no local file stops the move by name, unless ``fetch``
saves it into ``collection-only/`` in the project first (the owner's choice:
it adds files to the tree). Then the project's store becomes ``drive``, a full
sync fills the local index and Drive, and the Collection's id is kept as
``storage_meta.previous_collection_id``. The Collection itself is never
deleted here: with no project claiming it, ``xlii gc`` lists it as an orphan
for the owner to remove.

**Restore** (``xlii memory restore``): a project's Drive folder downloaded
into a folder, the files' Drive ids written into the new ledger (so the next
sync updates those copies rather than making new ones), and a sync to build
the local index. No ref lists the projects xlii keeps on Drive.
"""

from __future__ import annotations

import hashlib
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Optional

from xlii import google_oauth as go
from xlii.storage_drive import API, COMPARTMENT, FOLDER_MIME, TOP_FOLDER, DriveBackend, allocate_ref

FETCH_DIR = "collection-only"


class MoveError(RuntimeError):
    """A move or restore that cannot go on; the message says what to do."""


@dataclass
class MovePlan:
    collection_id: str
    remote: dict[str, dict]                 # relpath -> {file_id, sha256, name}
    local_count: int
    only_remote: list[str] = field(default_factory=list)   # in the Collection, not in the project
    differs: list[str] = field(default_factory=list)       # in both, different bytes (the local file wins)

    def lines(self) -> list[str]:
        out = [f"Collection {self.collection_id}: {len(self.remote)} documents · the project: "
               f"{self.local_count} files"]
        if self.differs:
            out.append(f"{len(self.differs)} differ from the project's file — the project's file is kept")
        if self.only_remote:
            shown = ", ".join(self.only_remote[:10]) + (f" … (+{len(self.only_remote) - 10})"
                                                        if len(self.only_remote) > 10 else "")
            out.append(f"{len(self.only_remote)} only in the Collection: {shown}")
        return out


def _safe_rel(rel: str) -> PurePosixPath:
    p = PurePosixPath(str(rel or ""))
    if not rel or p.is_absolute() or ".." in p.parts or "\\" in rel:
        raise MoveError(f"refused: {rel!r} is not a path inside a project")
    return p


def plan_move(clients: Any, project: Any, cfg: Any) -> MovePlan:
    """Match the Collection against the project, changing nothing."""
    from xlii.sync import fetch_collection_state, scan_tracked

    cid = (getattr(project, "collection_id", "") or "").strip()
    if not cid:
        raise MoveError(f"{project.name} has no Collection to move from (its store is "
                        f"{getattr(project, 'storage', '') or 'local'})")
    try:
        remote = fetch_collection_state(clients, cid)
    except Exception as e:  # noqa: BLE001 — any Collection read failure is said with the way on
        details = getattr(e, "details", None)
        detail = " ".join(str(details() if callable(details) else e).split())[:200]
        raise MoveError(f"the Collection {cid} could not be read ({type(e).__name__}: {detail}) — nothing "
                        "was changed. `--from-files` moves from the project's files alone") from e
    local = scan_tracked(project, cfg)
    only = sorted(r for r in remote if r not in local)
    differs = sorted(r for r, d in remote.items()
                     if r in local and d.get("sha256") and d["sha256"] != local[r].sha256)
    return MovePlan(collection_id=cid, remote=remote, local_count=len(local), only_remote=only, differs=differs)


def fetch_only_remote(clients: Any, project: Any, plan: MovePlan,
                      say: Callable[[str], None] = lambda s: None) -> list[str]:
    """Save each Collection-only document into ``collection-only/<relpath>``
    in the project. A file already there is left alone and named."""
    root = Path(project.project_root)
    written: list[str] = []
    for rel in plan.only_remote:
        dest = root / FETCH_DIR / _safe_rel(rel)
        if dest.exists():
            say(f"kept: {FETCH_DIR}/{rel} is already there — not fetched again")
            continue
        data = clients.xai.files.content(plan.remote[rel]["file_id"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(bytes(data))
        written.append(f"{FETCH_DIR}/{rel}")
    return written


def switch_to_drive(project: Any) -> str:
    """The project's store becomes ``drive``; the Collection's id is kept in
    ``storage_meta``. Returns the Drive folder."""
    from xlii.registry import Registry

    cid = (getattr(project, "collection_id", "") or "").strip()
    ref = allocate_ref(project.name, getattr(project, "conversation_id", "") or "")
    project.storage = "drive"
    project.storage_ref = ref
    project.storage_meta = {"folder": ref, **({"previous_collection_id": cid} if cid else {})}
    project.collection_id = ""
    project.local_only = False
    project.save()
    reg = Registry.load()
    entry = reg.find_by_path(project.project_root)
    if entry is not None and entry.collection_id:
        entry.collection_id = ""
        reg.save()
    return ref


def move_to_drive(clients: Any, project: Any, cfg: Any, *, fetch: bool = False, from_files: bool = False,
                  say: Callable[[str], None] = lambda s: None) -> Any:
    """The whole move: plan, refuse or fetch, switch, sync. Returns the sync's
    stats. *from_files* skips the Collection (the owner's choice when it cannot
    be read — owner 2026-11-22, the desk's key saw none of the 16): the memory
    is rebuilt from the project's files, and whatever was only in the
    Collection stays wherever the Collection is."""
    from xlii.registry import Registry
    from xlii.sync import sync_project

    entry = Registry.load().find_by_path(project.project_root)
    if entry is not None and (entry.node or "").strip():
        raise MoveError(f"{project.name} is {entry.node}'s project — run the move on {entry.node}")
    if from_files:
        say("from the project's files alone — the Collection is not read; anything only in it stays there")
        ref = switch_to_drive(project)
        say(f"{project.name} now keeps its memory on Drive at {ref}")
        return sync_project(None, project, cfg)
    plan = plan_move(clients, project, cfg)
    for line in plan.lines():
        say(line)
    if plan.only_remote:
        if not fetch:
            raise MoveError(f"{len(plan.only_remote)} documents are only in the Collection — nothing was "
                            f"changed. `--fetch` saves them into {FETCH_DIR}/ in the project first")
        for rel in fetch_only_remote(clients, project, plan, say):
            say(f"fetched: {rel}")
    ref = switch_to_drive(project)
    say(f"{project.name} now keeps its memory on Drive at {ref}")
    return sync_project(None, project, cfg)


# --------------------------------------------------------------------------- #
#  restore
# --------------------------------------------------------------------------- #

def _get(url: str, what: str, http: Optional[Callable] = None) -> dict:
    return go.request_json(COMPARTMENT, "GET", url, what, http=http)


def drive_projects(*, http: Optional[Callable] = None) -> list[str]:
    """The project folders under xlii's top folder on Drive, as refs."""
    q = f"name = '{TOP_FOLDER}' and 'root' in parents and mimeType = '{FOLDER_MIME}' and trashed = false"
    top = _get(f"{API}/files?" + urllib.parse.urlencode({"q": q, "fields": "files(id)"}),
               "Drive lookup", http).get("files") or []
    if not top:
        return []
    q = f"'{top[0]['id']}' in parents and mimeType = '{FOLDER_MIME}' and trashed = false"
    kids = _get(f"{API}/files?" + urllib.parse.urlencode({"q": q, "fields": "files(name)"}),
                "Drive lookup", http).get("files") or []
    return sorted(f"{TOP_FOLDER}/{k['name']}" for k in kids)


def _drive_files(ref: str, http: Optional[Callable]) -> list[dict]:
    q = (f"appProperties has {{ key='xlii_ref' and value='{ref.replace(chr(39), chr(92) + chr(39))}' }} "
         "and trashed = false")
    out: list[dict] = []
    token = ""
    while True:
        params = {"q": q, "fields": "nextPageToken,files(id,appProperties)", "pageSize": "1000"}
        if token:
            params["pageToken"] = token
        doc = _get(f"{API}/files?" + urllib.parse.urlencode(params), "Drive list", http)
        out.extend(doc.get("files") or [])
        token = str(doc.get("nextPageToken") or "")
        if not token:
            return out


def _name_of(ref: str) -> str:
    base = ref.rsplit("/", 1)[-1]
    head, _, tail = base.rpartition("-")
    return head if head and len(tail) == 12 else base


def restore(ref: str, into: Path, cfg: Any, *, http: Optional[Callable] = None,
            say: Callable[[str], None] = lambda s: None) -> Any:
    """Download *ref* into *into*, adopt it as a drive project on the same
    Drive folder, link each file to its Drive copy, sync. Returns the sync's
    stats. A different file already at a path is kept and named."""
    from xlii.config import ProjectConfig
    from xlii.sync import init_project, sync_project

    ref = ref.strip().strip("/")
    if not ref.startswith(f"{TOP_FOLDER}/"):
        raise MoveError(f"a restore names a folder under {TOP_FOLDER}/ (`xlii memory restore` lists them)")
    files = _drive_files(ref, http)
    if not files:
        raise MoveError(f"Drive has no files for {ref} (`xlii memory restore` lists the projects there)")
    into = Path(into).expanduser().resolve()
    into.mkdir(parents=True, exist_ok=True)
    linked: list[tuple[str, str, str]] = []
    for f in files:
        rel = str((f.get("appProperties") or {}).get("xlii_relpath") or "")
        dest = into / _safe_rel(rel)
        status, data = go.request(COMPARTMENT, "GET", f"{API}/files/{f['id']}?alt=media", http=http)
        if status >= 400:
            raise MoveError(f"Drive refused {rel}: HTTP {status}")
        if dest.exists() and dest.read_bytes() != data:
            say(f"kept: {rel} is already there with other content — not written")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        linked.append((rel, str(f["id"]), hashlib.sha256(data).hexdigest()))
    project = ProjectConfig.load(into)
    if project is None:
        project = init_project(None, into, name=_name_of(ref), storage="drive", cfg=cfg)
    elif (project.storage or "") != "drive":
        raise MoveError(f"{into} is already a {project.storage or 'local'} project — restore into a new folder")
    project.storage_ref = ref
    project.storage_meta = {**(project.storage_meta or {}), "folder": ref}
    project.save()
    store = DriveBackend(project, cfg, http=http)
    for rel, fid, sha in linked:
        store._put(rel, fid, sha)
    say(f"restored {len(linked)} files from {ref} into {into}")
    return sync_project(None, project, cfg)
