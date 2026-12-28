# xlii runs

Manage exercise runs kept by **atlas** on this box (sent from Mojo's `runs`
widget over OMEMO; speak-easy #57).

## Usage

```
xlii runs list [--kind walk|run|ride|hike|other]   # list kept runs (names and figures only)
xlii runs rm <id>                                  # delete one kept run from this box
```

## Privacy and storage

- Kept runs live in `~/.config/xlii/maps/runs.json` (`0600` in a `0700`
  directory) — never in a repository, never on atlas's desk, never in a tape
  or log.
- `keep` asks on the wire are answered purely by code with no model call.
  Local place names come offline from the box's own map index (parks, nature
  reserves, recreation grounds, and the town — never streets).
- No coordinate and no path reaches any model, `xlii runs list`, atlas's desk
  digest, or the audit log.
- Re-sending the same run id replaces that run in place. Deleting a run on the
  phone leaves atlas's copy on the box; use `xlii runs rm <id>` to delete it
  here.
- `xlii runs list` is an `owner` command (refused from Mojo's run door and
  seat shells); `xlii runs rm` is a `destroy` command.
