"""speak-easy #75: a write outside the desk asks the owner, whichever tool makes it.

The shell grader passed ``sed -i`` on a file outside the seat's desk (a shell
start-up file in the owner's home) as a change inside the desk, while ``rm`` of
the same file asked. These tests hold every tool #75 names, and the others
found on the same road, inside the desk (no new ask) and outside it (asks:
``modifies-system`` or above), including a path that leaves the desk by ``..``,
by a symlink, or by a ``cd`` earlier on the line. No line is run.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from xlii import shellgate as SG

ASKS = SG.SEVERITY[SG.MODIFIES_SYSTEM]


@pytest.fixture
def desk(tmp_path):
    """A scratch desk with a file in it, a file outside it, and a symlink in the desk that leads out."""
    d = tmp_path / "desk"
    d.mkdir()
    (d / "notes.txt").write_text("x", encoding="utf-8")
    (d / "sub").mkdir()
    out = tmp_path / "outside"
    out.mkdir()
    (out / "rc").write_text("x", encoding="utf-8")
    (d / "escape").symlink_to(out)
    return d, out


def _grade(line: str, root: Path) -> str:
    return SG.classify_command(line, root)


def _asks(line: str, root: Path) -> bool:
    return SG.SEVERITY[_grade(line, root)] >= ASKS


# Each tool: (a line that writes inside the desk, the same line pointed outside).
# ``{O}`` is a file outside the desk, ``{D}`` a folder outside it.
PAIRS = [
    ("sed -i", "sed -i s/a/b/ notes.txt", "sed -i s/a/b/ {O}"),
    ("sed -i.bak", "sed -i.bak s/a/b/ notes.txt", "sed -i.bak s/a/b/ {O}"),
    ("sed -in", "sed -in s/a/b/ notes.txt", "sed -in s/a/b/ {O}"),
    ("sed --in-place", "sed --in-place s/a/b/ notes.txt", "sed --in-place s/a/b/ {O}"),
    ("sed -e … -i", "sed -e s/a/b/ -i notes.txt", "sed -e s/a/b/ -i {O}"),
    ("sed -i home", "sed -i s/a/b/ notes.txt", "sed -i s/a/b/ ~/.bashrc"),
    ("sed -i $HOME", "sed -i s/a/b/ notes.txt", "sed -i s/a/b/ $HOME/.profile"),
    ("perl -pi -e", "perl -pi -e s/a/b/ notes.txt", "perl -pi -e s/a/b/ {O}"),
    ("perl -i.bak -pe", "perl -i.bak -pe s/a/b/ notes.txt", "perl -i.bak -pe s/a/b/ {O}"),
    ("perl -i -pe", "perl -i -pe s/a/b/ notes.txt", "perl -i -pe s/a/b/ {O}"),
    ("ruby -i -pe", "ruby -i -pe 'x' notes.txt", "ruby -i -pe 'x' {O}"),
    ("awk -i inplace", "awk -i inplace '{{print}}' notes.txt", "awk -i inplace '{{print}}' {O}"),
    ("gawk --include=inplace", "gawk --include=inplace '{{print}}' notes.txt", "gawk --include=inplace '{{print}}' {O}"),
    ("yq -i", "yq -i .a=1 notes.txt", "yq -i .a=1 {O}"),
    ("tee", "echo x | tee notes.txt", "echo x | tee {O}"),
    ("tee -a", "echo x | tee -a notes.txt", "echo x | tee -a {O}"),
    ("cp", "cp notes.txt copy.txt", "cp notes.txt {O}"),
    ("cp -t", "cp -t sub notes.txt", "cp -t {D} notes.txt"),
    ("cp --target-directory=", "cp --target-directory=sub notes.txt", "cp --target-directory={D} notes.txt"),
    ("mv", "mv notes.txt n2.txt", "mv notes.txt {O}"),
    ("mv --target-directory=", "mv --target-directory=sub notes.txt", "mv --target-directory={D} notes.txt"),
    ("install", "install notes.txt n2.txt", "install notes.txt {O}"),
    ("install --target-directory=", "install --target-directory=sub notes.txt", "install --target-directory={D} notes.txt"),
    ("redirect >", "echo x > notes.txt", "echo x > {O}"),
    ("redirect >>", "echo x >> notes.txt", "echo x >> {O}"),
    ("truncate", "truncate -s 0 notes.txt", "truncate -s 0 {O}"),
    ("ln -sf", "ln -sf notes.txt link", "ln -sf notes.txt {O}"),
    ("ln --target-directory=", "ln -s --target-directory=sub notes.txt", "ln -s --target-directory={D} notes.txt"),
    ("touch", "touch notes.txt", "touch {O}"),
    ("mkdir", "mkdir -p sub/new", "mkdir -p {D}/new"),
    ("rmdir", "rmdir sub", "rmdir {D}"),
    ("chgrp", "chgrp staff notes.txt", "chgrp staff {O}"),
    ("rename", "rename s/a/b/ notes.txt", "rename s/a/b/ {O}"),
    ("patch", "patch notes.txt fix.diff", "patch {O} fix.diff"),
    ("patch -o", "patch -o out.txt notes.txt fix.diff", "patch -o {O} notes.txt fix.diff"),
    ("tar -C", "tar -xf a.tar -C sub", "tar -xf a.tar -C {D}"),
    ("tar --directory=", "tar -xf a.tar --directory=sub", "tar -xf a.tar --directory={D}"),
    ("tar -czf", "tar -czf a.tgz sub", "tar -czf {O}.tgz sub"),
    ("tar old-style czf", "tar czf a.tgz sub", "tar czf {O}.tgz sub"),
    ("unzip -d", "unzip a.zip -d sub", "unzip a.zip -d {D}"),
    ("rsync local", "rsync notes.txt sub/", "rsync notes.txt {D}/"),
    ("sort -o", "sort -o out.txt notes.txt", "sort -o {O} notes.txt"),
    ("find -delete", "find sub -name '*.tmp' -delete", "find {D} -name '*.tmp' -delete"),
    ("find -exec sed -i", "find sub -exec sed -i s/a/b/ {{}} +", "find {D} -exec sed -i s/a/b/ {{}} +"),
    ("env sed -i", "env sed -i s/a/b/ notes.txt", "env sed -i s/a/b/ {O}"),
    ("rm (the control)", "rm notes.txt", "rm {O}"),
]


@pytest.mark.parametrize("name,inside,outside", PAIRS, ids=[p[0] for p in PAIRS])
def test_each_writing_tool_asks_outside_the_desk_and_not_inside(desk, name, inside, outside):
    """source: spec speak-easy #75 (dispatch 2026-12-19 00:21 CST: "Make a write outside the desk ask the owner, as rm there does, whichever tool makes it. No new ask for a write inside the desk.")"""
    d, out = desk
    line = outside.format(O=out / "rc", D=out)
    assert _asks(line, d), f"{name}: {line} graded {_grade(line, d)}"
    assert not _asks(inside, d), f"{name}: {inside} graded {_grade(inside, d)}"


