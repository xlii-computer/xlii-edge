# xlii deps

`xlii deps review` reads the working-tree `uv.lock` and `pyproject.toml`
against `git show <base>:uv.lock`. The default base is `origin/main`.
`xlii doctor` shows the same findings under "dependencies".

Five kinds of change, worst first:

- **bad** — the same version, but the sdist hash, the sdist's presence, or
  the set of wheel hashes changed.
- **warn** — a major bump: the first numeric component, after an optional
  epoch, grew.
- **warn** — a package new in the lock and named in no `pyproject.toml`
  dependency list (project dependencies, optional dependencies, and
  dependency groups). The line names the packages that pull it in.
- **warn** — the package's source moved (registry URL, an editable path,
  or the source table's keys).
- **note** — a new package, or one whose version changed, with an upload
  time inside the last 72 hours.

A patch or a minor bump is quiet. A removal is quiet. The command never
installs, never blocks, and never uses the network. It always exits 0.

```
xlii deps review
xlii deps review origin/main
```