@pytest.mark.parametrize("line", [
    "sed -i s/a/b/ ../outside/rc",
    "sed -i s/a/b/ sub/../../outside/rc",
    "sed -i s/a/b/ escape/rc",
    "perl -pi -e s/a/b/ escape/rc",
    "echo x > escape/rc",
    "touch ../outside/new",
    "cp notes.txt escape/",
])
def test_a_path_that_leaves_the_desk_by_dotdot_or_a_symlink_asks(desk, line):
    """source: spec speak-easy #75 (the job's point 3: "a path that leaves the desk by .. or a symlink")"""
    d, _out = desk
    assert _asks(line, d), f"{line} graded {_grade(line, d)}"


@pytest.mark.parametrize("line", [
    "cd ~ && rm .bashrc",
    "cd ~ && sed -i s/a/b/ .bashrc",
    "cd ~; echo x > .bashrc",
    "cd && touch .profile",
    "cd .. && rm outside/rc",
    "cd /etc || true; sed -i s/a/b/ hosts",
    "cd - && rm x",
    "cd $SOMEWHERE && rm x",
    "pushd ~ && rm .bashrc",
    "cd escape && echo x > rc",
])
def test_a_write_after_a_cd_out_of_the_desk_asks(desk, line):
    """source: spec speak-easy #75 (point 1, "what else takes the same road": each line runs from the desk, and a relative path after a cd out of it is a path outside it — rm included, which asked only when the path itself was spelled outside)"""
    d, _out = desk
    assert _asks(line, d), f"{line} graded {_grade(line, d)}"


@pytest.mark.parametrize("line", [
    "cd nope; rm ../outside/rc",
    "cd nope || true; echo x >> ../outside/rc",
    "(cd sub); sed -i s/a/b/ ../outside/rc",
    "cd sub | true; mv notes.txt ../outside/rc",
    "bash -c 'cd sub'; chmod 777 ../outside/rc",
    "echo $(cd sub); touch ../outside/new",
])
def test_a_cd_the_shell_may_not_carry_does_not_hide_a_path_out_of_the_desk(desk, line):
    """source: review of speak-easy #75 (2026-12-19): a cd that fails, or runs in a subshell, a pipeline, `bash -c` or `$(…)`, leaves the line in the desk's root, so `..` from there leaves the desk; on dev `rm`, `mv`, `chmod` and a redirect there asked, and the branch's cd made them inside"""
    d, _out = desk
    assert _asks(line, d), f"{line} graded {_grade(line, d)}"
    assert SG.classify_command("cd nope; rm -rf ../outside", d) == SG.IRREVERSIBLE


@pytest.mark.parametrize("line", [
    "cd sub && rm x",
    "cd sub && sed -i s/a/b/ x",
    "cd sub && cd .. && touch notes.txt",
    "cd ~ ; cd {desk} && rm notes.txt",
    "cd {desk}/sub && echo x > y",
])
def test_a_cd_that_stays_in_the_desk_adds_no_ask(desk, line):
    """source: spec speak-easy #75 ("No new ask for a write inside the desk"): a cd into the desk's own folders keeps its writes as they were"""
    d, _out = desk
    line = line.format(desk=d)
    assert not _asks(line, d), f"{line} graded {_grade(line, d)}"


@pytest.mark.parametrize("line", [
    "sed -n p {O}",
    "sed s/a/b/ {O}",
    "perl -ne print {O}",
    "awk '{{print}}' {O}",
    "cd {D} && ls -la",
    "cd {D} && cat rc",
    "cd ~ && git status",
    "tar -tf {D}/a.tar",
])
def test_reading_outside_the_desk_is_not_a_new_ask(desk, line):
    """source: spec speak-easy #75 ("nothing the owner's own shell at the face does today is newly refused without being named"): reads outside the desk, and reads after a cd, ask no more than they did"""
    d, out = desk
    line = line.format(O=out / "rc", D=out)
    assert not _asks(line, d), f"{line} graded {_grade(line, d)}"


def test_awk_inplace_is_a_write_even_inside_the_desk(desk):
    """source: spec speak-easy #75 (found on the same road: gawk's inplace extension rewrites its files, yet `awk -i inplace` graded read-only, so a read-only worker could rewrite files)"""
    d, _out = desk
    assert _grade("awk -i inplace '{print}' notes.txt", d) == SG.MODIFIES_PROJECT
    assert _grade("gawk -iinplace '{print}' notes.txt", d) == SG.MODIFIES_PROJECT
    assert _grade("awk -i inplace.awk '{print}' notes.txt", d) == SG.MODIFIES_PROJECT
    assert _grade("awk -v x=1 '{print}' notes.txt", d) == SG.READ_ONLY


def test_the_reason_names_the_tool_and_the_path_outside(desk):
    """source: spec shellgate G5 (the reason for the final tier names what reached it) + speak-easy #75"""
    d, out = desk
    cls, why = SG.classify_command_explained(f"sed -i s/a/b/ {out / 'rc'}", d)
    assert cls == SG.MODIFIES_SYSTEM and "sed -i" in why and str(out / "rc") in why
    cls, why = SG.classify_command_explained("cd ~ && rm .bashrc", d)
    assert cls == SG.MODIFIES_SYSTEM and "outside root" in why
