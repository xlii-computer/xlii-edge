"""Code-level classification of shell commands.

The model declares an `intent` on every bash call, but the model is not a
security boundary. This module independently classifies the command text and
the executor escalates whenever the classification is stronger than the
declared intent. Workers ("read-only") are enforced here, not by politeness.

Severity order (weakest → strongest):
    read-only < modifies-project < network < modifies-system < irreversible

`irreversible` is the top tier: operations that cannot be undone (force-push,
`rm -rf` outside the project, `terraform destroy`, `DROP TABLE`, `dd`, cloud
`delete`). It sits above `modifies-system` because "cannot be undone" is a
distinct risk from "changes the machine" — the executor treats it as a
confirm that cannot be waived even in elevated modes.
"""

from __future__ import annotations

import contextvars
import re
import shlex
from pathlib import Path
from typing import Optional

READ_ONLY = "read-only"
MODIFIES_PROJECT = "modifies-project"
NETWORK = "network"
MODIFIES_SYSTEM = "modifies-system"
IRREVERSIBLE = "irreversible"

SEVERITY = {
    READ_ONLY: 0, MODIFIES_PROJECT: 1, NETWORK: 2, MODIFIES_SYSTEM: 3,
    IRREVERSIBLE: 4,
}

# --------------------------------------------------------------------------- #
# Irreversible-command corpus.
#
# The catalog of grade-3 "cannot be undone" operations is ADAPTED (knowledge,
# not code) from JakeSelby/agent-harness's `grade-bash.py`, MIT-licensed
# © Jake Selby — see THIRD_PARTY_NOTICES.md. Their file is a Claude Code hook;
# this is a reimplementation of its corpus in shellgate's own idiom, so the
# grade binds every provider in xlii's tool loop, not one vendor's harness.
# --------------------------------------------------------------------------- #

# git subcommand + a flag/verb that makes it destructive.
_GIT_IRREVERSIBLE = {
    "push": ("--force", "-f", "--mirror", "--delete", "--prune"),
    "reset": ("--hard",),
    "clean": ("-f", "-fd", "-fx", "-ffdx", "--force"),
    "branch": ("-D",),
    "tag": ("-d", "--delete"),
    "stash": ("clear", "drop"),
    "filter-branch": (),   # always irreversible
    "filter-repo": (),
}
# git subcommands whose bare presence is irreversible (history rewrite / discard).
_GIT_IRREVERSIBLE_ALWAYS = {"filter-branch", "filter-repo"}

# First non-flag verb (or the whole command family) → irreversible.
_DESTROY_VERBS = {
    "terraform": {"destroy", "apply"},   # apply can be destructive; confirm it
    "pulumi": {"destroy"},
    "kubectl": {"delete"},
    "helm": {"delete", "uninstall"},
    "aws": {"delete", "terminate", "destroy", "purge", "remove-", "rm"},
    "gcloud": {"delete"},
    "az": {"delete", "purge"},
    "doctl": {"delete"},
    "flyctl": {"destroy"},
    "heroku": {"destroy"},
}

# Publish/release: irreversible outward (cannot unpublish cleanly).
_PUBLISH = {
    "npm": {"publish"},
    "cargo": {"publish"},
    "gem": {"push"},
    "twine": {"upload"},
    "gh": {"release"},   # gh release create/delete both consequential
}

# Binaries that are irreversible on their own (disk/partition/data destroyers).
_IRREVERSIBLE_BINARIES = {"mkfs", "dd", "shred", "wipefs", "sgdisk", "fdisk", "parted"}

# SQL destructive statement families (matched in a -c/-e body or a heredoc).
_SQL_IRREVERSIBLE_RE = re.compile(
    r"\b(drop\s+(table|database|schema|index)|truncate\s+table|"
    r"delete\s+from\b(?!.*\bwhere\b)|alter\s+table\s+\S+\s+drop)\b",
    re.IGNORECASE,
)
_SQL_CLIENTS = {"psql", "mysql", "mariadb", "sqlite3", "mongo", "mongosh", "cockroach"}

# Substring fallback for unparseable lines — verb families that mean
# irreversible even when we cannot tokenize. Fail-closed, never grade-down.
_IRREVERSIBLE_SCAN = (
    "push --force", "push -f", "push --mirror", "reset --hard",
    "filter-branch", "terraform destroy", "pulumi destroy", "kubectl delete",
    "drop table", "drop database", "truncate table", "mkfs", " dd ", "dd if=",
    "shred ", "rm -rf /", "npm publish", "cargo publish",
)

# Binaries that escalate straight to modifies-system.
SYSTEM_BINARIES = {
    "sudo", "su", "doas", "pkexec",
    "apt", "apt-get", "dpkg", "dnf", "yum", "pacman", "zypper", "brew",
    "snap", "flatpak",
    "systemctl", "service", "init", "telinit", "reboot", "shutdown", "halt",
    "poweroff", "mount", "umount", "mkfs", "fdisk", "parted", "dd",
    "useradd", "userdel", "usermod", "groupadd", "passwd", "chpasswd",
    "crontab", "at", "modprobe", "insmod", "rmmod", "sysctl",
    "iptables", "nft", "ufw", "firewall-cmd",
    "kill", "killall", "pkill",
    # G2 (shellgate-fail-closed): containers and namespaces, persistence, the
    # machine's own knobs — system-level on sight
    "docker", "podman", "nerdctl", "containerd", "ctr", "lxc", "lxd", "nsenter", "unshare",
    "chroot", "pivot_root", "socat", "launchctl", "osascript", "defaults", "firejail", "bwrap",
    "setcap", "setfacl", "chattr", "losetup", "cryptsetup", "swapon", "swapoff",
    "update-alternatives", "ldconfig", "visudo", "chsh", "chfn", "newgrp", "runuser",
    "machinectl", "nmcli", "networksetup", "route",
}

# Binaries whose primary job is the network.
NETWORK_BINARIES = {
    "curl", "wget", "ssh", "scp", "sftp", "rsync", "ftp", "nc", "ncat",
    "netcat", "telnet", "ping", "dig", "nslookup", "host", "nmap",
    # G2: downloaders, forges and clouds, infra drivers, tunnels; package
    # runners that download on demand (npx and kin) are network every time
    "aria2c", "axel", "httpie", "http", "https", "gh", "glab", "hub", "aws", "gcloud", "az",
    "kubectl", "helm", "terraform", "tofu", "pulumi", "ansible", "ansible-playbook", "rclone",
    "s3cmd", "mosh", "wg", "wg-quick", "tailscale", "ngrok", "cloudflared", "bore", "mc",
    "npx", "pnpx", "uvx",
    # G2 youtube: a video downloader is the network (the yt-dlp cards run it from their own door)
    "yt-dlp", "youtube-dl",
}

# Package managers: network when installing, system-ish either way — treat as
# network (their install dirs are usually user-local in this workflow).
PKG_MANAGERS = {"pip", "pip3", "npm", "yarn", "pnpm", "cargo", "gem", "go", "uv", "poetry", "composer",
                "pipx", "conda", "mamba", "micromamba", "apk", "nix", "nix-env", "nix-shell", "guix",
                "cpan", "cpanm", "mix", "hex", "stack", "cabal"}
PKG_NET_VERBS = {"install", "uninstall", "add", "remove", "update", "upgrade", "publish", "download", "get",
                 "run"}   # `pipx run` downloads on demand

# Verb-split binaries (G2): network or system only for some verbs, the
# table's default otherwise. git keeps its own verb sets and logic below;
# it is listed here so one helper reads every table the same way.
_VERB_TABLE: dict[str, tuple[frozenset, frozenset, str]] = {
    # binary: (network verbs, system verbs, default class when no verb matches)
    "openssl": (frozenset({"s_client", "s_server", "ocsp"}), frozenset(), READ_ONLY),   # dgst/enc are local
    "dotnet": (frozenset({"add", "restore", "tool", "nuget"}), frozenset(), MODIFIES_PROJECT),
    "swift": (frozenset({"package"}), frozenset(), MODIFIES_PROJECT),
    "deno": (frozenset({"install", "add", "upgrade"}), frozenset(), MODIFIES_PROJECT),
    "bun": (frozenset({"add", "install", "x", "update", "upgrade"}), frozenset(), MODIFIES_PROJECT),
}
_IP_OBJECTS = {"link", "addr", "address", "route", "neigh", "neighbour", "rule", "tunnel", "netns", "maddr", "mroute"}
_IP_WRITES = {"add", "del", "delete", "set", "flush", "replace", "change", "up", "down", "exec"}


_GIT_VALUE_OPTS = {"-c", "-C", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix"}
_GIT_COMMAND_KEYS = ("core.sshcommand", "core.hookspath", "credential.helper", "core.pager", "core.editor",
                     "core.fsmonitor", "core.askpass", "diff.external", "merge.tool", "mergetool.",
                     "difftool.", "alias.", "sequence.editor", "gpg.program", "filter.", "url.", "include.path",
                     "includeif.")


def _git_verb(rest: list[str]) -> tuple[str, list[str]]:
    """``(verb, -c KEY=VAL settings)`` with git's global options peeled — a
    value after ``-c``/``-C``/``--git-dir``/``--work-tree``/``--namespace`` is
    never the verb (G3: `git -c core.sshCommand="curl x" fetch` is a fetch)."""
    configs: list[str] = []
    i = 0
    while i < len(rest):
        t = rest[i]
        if t.startswith("-"):
            if "=" in t and t.split("=", 1)[0] in _GIT_VALUE_OPTS:
                if t.startswith("-c="):
                    configs.append(t.split("=", 1)[1])
                i += 1
                continue
            if t in _GIT_VALUE_OPTS and i + 1 < len(rest):
                if t == "-c":
                    configs.append(rest[i + 1])
                i += 2
                continue
            i += 1
            continue
        return t, configs
    return "", configs


def _git_key_installs_a_command(key_or_setting: str) -> bool:
    key = key_or_setting.split("=", 1)[0].strip().lower()
    return any(key == k.rstrip(".") or key.startswith(k) for k in _GIT_COMMAND_KEYS)


def _classify_tail_segments(tokens: list[str], project_root: Optional[Path]) -> str:
    """The class of whatever follows an unknowable command word."""
    if not tokens:
        return READ_ONLY
    return classify_command(" ".join(tokens), project_root)


def _verb_class(binary: str, rest: list[str], table: dict) -> Optional[str]:
    """The class a verb-split binary earns from its first non-flag verb, or
    the table's default; None when the binary is not in the table."""
    entry = table.get(binary)
    if entry is None:
        return None
    net, system, default = entry
    verbs = [t for t in rest if not t.startswith("-")]
    verb = verbs[0] if verbs else ""
    if verb in system:
        return MODIFIES_SYSTEM
    if verb in net:
        return NETWORK
    return default


def _ip_class(rest: list[str]) -> str:
    """`ip addr` reads; `ip link set eth0 down` writes the machine's network."""
    words = [t for t in rest if not t.startswith("-")]
    if words and words[0] in _IP_OBJECTS and any(w in _IP_WRITES for w in words[1:]):
        return MODIFIES_SYSTEM
    return READ_ONLY

# Binaries that mutate the filesystem.
MUTATING_BINARIES = {
    "rm", "mv", "cp", "mkdir", "rmdir", "touch", "ln", "chmod", "chown",
    "chgrp", "tee", "truncate", "shred", "patch", "rename", "unzip", "tar",
    "install",
}

# Interpreters can do anything; classify as project mutation so a declared
# read-only `python -c "..."` mismatches and gets surfaced.
INTERPRETERS = {"python", "python3", "sh", "bash", "zsh", "dash", "fish",
                "node", "deno", "bun", "perl", "ruby", "php", "lua"}

# Wrappers whose first non-flag operand is the real command. Peeled so
# `env curl`, `nice wget`, `timeout 5 sudo` classify as the inner binary.
_WRAPPERS = {"env", "command", "exec", "nice", "nohup", "time", "stdbuf",
             "ionice", "catchsegv", "eatmydata", "timeout", "busybox"}
_SOURCE_BUILTINS = {".", "source"}

# Interpreter flags whose next argument is a script body to classify recursively.
_INTERPRETER_SCRIPT_FLAGS = {
    "python": {"-c"},
    "python3": {"-c"},
    "bash": {"-c"},
    "sh": {"-c"},
    "zsh": {"-c"},
    "dash": {"-c"},
    "fish": {"-c"},
    "node": {"-e", "-p"},
    "deno": {"-e", "eval"},
    "bun": {"-e", "-p"},
    "perl": {"-e", "-E"},
    "ruby": {"-e"},
    "php": {"-r"},
    "lua": {"-e"},
}

# Programs that execute code as a SIDE feature (shellgate-fail-closed G4):
# the flags whose next argument (or =-joined value) is a body to classify
# recursively, like _INTERPRETER_SCRIPT_FLAGS. Each is project mutation at
# least once such a body is present; the body may lift it to network/system.
CODE_SHELLOUT_TOOLS: dict[str, set] = {
    "awk": {"-f"}, "gawk": {"-f"}, "mawk": {"-f"}, "nawk": {"-f"},
    "vim": {"-c", "--cmd", "-S"}, "vi": {"-c"}, "nvim": {"-c", "--cmd", "-S"},
    "emacs": {"--eval", "-f", "--script", "-l"},
    "gdb": {"-ex", "-x", "--eval-command", "--command"},
    "lldb": {"-o", "-s", "--one-line", "--source"},
    "sqlite3": set(), "psql": {"-c"}, "mysql": {"-e"}, "mariadb": {"-e"},
    "tmux": set(), "screen": set(), "expect": {"-c"},
}
# Pagers and small editors shell out only INTERACTIVELY (agent bash has no
# TTY for `!`), so they read — unless a +cmd / -P / --pager argument is there.
_PAGERS = {"less", "more", "man", "nano", "pico"}
_VIM_LIKE = {"vim", "vi", "nvim"}
_VIM_WRITE_RE = re.compile(r"^\s*:?\s*(w|wq|x|xit|exit|wa|wqa|xa|update|up|sav|saveas)\b")
_AWK_SHELLOUT_RE = re.compile(r'\bsystem\s*\(\s*"([^"]*)"|"([^"]*)"\s*\|\s*getline|"([^"]*)"\s*\|')
_SQLITE_TELLS = (".shell", ".system", ".import")
_TMUX_TELLS = ("run-shell", "run", "send-keys", "send", "new-session", "new", "split-window", "splitw", "pipe-pane")
_SSH_TELL_RE = re.compile(r"^(ProxyCommand|LocalCommand)=(.*)$", re.IGNORECASE)


_AWK_LITERAL_RE = re.compile(r'"(?:[^"\\]|\\.)*"')
_AWK_PRINT_RE = re.compile(r"\bprintf?\b([^;{}\n]*)")
_AWK_PRINT_TARGET_RE = re.compile(r'>>?\s*("(?:[^"\\]|\\.)*")')


def _awk_side_effects(program: str, project_root: Optional[Path]) -> tuple[bool, Optional[str]]:
    """``(runs, writes)`` for an awk program: *runs* when it reaches a shell
    (`system(`, `| getline`, `|&`, `print | cmd`); *writes* is the class of
    its `print > file` redirections, None when it has none. A `>` inside a
    print's parentheses is a comparison, not a redirection."""
    runs = bool(re.search(r"\bsystem\s*\(|\|\s*getline|\|&", program))
    writes: Optional[str] = None
    for m in _AWK_PRINT_RE.finditer(program):
        body = m.group(1)
        for t in _AWK_PRINT_TARGET_RE.finditer(body):
            writes = _severity_max(writes or READ_ONLY, _write_class(t.group(1)[1:-1], project_root, "awk print >"))
        bare = _AWK_LITERAL_RE.sub("", _AWK_PRINT_TARGET_RE.sub("", body))
        prev = None
        while prev != bare:
            prev, bare = bare, re.sub(r"\([^()]*\)", "", bare)
        if "|" in bare:
            runs = True
        if ">" in bare:
            writes = _bump(writes or READ_ONLY, MODIFIES_PROJECT, "awk print > writes a file")
    return runs, writes


def _shell_body(binary: str, body: str) -> str:
    """The shell command inside a tool's body, if it is one: vim's ``:!cmd``,
    gdb's ``shell cmd``/``!cmd``, psql's ``\\! cmd``. '' when the body is the
    tool's own language (an ex command, a SELECT)."""
    b = body.strip()
    if binary in _VIM_LIKE:
        b = b.lstrip(":").strip()
        return b[1:].strip() if b.startswith("!") else ""
    if binary in ("gdb", "lldb"):
        if b.startswith("!"):
            return b[1:].strip()
        if b.split(" ", 1)[0] in ("shell", "sh", "platform", "script"):
            return b.split(" ", 1)[1].strip() if " " in b else ""
        return ""
    if binary in ("psql", "mysql", "mariadb"):
        return b[2:].strip() if b.startswith("\\!") else (b[6:].strip() if b.lower().startswith("system") else "")
    if binary == "emacs":
        return ""
    return b


def _shellout_class(binary: str, rest: list[str], project_root: Optional[Path]) -> Optional[str]:
    """G4: the class a side-feature tool earns from its bodies and tells, or
    None when the tool has none (then its table default / membership rules)."""
    if binary in _PAGERS:
        tells = [t for t in rest if t.startswith("+") or t in ("-P", "--pager", "-e")]
        if not tells:
            return None
        cls = MODIFIES_PROJECT
        for t in rest:
            body = t[1:] if t.startswith("+") else ""
            if body.startswith("!"):
                cls = _severity_max(cls, classify_command(body[1:], project_root))
        i = 0
        while i < len(rest):
            if rest[i] in ("-P", "--pager") and i + 1 < len(rest):
                cls = _severity_max(cls, classify_command(rest[i + 1], project_root))
            i += 1
        return cls
    if binary not in CODE_SHELLOUT_TOOLS and binary not in ("ssh", "rsync"):
        return None
    cls: Optional[str] = None
    flags = CODE_SHELLOUT_TOOLS.get(binary, set())
    bodies: list[str] = []
    i = 0
    while i < len(rest):
        t = rest[i]
        if t in flags and i + 1 < len(rest):
            bodies.append(rest[i + 1])
            i += 2
            continue
        if "=" in t and t.split("=", 1)[0] in flags:
            bodies.append(t.split("=", 1)[1])
        elif binary in _VIM_LIKE and t.startswith("+") and len(t) > 1:
            bodies.append(t[1:])                    # +cmd is -c's synonym in vim (OPERATOR DECIDES)
        i += 1
    if binary in ("awk", "gawk", "mawk", "nawk"):
        # every operand is read, not just the first: `-v c=… ` / `-F ,` shift
        # the program's position (security-audit-2026-11 S1)
        program = "\n".join(t for t in rest if t not in bodies)
        for m in _AWK_SHELLOUT_RE.finditer(program):
            inner = next((g for g in m.groups() if g), "")
            cls = _severity_max(cls or MODIFIES_PROJECT, classify_command(inner, project_root) if inner else MODIFIES_PROJECT)
        runs, writes = _awk_side_effects(program, project_root)
        if runs:
            # system(c) / `print | c` with c built in the program: every string
            # it could have been built from is classified as a command
            cls = _severity_max(cls or MODIFIES_PROJECT, MODIFIES_PROJECT)
            candidates = [lit[1:-1] for lit in _AWK_LITERAL_RE.findall(program)]
            candidates += [t.split("=", 1)[1] for t in rest if re.match(r"^[A-Za-z_]\w*=", t)]
            for c in candidates:
                if c.strip():
                    cls = _severity_max(cls, classify_command(c, project_root))
        if writes is not None:
            cls = _severity_max(cls or READ_ONLY, writes)
        if bodies:                                   # -f prog.awk: a program we cannot see
            cls = _severity_max(cls or READ_ONLY, MODIFIES_PROJECT)
        return cls
    if binary == "sqlite3":
        words = " ".join(rest)
        for tell in _SQLITE_TELLS:
            if tell in rest or f" {tell} " in f" {words} ":
                after = words.split(tell, 1)[1].strip() if tell in words else ""
                cls = _severity_max(cls or MODIFIES_PROJECT,
                                    classify_command(after, project_root) if after and tell != ".import" else MODIFIES_PROJECT)
        return cls
    if binary in ("tmux", "screen"):
        words = [t for t in rest if not t.startswith("-")]
        if words and words[0] in _TMUX_TELLS:
            tail = " ".join(w for w in words[1:] if w not in ("Enter", "C-m"))
            return _severity_max(MODIFIES_PROJECT, classify_command(tail, project_root) if tail else READ_ONLY)
        return None
    if binary == "ssh":
        i = 0
        while i < len(rest):
            if rest[i] == "-o" and i + 1 < len(rest):
                m = _SSH_TELL_RE.match(rest[i + 1])
                if m:
                    cls = _severity_max(cls or NETWORK, classify_command(m.group(2), project_root))
                i += 2
                continue
            i += 1
        return cls
    if binary == "rsync":
        i = 0
        while i < len(rest):
            if rest[i] in ("-e", "--rsh") and i + 1 < len(rest):
                cls = _severity_max(cls or NETWORK, classify_command(rest[i + 1], project_root))
                i += 2
                continue
            if rest[i].startswith("--rsh="):
                cls = _severity_max(cls or NETWORK, classify_command(rest[i].split("=", 1)[1], project_root))
            i += 1
        return cls
    if not bodies:
        return None
    cls = MODIFIES_PROJECT
    for body in bodies:
        shell = _shell_body(binary, body)
        if shell:
            cls = _severity_max(cls, classify_command(shell, project_root))
            if _script_uses_network(shell):
                cls = _severity_max(cls, NETWORK)
        elif binary in _VIM_LIKE and not _VIM_WRITE_RE.match(body) and body.strip(": ") not in ("",):
            # an ex command that neither shells out nor writes (q, set, …) reads
            cls = _severity_max(READ_ONLY if cls == MODIFIES_PROJECT and len(bodies) == 1 else cls, READ_ONLY)
    if binary in _VIM_LIKE and all(not _shell_body(binary, b) and not _VIM_WRITE_RE.match(b) for b in bodies):
        return READ_ONLY
    return cls


# Build drivers run arbitrary recipe/rule shells — same "can do anything"
# posture as interpreters. Without this a read-only worker could run `make`.
BUILD_TOOLS = {"make", "gmake", "ninja", "cmake"}

# Binaries that are read-only BY MEMBERSHIP. Anything not listed anywhere
# in this module classifies as modifies-project: the classifier is a
# security boundary (workers are capped by it) and "never heard of it"
# must not mean "harmless". Add a name here only with a one-line reason;
# a name that can execute arbitrary code (pagers with `!`, REPLs, editors)
# belongs in INTERPRETERS or CODE_SHELLOUT_TOOLS instead.
READ_ONLY_BINARIES = {
    # listing / reading
    "ls", "dir", "cat", "head", "tail", "wc", "file", "stat", "du", "df",
    "pwd", "tree", "realpath", "readlink", "basename", "dirname",
    # searching
    "grep", "egrep", "fgrep", "rg", "ag", "ack", "fd", "fdfind", "locate",
    # text filters (stdin→stdout, no -i)
    "sort", "uniq", "cut", "tr", "rev", "tac", "nl", "fold", "fmt", "column",
    "paste", "join", "diff", "cmp", "comm", "strings", "xxd", "od", "hexdump",
    "base64", "md5sum", "sha1sum", "sha256sum", "sha512sum", "cksum",
    "jq", "yq", "tsort", "expand", "unexpand",
    # printing / trivial
    "echo", "printf", "true", "false", "test", "[", "seq", "yes", "sleep",
    # identity / environment (read)
    "which", "whereis", "type", "date", "uname", "id", "whoami", "hostname",
    "arch", "nproc", "uptime", "env", "printenv", "locale", "tty",
    # process/system READ (no signals — kill/pkill are SYSTEM)
    "ps", "top", "htop", "pgrep", "lsof", "free", "vmstat",
    # static analysis / test runners — run PROJECT code, see OPERATOR DECIDES
    # in proposals/shellgate-fail-closed.md G1
    "pytest", "ruff", "mypy", "pyright", "flake8", "pylint", "black", "isort",
    # awk reads as a filter; its system()/getline side feature is G4's row 14
    "awk", "gawk", "mawk", "nawk",
    # pagers and small editors shell out only at a TTY; +cmd / -P / --pager
    # bodies are classified (G4)
    "less", "more", "man", "nano", "pico",
    # package-database queries: they only read (operator-hand O1)
    "dpkg-query", "apt-cache",
}

# The look a system binary also has (proposals/mojo-operator-hand.md O1): what
# is installed, what a unit is doing. A SYSTEM_BINARIES name is modifies-system
# on sight; these forms alone read as read-only, and only when every word fits
# — one option outside the look's own set and the line is a system line again.
# Action flags first (dpkg, crontab): the first word is the look.
_SYSTEM_LOOK_FLAGS: dict[str, frozenset] = {
    "dpkg": frozenset({"-l", "--list", "-s", "--status", "-L", "--listfiles", "-S", "--search",
                       "-p", "--print-avail", "--get-selections", "--print-architecture",
                       "--print-foreign-architectures", "-C", "--audit", "--version"}),
    "crontab": frozenset({"-l"}),
}
# Verb first (apt, systemctl, flatpak, snap): the first non-option word is the look.
_SYSTEM_LOOK_VERBS: dict[str, frozenset] = {
    "apt": frozenset({"list", "show", "search", "policy", "depends", "rdepends"}),
    "systemctl": frozenset({"status", "is-active", "is-enabled", "is-failed", "list-units",
                            "list-unit-files", "list-timers", "list-sockets", "list-dependencies",
                            "show", "cat", "get-default"}),
    "flatpak": frozenset({"list", "info", "remotes", "history"}),
    "snap": frozenset({"list", "version"}),
}
# Options a verb look may carry; none reaches another machine or writes.
_SYSTEM_LOOK_OPTIONS = frozenset({
    "--user", "--system", "--no-pager", "--all", "-a", "--installed", "--upgradable", "--all-versions",
    "--full", "-l", "--plain", "--no-legend", "--quiet", "-q", "--app", "--runtime", "--columns",
    "--type", "-t", "--state", "--property", "-p", "--lines", "-n", "--version",
})


def _system_look(binary: str, rest: list[str]) -> bool:
    """True when a SYSTEM_BINARIES line is one of its read-only looks."""
    if not rest:
        return False
    flags = _SYSTEM_LOOK_FLAGS.get(binary)
    if flags is not None:
        if rest[0] not in flags:
            return False
        if binary == "crontab":
            return len(rest) == 1
        return not any(t.startswith("-") and t not in flags for t in rest[1:])
    verbs = _SYSTEM_LOOK_VERBS.get(binary)
    if verbs is None:
        return False
    options = [t for t in rest if t.startswith("-")]
    if any(t.split("=", 1)[0] not in _SYSTEM_LOOK_OPTIONS for t in options):
        return False
    words = [t for t in rest if not t.startswith("-")]
    if not words:
        return options == ["--version"]
    return words[0] in verbs

# `python -m <module>` for these modules is the same read as the bare tool.
_PY_READ_ONLY_MODULES = {"pytest", "ruff", "mypy", "flake8", "pylint", "this"}   # json.tool/pydoc can write

# Formatters rewrite files unless told to only look.
_FORMATTERS = {"black", "isort"}
_FORMATTER_LOOK_FLAGS = {"--check", "--diff", "-c", "--df"}

# Where a path-prefixed binary may still read as read-only: the system's own
# bin dirs. `./ls` is arbitrary code; `/usr/bin/ls` is ls.
_SYSTEM_BIN_DIRS = ("/bin/", "/usr/bin/", "/usr/local/bin/", "/opt/homebrew/bin/", "/sbin/", "/usr/sbin/")


def _known_binary(binary: str) -> bool:
    """True when *some* rule in this module will classify the binary.

    Unknown binaries fail toward modifies-project — the classifier is the
    worker ceiling, so a name it has never seen must not read as harmless.
    """
    return (
        binary in READ_ONLY_BINARIES
        or binary in SYSTEM_BINARIES
        or binary in NETWORK_BINARIES
        or binary in PKG_MANAGERS
        or binary in INTERPRETERS
        or binary in BUILD_TOOLS
        or binary in MUTATING_BINARIES
        or binary in _WRAPPERS
        or binary in _SOURCE_BUILTINS
        or binary in _IRREVERSIBLE_BINARIES
        or binary in _SQL_CLIENTS
        or binary in _VERB_TABLE
        or binary in CODE_SHELLOUT_TOOLS
        or binary in {"eval", "find", "xargs", "git", "sed", "ssh", "ip"}
    )


def _formatter_writes(binary: str, rest: list[str]) -> bool:
    """black / isort rewrite files unless they only check or diff."""
    return binary in _FORMATTERS and not any(t in _FORMATTER_LOOK_FLAGS for t in rest)


_PYTHON_NAMES = re.compile(r"^python(3(\.\d+)?)?$")       # python · python3 · python3.12 (a venv's own)


# Interpreter switches that take no value and may stand before ``-m`` (the
# instrument door runs ``python -P -m xlii.instrument_scripts.<card>``).
_PY_BOOL_SWITCHES = {"-P", "-I", "-E", "-s", "-S", "-B", "-u", "-O", "-OO", "-b", "-bb", "-q", "-v", "-d"}

# Shipped instrument scripts whose card spends or sends off the box (a
# capture-class action: grok-video's and gemini-video's paid renders,
# gemini-image's and muse-image's pictures, gemini-music's tracks,
# gemini-speech's spoken audio, gemini-study's upload and question,
# slopcannon's upload, a Gmail draft or a calendar event written to the
# owner's Google account — google-ecosphere G1/G3, antigravity-google-parity
# A3/A4; and the hosted-* cards' hosted_ai, which sends a picture, a recording
# or text to NVIDIA, Cloudflare or Hugging Face on the owner's key — Hugging
# Face bills paid credits). Run
# by hand — a shell step, an agent's bash — they are the network, never a
# local interpreter run (grok-film G1 review L5). A test holds this to the
# stock cards.
SPENDING_INSTRUMENT_SCRIPTS = frozenset({
    "xlii.instrument_scripts.bedrock_image",
    "xlii.instrument_scripts.gcal",
    "xlii.instrument_scripts.gemini_image",
    "xlii.instrument_scripts.gemini_music",
    "xlii.instrument_scripts.gemini_sandbox",
    "xlii.instrument_scripts.gemini_speech",
    "xlii.instrument_scripts.gemini_study",
    "xlii.instrument_scripts.gemini_video",
    "xlii.instrument_scripts.gmail",
    "xlii.instrument_scripts.grok_video",
    "xlii.instrument_scripts.hosted_ai",
    "xlii.instrument_scripts.muse_image",
    "xlii.instrument_scripts.slopcannon",
    "xlii.instrument_scripts.stack",     # other people's stacks on the house's keys: a snapshot or a deploy costs money
    "xlii.instrument_scripts.x_account",  # the owner's X sign-in: a post goes out as the owner, billed per request
})


# Shipped instrument scripts that reach the network without spending: run by
# hand they are the network too. The yt-dlp cards' scripts run yt-dlp against
# YouTube (G2 review L4); hf_intake reads the Hub and runs hf download; gdrive reads the owner's Google account on a token it
# reads from the vault itself (google-ecosphere G3 review M2); osv sends a
# lockfile's package names to OSV.dev (antigravity-google-parity A4). The
# spending scripts above are network as well.
NETWORK_INSTRUMENT_SCRIPTS = SPENDING_INSTRUMENT_SCRIPTS | frozenset({
    "xlii.instrument_scripts.ytdlp",
    "xlii.instrument_scripts.ytdlp_intake",
    "xlii.instrument_scripts.hf_intake",
    "xlii.instrument_scripts.gdrive",
    "xlii.instrument_scripts.osv",
    "xlii.instrument_scripts.xlii_market",
})

# A tripwire, best effort (G3 review M2): an inline script or ``-m`` module
# that names the vault or the Google sign-in can read a token and reach Google
# outside every card's wall — NETWORK. Any program running as the owner can
# read the vault; this only keeps a hand-typed one from passing as local.
_VAULT_REACH_RE = re.compile(r"\bxlii\.vault\b|\bgoogle_oauth\b|\bx_oauth\b|\bxlii\.gdrive\b|\bfrom\s+xlii\s+import\s+[^\n;]*\b(?:vault|gdrive|x_oauth)\b")


def _python_module(binary: str, rest: list[str]) -> str:
    """The module a python interpreter is told to run (``python -m <name>``),
    '' when the invocation is not that (``-c``, a script path)."""
    if not _PYTHON_NAMES.match(binary):
        return ""
    args: list[str] = []
    skip = False
    for t in rest:
        if skip:
            skip = False
            continue
        if t in ("-X", "-W"):
            skip = True                      # a detached value follows
            continue
        if t.startswith("-X") or t.startswith("-W"):
            continue
        if not args and t in _PY_BOOL_SWITCHES:
            continue
        args.append(t)
    return args[1] if len(args) >= 2 and args[0] == "-m" else ""


def _python_read_only_module(binary: str, rest: list[str]) -> bool:
    """``python -m pytest`` (and the other read-only modules) is the bare
    tool's read; ``-c`` or a script path is not."""
    return _python_module(binary, rest) in _PY_READ_ONLY_MODULES


_URI_SCHEME_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*)://")


# The modules that run xlii's command line: the package, and the two files
# that end in ``sys.exit(main())`` (``xlii/cli.py``, ``xlii/__main__.py``).
_XLII_MODULES = frozenset({"xlii", "xlii.cli", "xlii.__main__"})


def _xlii_args(binary: str, rest: list[str]) -> Optional[list[str]]:
    """Arguments after ``xlii`` (or ``python … -m xlii``), or ``None`` if neither.

    Python's own switches are read the way python reads them: one letter
    each, so several may share a word (``-Bu``, ``-Bm xlii``), and a value may
    be joined to its switch (``-mxlii``, ``-Xdev``) or be the next word."""
    if binary == "xlii":
        return list(rest)
    if not _PYTHON_NAMES.match(binary):
        return None
    i = 0
    while i < len(rest):
        word = rest[i]
        if len(word) < 2 or not word.startswith("-"):
            return None                      # a script path, or ``-`` (stdin): not ``-m``
        if word.startswith("--"):
            # a long option; only --check-hash-based-pycs takes a value
            i += 2 if word == "--check-hash-based-pycs" else 1
            continue
        for j in range(1, len(word)):
            ch = word[j]
            if ch == "m":
                joined = word[j + 1:]
                module = joined or (rest[i + 1] if i + 1 < len(rest) else "")
                after = rest[i + 1:] if joined else rest[i + 2:]
                return list(after) if module in _XLII_MODULES else None
            if ch == "c":
                return None                  # an inline script, not a module
            if ch in "XW":
                if not word[j + 1:]:
                    i += 1                   # its value is the next word
                break
        i += 1
    return None


def _xlii_remote_scheme(args: list[str]) -> str:
    """First remote URI scheme (from :func:`xlii.addressing.remote_schemes`) in *args*, or ''.

    When the registry cannot be read, any ``scheme://`` in *args* counts as a
    remote one: the gate cannot tell, so it asks."""
    schemes: Optional[frozenset[str]]
    try:
        from xlii.addressing import remote_schemes

        schemes = remote_schemes()
    except Exception:  # noqa: BLE001 — fail closed on addressing import trouble
        schemes = None
    for token in args:
        for m in _URI_SCHEME_RE.finditer(token):
            scheme = m.group(1).lower()
            if schemes is None or scheme in schemes:
                return scheme
    return ""


def _xlii_class(args: list[str]) -> tuple[str, str]:
    """Derive the shellgate tier of an ``xlii`` invocation from xlii's own
    tables: :mod:`xlii.command_class` (subcommand + flag-raising) and
    :func:`xlii.addressing.remote_schemes` (registered off-box URI providers).

    Never downgrades below ``MODIFIES_PROJECT``: only raises to ``NETWORK``,
    ``MODIFIES_SYSTEM``, or ``IRREVERSIBLE``."""
    cls = MODIFIES_PROJECT
    reason = ""

    scheme = _xlii_remote_scheme(args)
    if scheme:
        cls = NETWORK
        reason = f"xlii remote scheme '{scheme}://'"

    try:
        from xlii import command_class as CC

        verdict = CC.classify(args)
    except Exception:  # noqa: BLE001 — fail closed if command_class cannot load
        return _severity_max(cls, MODIFIES_SYSTEM), "xlii command class unreadable (fail-closed)"

    cmd_tier = MODIFIES_PROJECT
    cmd_reason = ""
    tail = f" ({verdict.why})" if verdict.why else ""
    if verdict.cls == CC.DESTROY:
        cmd_tier = IRREVERSIBLE
        cmd_reason = f"xlii '{verdict.path}' is destroy{tail}"
    elif verdict.cls == CC.MINT:
        cmd_tier = MODIFIES_SYSTEM
        cmd_reason = f"xlii '{verdict.path}' is mint{tail}"
    elif verdict.cls == CC.OWNER:
        cmd_tier = MODIFIES_SYSTEM
        cmd_reason = f"xlii '{verdict.path}' is owner{tail}"
    elif verdict.cls == CC.ASK:
        cmd_tier = NETWORK
        cmd_reason = f"xlii '{verdict.path}' sends off-box{tail}"
    elif verdict.cls in (CC.SPEND_SMALL, CC.SPEND_LARGE):
        cmd_tier = NETWORK
        cmd_reason = f"xlii '{verdict.path}' is {verdict.cls}{tail}"

    if SEVERITY[cmd_tier] > SEVERITY[cls]:
        return cmd_tier, cmd_reason
    if cmd_tier == cls and cmd_reason and not reason:
        return cls, cmd_reason
    return cls, reason

# find's exec-family flags carry a command of their own; the body is classified
# recursively so `find -exec grep …` stays read-only while `find -exec rm …`
# escalates. `-delete` mutates outright.
_FIND_EXEC_FLAGS = {"-exec", "-execdir", "-ok", "-okdir"}
_FIND_WRITE_FLAGS = {"-fprint", "-fprint0", "-fprintf", "-fls"}   # the next argument is a file written

# xargs flag shapes, needed to locate the wrapped command (`xargs -n 5 rm`
# must classify `rm`, not `5`). Unknown flags fail toward mutation.
_XARGS_ARG_FLAGS = {"-a", "-d", "-E", "-e", "-I", "-i", "-L", "-l", "-n", "-P", "-s"}
_XARGS_LONG_ARG_FLAGS = {"--arg-file", "--delimiter", "--eof", "--max-lines",
                         "--max-args", "--max-chars", "--max-procs",
                         "--process-slot-var", "--replace"}
_XARGS_BOOL_FLAGS = {"-0", "-o", "-p", "-r", "-t", "-x",
                     "--exit", "--interactive", "--no-run-if-empty", "--null",
                     "--open-tty", "--show-limits", "--verbose"}

GIT_NETWORK_VERBS = {"push", "pull", "fetch", "clone", "remote", "submodule"}
GIT_READONLY_VERBS = {"status", "log", "diff", "show", "blame", "grep",
                      "ls-files", "branch", "tag", "describe", "rev-parse",
                      "shortlog", "reflog", "remote"}  # bare listing forms

# Output redirection, fd-aware (security-audit-2026-11 S1): `>`, `>>`, `1>`,
# `2>>`, `&>`, `&>>`, `>|`, `<>` and `>&WORD` open a file; `N>&M` / `>&-`
# duplicate or close a descriptor and write nothing. The fd number before an
# operator never changes what is written, so it is not captured.
_REDIRECT_OP_RE = re.compile(r"(&>>|&>|>>|>\||>&|<>|>)\s*(\S*)")
_FD_DUP_RE = re.compile(r"\d*-?")
# Sinks that are not files: a write there changes nothing.
_WRITE_SINKS = frozenset({"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty"})
_HOME_VAR_RE = re.compile(r"^\$(?:HOME|\{HOME\})(?=/|$)")

# Shell grammar words (S1): stripped from the front of a segment so the body
# after them is classified like any other command. `for NAME [in WORDS]` is a
# list of words, never a command; `case WORD in` and a `PATTERN)` lead in.
_KEYWORD_RE = re.compile(r"^\s*(?:if|then|elif|else|fi|do|done|while|until|esac|coproc|\{|\}|!)(?=\s|$)")
_FUNCTION_RE = re.compile(r"^\s*(?:function\s+[^\s(){}]+(?:\s*\(\s*\))?|[A-Za-z_][\w:.-]*\s*\(\s*\))")
_CASE_RE = re.compile(r"^\s*case\s.*?\sin(?=\s|$)")
_CASE_PATTERN_RE = re.compile(r"^\s*\(?[^\s()]+\)(?=\s|$)")
_FOR_RE = re.compile(r"^\s*(?:for|select)(?=\s|$)")

# Interpreter -c/-e bodies can reach the network without invoking curl/wget.
_NETWORK_SCRIPT_RE = re.compile(
    r"\b(urllib|urllib3|requests|httpx|aiohttp|http\.client|socket|ytdlp|ytdlp_intake|hf_intake|yt_dlp)\b",
    re.IGNORECASE,
)
_NETWORK_SUBPROC_RE = re.compile(
    r"\b(subprocess|os\.system|os\.popen)\b.*\b(curl|wget|nc|ncat|netcat|ssh|scp)\b",
    re.IGNORECASE | re.DOTALL,
)


def _find_process_substitution_bodies(cmd: str) -> tuple[list[str], bool]:
    """Process-substitution bodies only (``<(…)`` / ``>(…)``) — kept for
    callers that want just those; the classifier uses the general scanner."""
    return _find_substitution_bodies(cmd, openers=("<(", ">("), backticks=False)


def _find_substitution_bodies(cmd: str, *, openers: tuple = ("<(", ">(", "$("),
                              backticks: bool = True) -> tuple[list[str], bool]:
    """Return the OUTERMOST substitution bodies in *cmd* and whether parsing
    was complete (shellgate-fail-closed G3). Three parenthesised openers —
    ``<(``, ``>(`` (only outside quotes) and ``$(`` (also inside double
    quotes, where the shell still expands it) — plus backtick pairs, with
    one quote/escape tracker. A nested body is not returned separately:
    classify_command recurses and finds it. Unbalanced → ``(…, False)``."""
    bodies: list[str] = []
    i = 0
    n = len(cmd)
    in_single = in_double = escaped = False
    while i < n:
        ch = cmd[i]
        if escaped:
            escaped = False
            i += 1
            continue
        if ch == "\\" and not in_single:
            escaped = True
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            i += 1
            continue
        if backticks and ch == "`" and not in_single:
            j = i + 1
            while j < n and cmd[j] != "`":
                j += 2 if cmd[j] == "\\" else 1
            if j >= n:
                return [], False
            bodies.append(cmd[i + 1:j])
            i = j + 1
            continue
        two = cmd[i:i + 2]
        dollar = two == "$(" and "$(" in openers and not in_single
        proc = two in ("<(", ">(") and two in openers and not (in_single or in_double)
        if dollar or proc:
            start = i + 2
            j = start
            depth = 1
            sub_single = sub_double = sub_backtick = sub_escaped = False
            while j < n:
                c = cmd[j]
                if sub_escaped:
                    sub_escaped = False
                    j += 1
                    continue
                if c == "\\" and not sub_single:
                    sub_escaped = True
                    j += 1
                    continue
                if c == "'" and not sub_double and not sub_backtick:
                    sub_single = not sub_single
                    j += 1
                    continue
                if c == '"' and not sub_single and not sub_backtick:
                    sub_double = not sub_double
                    j += 1
                    continue
                if c == "`" and not sub_single and not sub_double:
                    sub_backtick = not sub_backtick
                    j += 1
                    continue
                if not (sub_single or sub_double or sub_backtick):
                    if c == "(":
                        depth += 1
                    elif c == ")":
                        depth -= 1
                        if depth == 0:
                            break
                j += 1
            if depth != 0:
                return [], False
            bodies.append(cmd[start:j])
            i = j + 1
            continue
        i += 1
    return bodies, True


def _strip_wrapping_group_parens(segment: str) -> str:
    """Strip full-command grouping parens: ( cmd ) -> cmd."""
    s = segment.strip()
    while s.startswith("(") and s.endswith(")"):
        depth = 0
        in_single = in_double = in_backtick = escaped = False
        wraps = True
        for idx, ch in enumerate(s):
            if escaped:
                escaped = False
                continue
            if ch == "\\" and not in_single:
                escaped = True
                continue
            if ch == "'" and not in_double and not in_backtick:
                in_single = not in_single
                continue
            if ch == '"' and not in_single and not in_backtick:
                in_double = not in_double
                continue
            if ch == "`" and not in_single and not in_double:
                in_backtick = not in_backtick
                continue
            if in_single or in_double or in_backtick:
                continue
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and idx != len(s) - 1:
                    wraps = False
                    break
                if depth < 0:
                    wraps = False
                    break
        if not wraps or depth != 0:
            break
        s = s[1:-1].strip()
    return s


def _severity_max(a: str, b: str) -> str:
    return a if SEVERITY[a] >= SEVERITY[b] else b


# G5 — the reason. `classify_command_explained` sets this accumulator for one
# classification; every decision site records (tier, phrase) through `_note`
# and recursion through the helpers records into the same list. Unset (the
# default), `classify_command` stays pure: one ContextVar read per note.
_REASONS: contextvars.ContextVar[Optional[list]] = contextvars.ContextVar("shellgate_reasons", default=None)


def _note(tier: str, phrase: str) -> None:
    reasons = _REASONS.get()
    if reasons is not None:
        reasons.append((tier, phrase))


def _bump(cls: str, tier: str, phrase: str) -> str:
    """`_severity_max` that also records why *tier* was reached."""
    _note(tier, phrase)
    return _severity_max(cls, tier)


def _bump_from(cls: str, tier: str, phrase: str) -> str:
    """For a helper's returned class: recorded only when it says more than read-only."""
    if tier != READ_ONLY:
        _note(tier, phrase)
    return _severity_max(cls, tier)


def _first_word(text: str) -> str:
    for t in text.strip().split():
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", t):
            return Path(t).name or t
    return ""


def _split_segments(cmd: str) -> list[str]:
    """Split shell command into top-level segments without splitting inside quotes."""
    segments: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    i = 0
    n = len(cmd)

    def flush() -> None:
        if buf:
            segments.append("".join(buf))
            buf.clear()

    while i < n:
        ch = cmd[i]

        if escaped:
            buf.append(ch)
            escaped = False
            i += 1
            continue
        if ch == "\\" and not in_single:
            buf.append(ch)
            escaped = True
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            i += 1
            continue

        if not in_single and not in_double:
            if ch in ";\n":
                flush()
                i += 1
                continue
            if ch == "|" and buf and buf[-1] == ">":
                buf.append(ch)              # `>|` is noclobber-override output, not a pipe
                i += 1
                continue
            if ch == "|":
                flush()
                i += 2 if i + 1 < n and cmd[i + 1] == "|" else 1
                continue
            if ch == "&":
                if i + 1 < n and cmd[i + 1] == "&":
                    flush()
                    i += 2
                    continue
                prev = cmd[i - 1] if i > 0 else ""
                nxt = cmd[i + 1] if i + 1 < n else ""
                if prev not in "<>&" and nxt not in ">&":
                    flush()
                    i += 1
                    continue

        buf.append(ch)
        i += 1

    flush()
    return segments


# speak-easy #75: the folder a line's later words run in. Every line starts in
# the desk (the bash tool and /sh run with cwd = the project root), so this is
# None — "the root" — until a `cd`/`pushd`/`popd` on the same line moves it:
# then a Path, or _CWD_UNKNOWN when the line cannot say where (`cd -`, `cd $X`,
# `popd`). A relative path is read against it, so `cd ~ && rm .bashrc` is a
# write outside the desk as `rm ~/.bashrc` is.
_CWD_UNKNOWN = object()
_CWD: contextvars.ContextVar[object] = contextvars.ContextVar("shellgate_cwd", default=None)
_CWD_LINE: contextvars.ContextVar[bool] = contextvars.ContextVar("shellgate_cwd_line", default=False)
_CD_BUILTINS = {"cd", "pushd", "popd"}


def _outside_root(token: str, project_root: Optional[Path]) -> bool:
    """True if a path-looking token points outside the project root.

    Absolute and home paths fail closed when the root is unknown — inbox
    tests and other callers that omit a root must not treat ``rm /etc`` as
    an in-tree edit. ``$HOME``/``${HOME}`` read as ``~``; any other leading
    ``$`` is a path built at run time — not knowable here, so outside
    (security-audit-2026-11 S1). A relative path is read against the folder
    an earlier ``cd`` on the line moved to (speak-easy #75); one the line
    cannot place is outside. It is read against the root as well: a ``cd``
    the shell does not carry (one that fails, or runs in a subshell, a
    pipeline, ``bash -c`` or ``$(…)``) leaves the line where it started, so a
    path outside from there is outside — never looser than without the cd.
    """
    token = _HOME_VAR_RE.sub("~", token)
    if token.startswith("$"):
        return True
    is_absolute_or_home = token.startswith("~") or token.startswith("/")
    base = _CWD.get()
    if not is_absolute_or_home and base is not None:
        if base is _CWD_UNKNOWN or project_root is None:
            return True
        try:
            root = project_root.expanduser().resolve()
            p = (Path(base) / token).expanduser().resolve()
        except (OSError, RuntimeError):
            return True
        if not (p == root or root in p.parents):
            return True
        # inside from the cd's folder: read from the line's start as well (below)
    if project_root is None:
        return is_absolute_or_home
    try:
        root = project_root.expanduser().resolve()
        p = (
            Path(token).expanduser().resolve()
            if is_absolute_or_home
            else (root / token).expanduser().resolve()
        )
    except (OSError, RuntimeError):
        return True
    return not (p == root or root in p.parents)


def _cd_move(segment: str, project_root: Optional[Path]) -> None:
    """Move the line's folder (:data:`_CWD`) when *segment* is a `cd`,
    `pushd` or `popd` (speak-easy #75). A target the line cannot place —
    `cd -`, a `$VAR` other than `$HOME`, `popd`, a `~user` — is unknown, and
    every relative path after it is outside."""
    try:
        tokens = shlex.split(_strip_shell_keywords(segment))
    except ValueError:
        return
    while tokens and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0]):
        tokens.pop(0)
    if tokens and tokens[0] in ("builtin", "command"):
        tokens.pop(0)
    if not tokens or tokens[0] not in _CD_BUILTINS:
        return
    verb, args = tokens[0], [t for t in tokens[1:] if t not in ("-L", "-P", "-e", "-@", "--")]
    if verb == "popd" or (verb == "pushd" and (not args or args[0].startswith(("+", "-")))):
        _CWD.set(_CWD_UNKNOWN)
        return
    target = _HOME_VAR_RE.sub("~", args[0]) if args else "~"
    if target == "-" or target.startswith("$") or (target.startswith("~") and not target.startswith(("~/",)) and target != "~"):
        _CWD.set(_CWD_UNKNOWN)
        return
    base = _CWD.get()
    if target.startswith(("/", "~")):
        new = Path(target).expanduser()
    elif base is _CWD_UNKNOWN:
        return
    elif project_root is None:
        if base is not None:                          # already moved, root unknown: stays outside
            _CWD.set(_CWD_UNKNOWN)
        return
    else:
        new = Path(base if base is not None else project_root) / target
    if project_root is None:
        _CWD.set(_CWD_UNKNOWN)
        return
    try:
        _CWD.set(new.resolve())
    except (OSError, RuntimeError):
        _CWD.set(_CWD_UNKNOWN)


def _sed_in_place(rest: list[str]) -> bool:
    """True if a sed invocation edits files in place (a mutation).

    GNU sed's -i takes an OPTIONAL backup suffix glued to the flag, so -i,
    -i.bak and -iBACKUP are all in-place — including -in (suffix 'n'), which an
    earlier `not startswith('-in')` guard wrongly let through as read-only. The
    long form is --in-place[=SUFFIX]. Read-only flags (-n/-e/-E/-r/-s/-z) do not
    start with -i, so a simple prefix test is both correct and safe.
    """
    return any(t.startswith("-i") or t.startswith("--in-place") for t in rest)


def _find_class(rest: list[str], project_root: Optional[Path]) -> str:
    """Classify a `find` invocation: `-delete` mutates; each exec-family body
    is a command in its own right and classifies recursively. The files
    `-delete` and a writing body's `{}` reach are under find's start paths:
    a start path outside the root makes them writes outside it (#75)."""
    cls = MODIFIES_PROJECT if "-delete" in rest else READ_ONLY
    starts: list[str] = []
    k = 0
    while k < len(rest) and (rest[k] in ("-H", "-L", "-P") or rest[k].startswith("-O")
                             or rest[k] == "-D"):
        k += 2 if rest[k] == "-D" else 1
    for t in rest[k:]:
        if t.startswith(("-", "(", "!", ")")):
            break
        starts.append(t)
    start_out = next((s for s in (starts or ["."]) if _outside_root(s, project_root)), None)
    if start_out is not None and "-delete" in rest:
        _note(MODIFIES_SYSTEM, f"find -delete under a start path outside root: {start_out}")
        cls = MODIFIES_SYSTEM
    i = 0
    while i < len(rest):
        if rest[i] in _FIND_WRITE_FLAGS and i + 1 < len(rest):
            cls = _severity_max(cls, _write_class(rest[i + 1], project_root, f"find {rest[i]}"))
        if rest[i] in _FIND_EXEC_FLAGS:
            j = i + 1
            body: list[str] = []
            placeholder = False
            while j < len(rest) and rest[j] not in (";", "+"):
                if rest[j] == "{}":
                    placeholder = True
                else:
                    body.append(rest[j])
                j += 1
            if body:
                inner = _classify_segment(shlex.join(body), project_root)
                cls = _severity_max(cls, inner)
                if placeholder and start_out is not None and SEVERITY[inner] >= SEVERITY[MODIFIES_PROJECT]:
                    _note(MODIFIES_SYSTEM, f"find {rest[i]} writes under a start path outside root: {start_out}")
                    cls = _severity_max(cls, MODIFIES_SYSTEM)
            i = j
        i += 1
    return cls


def _xargs_class(rest: list[str], project_root: Optional[Path]) -> str:
    """Classify an `xargs` invocation by the command it wraps. Flags are walked
    so arg-taking ones don't shift the command start; an unrecognized flag means
    the command can't be located reliably — fail toward mutation."""
    i, n = 0, len(rest)
    while i < n:
        t = rest[i]
        if t == "--":
            i += 1
            break
        if not t.startswith("-"):
            break
        if t in _XARGS_ARG_FLAGS or t in _XARGS_LONG_ARG_FLAGS:
            i += 2
            continue
        if t in _XARGS_BOOL_FLAGS or (t.startswith("--") and "=" in t):
            i += 1
            continue
        if not t.startswith("--") and len(t) > 2 and t[:2] in _XARGS_ARG_FLAGS:
            i += 1  # glued short form: -n5, -I{}
            continue
        return MODIFIES_PROJECT
    body = [t for t in rest[i:] if t != "{}"]
    if not body:
        return READ_ONLY  # no wrapped command → xargs defaults to echo
    return _classify_segment(shlex.join(body), project_root)


# env(1) flags that take a following argument.
_ENV_ARG_FLAGS = {"-u", "--unset", "-C", "--chdir"}
_ENV_BOOL_FLAGS = {"-i", "--ignore-environment", "-0", "--null", "-v", "--debug",
                   "--list-signal-handling"}
# timeout(1) / nice(1) / command(1) arg-taking flags.
_TIMEOUT_ARG_FLAGS = {"-k", "--kill-after", "-s", "--signal"}
_TIMEOUT_BOOL_FLAGS = {"-v", "--verbose", "--preserve-status", "--foreground"}
_NICE_ARG_FLAGS = {"-n", "--adjustment"}
_COMMAND_BOOL_FLAGS = {"-p", "-v", "-V"}


# Wrappers on the generic path: the flags that take a value, so the value is
# never read as the wrapped command (`ionice -c 3 sudo id` wraps sudo).
_WRAPPER_ARG_FLAGS = {
    "ionice": {"-c", "--class", "-n", "--classdata", "-p", "--pid", "-P", "--pgid", "-u", "--uid"},
    "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"},
    "time": {"-f", "--format", "-o", "--output"},
    "exec": {"-a"},
}
_WRAPPER_BOOL_FLAGS = {
    "ionice": {"-t", "--ignore"},
    "time": {"-p", "-v", "--verbose", "-a", "--append", "-q", "--quiet", "--portability"},
    "exec": {"-c", "-l"},
}


def _mask_quoted(segment: str) -> str:
    """*segment* with every quoted or backslash-escaped character blanked
    (same length), so an operator scan sees only what the shell parses. A
    ``$'…'`` quote (backslash escapes inside single quotes) is not modelled:
    the segment comes back unmasked, which only over-reads (fail-closed)."""
    if "$'" in segment:
        return segment
    out: list[str] = []
    in_single = in_double = escaped = False
    for ch in segment:
        if escaped:
            out.append("_")
            escaped = False
        elif ch == "\\" and not in_single:
            out.append("_")
            escaped = True
        elif ch == "'" and not in_double:
            in_single = not in_single
            out.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            out.append(ch)
        else:
            out.append("_" if in_single or in_double else ch)
    return "".join(out)


# The pre-S1 scan, kept as a backstop on the raw text: a `>` inside quotes is
# not a redirection of this command, but an unknown program may hand that
# string to a shell (`watch 'echo x > /etc/x'`) — it keeps the class it had.
_RAW_REDIRECT_RE = re.compile(r"(?:&>|(?<![\d&<>])>{1,2})\s*(\S+)")


def _redirect_targets(segment: str) -> list[str]:
    """The files a segment's redirections open for writing, quotes removed —
    fd duplications (`2>&1`, `>&-`) and the no-op sinks (`/dev/null`) are not
    files. Operators are found outside quotes (fd-aware: `1>`, `2>>`, `&>>`,
    `>|`); the raw backstop adds the targets the pre-S1 scan saw."""
    out: list[str] = []
    for m in _REDIRECT_OP_RE.finditer(_mask_quoted(segment)):
        op = m.group(1)
        target = segment[m.start(2):m.end(2)].replace('"', "").replace("'", "")
        if not target or (op == ">&" and _FD_DUP_RE.fullmatch(target)) or target in _WRITE_SINKS:
            continue
        out.append(target)
    for m in _RAW_REDIRECT_RE.finditer(segment):
        target = m.group(1)
        if target in _WRITE_SINKS or re.fullmatch(r"&\d*-?", target) or target in out:
            continue
        out.append(target)
    return out


def _write_class(target: str, project_root: Optional[Path], what: str) -> str:
    """The class of writing *target*: a sink reads, an in-project file is
    project mutation, a path outside the project (or one built at run time) is
    system-level — the plain `>` rule, for every tool that writes a file."""
    if target in _WRITE_SINKS:
        return READ_ONLY
    if _outside_root(target, project_root):
        _note(MODIFIES_SYSTEM, f"{what} target outside root: {target}")
        return MODIFIES_SYSTEM
    _note(MODIFIES_PROJECT, f"{what} writes a file")
    return MODIFIES_PROJECT


def _redirect_class(segment: str, project_root: Optional[Path]) -> str:
    cls = READ_ONLY
    for target in _redirect_targets(segment):
        cls = _severity_max(cls, _write_class(target, project_root, "redirect"))
    return cls


def _strip_shell_keywords(segment: str) -> str:
    """The command a segment runs once grammar words are peeled: `then sudo
    id` runs sudo, `{ curl x` runs curl, `(cd x` runs cd. A `for` header runs
    nothing ('' — its words are substitution-scanned by classify_command)."""
    s = segment
    while True:
        s = _strip_wrapping_group_parens(s)
        if s.startswith("(") and not s.startswith("(("):
            s = s[1:]                                # `(cd x; ls)` splits into `(cd x` and `ls)`
            continue
        if s.endswith(")") and not s.endswith("))") and s.count(")") > s.count("("):
            s = s[:-1].rstrip()
            continue
        m = _KEYWORD_RE.match(s) or _FUNCTION_RE.match(s) or _CASE_RE.match(s) or _CASE_PATTERN_RE.match(s)
        if m:
            s = s[m.end():]
            continue
        if _FOR_RE.match(s):
            return ""
        return s.strip()


def _skip_flags(rest: list[str], *, arg_flags: set[str], bool_flags: set[str],
                eq_prefixes: tuple[str, ...] = (), numeric: bool = False) -> tuple[list[str] | None, bool]:
    """Walk leading flags. Returns (remaining, ok). ok is False when an
    unrecognized flag means we cannot locate the wrapped command. A short
    arg flag may carry its value glued (`nice -n5`, `timeout -s9`); *numeric*
    accepts nice's old `-5` form."""
    i, n = 0, len(rest)
    while i < n:
        t = rest[i]
        if t == "--":
            return rest[i + 1:], True
        if not t.startswith("-") or t == "-":
            return rest[i:], True
        if t in bool_flags:
            i += 1
            continue
        if t in arg_flags:
            i += 2
            continue
        if not t.startswith("--") and len(t) > 2 and t[:2] in arg_flags:
            i += 1
            continue
        if numeric and re.fullmatch(r"-\d+", t):
            i += 1
            continue
        if any(t.startswith(p) and "=" in t for p in eq_prefixes):
            i += 1
            continue
        return None, False
    return rest[i:], True


def _env_class(rest: list[str], project_root: Optional[Path]) -> str:
    """Classify `env [opts] [NAME=VAL...] [command]`. `-S` is opaque — fail closed."""
    assignments: list[str] = []
    i, n = 0, len(rest)
    while i < n:
        t = rest[i]
        if t in ("--", "-"):
            i += 1
            break
        if t.startswith("-S") or t.startswith("--split-string"):
            return MODIFIES_PROJECT
        if t in _ENV_BOOL_FLAGS:
            i += 1
            continue
        if t in _ENV_ARG_FLAGS:
            i += 2
            continue
        if t.startswith("--unset=") or t.startswith("--chdir=") or t.startswith("--block-signal=") \
                or t.startswith("--default-signal=") or t.startswith("--ignore-signal="):
            i += 1
            continue
        if t.startswith("-") and not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", t):
            return MODIFIES_PROJECT
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", t):
            assignments.append(t)
            i += 1
            continue
        break
    cls = _assignment_class(assignments, project_root)
    body = rest[i:]
    if not body:
        return cls
    return _severity_max(cls, _classify_segment(shlex.join(body), project_root))


def _wrapper_class(binary: str, rest: list[str], project_root: Optional[Path]) -> str:
    """Peel one wrapper and classify the inner command."""
    if binary == "env":
        return _env_class(rest, project_root)
    if binary == "busybox":
        if not rest:
            return READ_ONLY
        return _classify_segment(shlex.join(rest), project_root)
    if binary == "timeout":
        remaining, ok = _skip_flags(
            rest, arg_flags=_TIMEOUT_ARG_FLAGS, bool_flags=_TIMEOUT_BOOL_FLAGS,
            eq_prefixes=("--kill-after=", "--signal="),
        )
        if not ok or remaining is None:
            return MODIFIES_PROJECT
        # next token is DURATION
        if remaining:
            remaining = remaining[1:]
        if not remaining:
            return READ_ONLY
        return _classify_segment(shlex.join(remaining), project_root)
    if binary == "nice":
        remaining, ok = _skip_flags(
            rest, arg_flags=_NICE_ARG_FLAGS, bool_flags=set(),
            eq_prefixes=("--adjustment=",), numeric=True,
        )
        if not ok or remaining is None:
            return MODIFIES_PROJECT
        if not remaining:
            return READ_ONLY
        return _classify_segment(shlex.join(remaining), project_root)
    if binary == "command":
        remaining, ok = _skip_flags(
            rest, arg_flags=set(), bool_flags=_COMMAND_BOOL_FLAGS,
        )
        if not ok or remaining is None:
            return MODIFIES_PROJECT
        if not remaining:
            return READ_ONLY
        return _classify_segment(shlex.join(remaining), project_root)
    # exec / nohup / time / stdbuf / ionice / catchsegv / eatmydata:
    # skip leading flags, classify the rest. Unknown flags fail toward mutation.
    remaining, ok = _skip_flags(
        rest, arg_flags=_WRAPPER_ARG_FLAGS.get(binary, set()),
        bool_flags=_WRAPPER_BOOL_FLAGS.get(binary, set()), eq_prefixes=("--",),
    )
    if not ok or remaining is None:
        # stdbuf/ionice take required options before the command (`stdbuf -oL cmd`).
        # Treat a leading-flag token as skippable only when a later non-flag exists.
        i = 0
        while i < len(rest) and rest[i].startswith("-") and rest[i] != "--":
            i += 1
        if i < len(rest) and rest[i] == "--":
            i += 1
        remaining = rest[i:]
        if not remaining:
            return MODIFIES_PROJECT
    if not remaining:
        return READ_ONLY
    return _classify_segment(shlex.join(remaining), project_root)


def _interpreter_script_body(binary: str, rest: list[str]) -> Optional[str]:
    """Return the `-c`/`-e` script body for an interpreter invocation, if any."""
    flags = _INTERPRETER_SCRIPT_FLAGS.get(binary, {"-c", "-e"})
    i = 0
    while i < len(rest):
        t = rest[i]
        if t in flags and i + 1 < len(rest):
            return rest[i + 1]
        i += 1
    return None


def _script_uses_network(script: str) -> bool:
    """True when an inline interpreter script performs network I/O."""
    if _NETWORK_SCRIPT_RE.search(script):
        return True
    return bool(_NETWORK_SUBPROC_RE.search(script))


def _irreversible_check(binary: str, rest: list[str], segment: str,
                        project_root: Optional[Path]) -> bool:
    """True if this simple command is an irreversible operation.

    Corpus adapted from JakeSelby/agent-harness grade-bash.py (MIT) — see the
    module header. Runs inside _classify_segment, so wrapper/interpreter/ssh
    recursion covers wrapped forms for free."""
    verbs = [t for t in rest if not t.startswith("-")]
    verb = verbs[0] if verbs else ""

    # Disk/data destroyers — irreversible on sight.
    if binary in _IRREVERSIBLE_BINARIES:
        return True

    # rm -rf reaching outside the project root (or at a root-ish path).
    if binary == "rm":
        has_r = any("r" in t for t in rest if t.startswith("-") and not t.startswith("--")) \
            or "--recursive" in rest
        has_f = any("f" in t for t in rest if t.startswith("-") and not t.startswith("--")) \
            or "--force" in rest
        targets = [t for t in rest if not t.startswith("-")]
        if has_r and has_f and any(_outside_root(t, project_root) for t in targets):
            return True

    # git destructive subcommands.
    if binary == "git":
        if verb in _GIT_IRREVERSIBLE_ALWAYS:
            return True
        flags = _GIT_IRREVERSIBLE.get(verb)
        if flags is not None:
            if not flags:
                return True
            if any(f in rest for f in flags):
                return True

    # infra destroy verbs. Cloud CLIs are `tool <service> <action>` (aws s3 rm),
    # so check the first few non-flag verbs, not just position 0.
    if binary in _DESTROY_VERBS:
        wanted = _DESTROY_VERBS[binary]
        for v in verbs[:3]:
            if any(v == w or (w.endswith("-") and v.startswith(w)) or v == w.rstrip("-")
                   for w in wanted):
                return True

    # publish/release.
    if binary in _PUBLISH and verb in _PUBLISH[binary]:
        return True

    # SQL clients running a destructive statement (inline -c/-e or the segment).
    if binary in _SQL_CLIENTS and _SQL_IRREVERSIBLE_RE.search(segment):
        return True

    return False


# --------------------------------------------------------------------------- #
# S1 (proposals/security-audit-2026-11.md): read-only tools with a flag that
# executes or writes. The executed command is classified where it can be
# seen (as find -exec / xargs are); a write goes through `_write_class`.
# --------------------------------------------------------------------------- #

# An env assignment whose value is a command the program runs (LESSOPEN's
# `|cmd %s`), or names code it loads. PAGER-likes are classified by value
# only — `GIT_PAGER=cat git log` is the common, harmless idiom.
_ENV_COMMAND_VARS = {"LESSOPEN", "LESSCLOSE", "GIT_EXTERNAL_DIFF"}
_ENV_PAGER_VARS = {"PAGER", "GIT_PAGER", "MANPAGER"}
_ENV_LOADER_VARS = {"LD_PRELOAD", "LD_AUDIT", "BASH_ENV", "RIPGREP_CONFIG_PATH",
                    "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT"}


def _assignment_class(assignments: list[str], project_root: Optional[Path]) -> str:
    cls = READ_ONLY
    for a in assignments:
        name, value = a.split("=", 1)
        if name in _ENV_COMMAND_VARS or name in _ENV_PAGER_VARS:
            if name in _ENV_COMMAND_VARS:
                cls = _bump(cls, MODIFIES_PROJECT, f"env {name}= runs a command")
            body = value.lstrip("|-").replace("%s", "").strip()
            if body:
                cls = _bump_from(cls, classify_command(body, project_root), f"env {name}= body")
        elif name in _ENV_LOADER_VARS:
            cls = _bump(cls, MODIFIES_PROJECT, f"env {name}= loads code")
    return cls


def _flag_value(rest: list[str], i: int, short: str, long: str = "",
                value_letters: str = "") -> tuple[Optional[str], int]:
    """``(value, tokens consumed)`` when ``rest[i]`` sets *short* (``-o F``,
    ``-oF``, or inside a cluster ``-uo F``) or *long* (``--output F``,
    ``--output=F``); ``(None, 1)`` otherwise. In a cluster, a letter in
    *value_letters* takes the rest as its own value, so the scan stops there."""
    t = rest[i]
    nxt = rest[i + 1] if i + 1 < len(rest) else ""
    if long and t == long:
        return nxt, 2
    if long and t.startswith(long + "="):
        return t.split("=", 1)[1], 1
    if t.startswith("-") and not t.startswith("--"):
        for k, ch in enumerate(t[1:], 1):
            if ch == short:
                return (t[k + 1:], 1) if t[k + 1:] else (nxt, 2)
            if ch in value_letters:
                break
    return None, 1


def _sed_scripts(rest: list[str]) -> tuple[list[str], bool]:
    """``(scripts, unseen)``: the -e/--expression bodies, else the first
    operand; *unseen* when -f names a script file we cannot read."""
    scripts, unseen, _files = _sed_parse(rest)
    return scripts, unseen


def _sed_files(rest: list[str]) -> list[str]:
    """The files a sed invocation reads — and with -i rewrites in place."""
    return _sed_parse(rest)[2]


def _sed_parse(rest: list[str]) -> tuple[list[str], bool, list[str]]:
    """``(scripts, unseen, files)``: the script bodies (as
    :func:`_sed_scripts`), and the file operands — every operand but the first
    when no -e/-f gave the script."""
    scripts: list[str] = []
    operands: list[str] = []
    unseen = False
    i = 0
    while i < len(rest):
        t = rest[i]
        if t == "--":
            operands += rest[i + 1:]
            break
        if t.startswith("--expression"):
            v, used = _flag_value(rest, i, "", "--expression")
            scripts.append(v or "")
            i += used
            continue
        if t.startswith("--file"):
            unseen = True
            i += 2 if t == "--file" else 1
            continue
        if t.startswith("-") and not t.startswith("--") and len(t) > 1:
            used = 1
            for k, ch in enumerate(t[1:], 1):
                if ch in "ef":
                    if not t[k + 1:]:
                        used = 2
                    v = t[k + 1:] or (rest[i + 1] if i + 1 < len(rest) else "")
                    if ch == "e":
                        scripts.append(v)
                    else:
                        unseen = True
                    break
                if ch in "il":                       # -i[SUFFIX] · -l N
                    used = 2 if ch == "l" and not t[k + 1:] else 1
                    break
            i += used
            continue
        if not t.startswith("-"):
            operands.append(t)
        i += 1
    files = list(operands)
    if not scripts and not unseen and operands:
        scripts.append(operands[0])
        files = operands[1:]
    return scripts, unseen, files


def _sed_actions(script: str) -> list[tuple[str, str]]:
    """The ``("exec", cmd)`` / ``("write", file)`` actions in a sed script:
    the `e` command and the `s///e` flag execute, `w`/`W` and `s///w` write.
    A small GNU sed walker — addresses, `s`/`y` bodies and labels skipped."""
    acts: list[tuple[str, str]] = []
    i, n = 0, len(script)

    def to_eol(j: int) -> tuple[str, int]:
        end = script.find("\n", j)
        end = n if end < 0 else end
        return script[j:end].strip(), end

    def part(j: int, delim: str) -> int:              # index just past the closing delim
        while j < n and script[j] != delim:
            j += 2 if script[j] == "\\" else 1
        return j + 1

    while i < n:
        while i < n and script[i] in " \t\n;{}!":
            i += 1
        while i < n:                                  # address(es): 1 · $ · 1~2 · /re/I · \%re% · ,+3
            c = script[i]
            if c.isdigit() or c in "$+~,":
                i += 1
            elif c == "/" or (c == "\\" and i + 1 < n):
                i = part(i + 1, "/") if c == "/" else part(i + 2, script[i + 1])
                while i < n and script[i] in "IM":
                    i += 1
            else:
                break
        while i < n and script[i] in " \t!":
            i += 1
        if i >= n:
            break
        cmd = script[i]
        i += 1
        if cmd == "s" and i < n:
            delim = script[i]
            i = part(part(i + 1, delim), delim)
            j = i
            while j < n and script[j] not in ";\n}":
                if script[j] == "w":
                    target, i = to_eol(j + 1)
                    acts.append(("write", target))
                    break
                if script[j] == "e":
                    acts.append(("exec", ""))
                j += 1
            else:
                i = j
        elif cmd == "y" and i < n:
            delim = script[i]
            i = part(part(i + 1, delim), delim)
        elif cmd in "ewW":
            arg, i = to_eol(i)
            acts.append(("exec" if cmd == "e" else "write", arg))
        elif cmd in "rRaic#":
            _, i = to_eol(i)
        elif cmd in "btT:v":
            while i < n and script[i] not in ";\n":
                i += 1
    return acts


def _sed_class(rest: list[str], project_root: Optional[Path]) -> Optional[str]:
    if "--sandbox" in rest:                           # sed itself refuses e/w/r
        return None
    scripts, unseen = _sed_scripts(rest)
    cls: Optional[str] = MODIFIES_PROJECT if unseen else None
    for script in scripts:
        for kind, arg in _sed_actions(script):
            if kind == "write":
                cls = _severity_max(cls or READ_ONLY, _write_class(arg, project_root, "sed w") if arg else MODIFIES_PROJECT)
            else:                                     # `e` with no command runs the pattern space
                cls = _severity_max(cls or MODIFIES_PROJECT,
                                    _severity_max(MODIFIES_PROJECT, classify_command(arg, project_root)) if arg else MODIFIES_PROJECT)
    return cls


# fd's short flags that take a value (so `-tx` is type executable, not -x).
_FD_VALUE_LETTERS = "dtecEjSoC"
_FD_PLACEHOLDER_RE = re.compile(r"^\{[/.]*\}$")


def _fd_class(rest: list[str], project_root: Optional[Path]) -> Optional[str]:
    """`fd -x/-X/--exec/--exec-batch CMD…`: the command runs per match."""
    cls: Optional[str] = None
    i = 0
    while i < len(rest):
        t = rest[i]
        glued: Optional[str] = None
        if t in ("--exec", "--exec-batch"):
            glued = ""
        elif t.startswith("--exec=") or t.startswith("--exec-batch="):
            glued = t.split("=", 1)[1]
        elif t.startswith("-") and not t.startswith("--"):
            for k, ch in enumerate(t[1:], 1):
                if ch in "xX":
                    glued = t[k + 1:]
                    break
                if ch in _FD_VALUE_LETTERS:
                    break
        if glued is None:
            i += 1
            continue
        j = i + 1
        body = [glued] if glued else []
        while j < len(rest) and rest[j] != ";":
            body.append(rest[j])
            j += 1
        body = [b for b in body if not _FD_PLACEHOLDER_RE.match(b)]
        inner = _classify_segment(shlex.join(body), project_root) if body else MODIFIES_PROJECT
        cls = _severity_max(cls or READ_ONLY, inner)
        i = j + 1
    return cls


def _git_flag_class(rest: list[str], project_root: Optional[Path]) -> Optional[str]:
    """`git diff/log/show --output=F` writes F; `git grep -O[CMD]` opens the
    matches in a pager — CMD when given, else whatever git is configured with
    (`git diff -O<orderfile>` only reads)."""
    cls: Optional[str] = None
    verb, _ = _git_verb(rest)
    for i, t in enumerate(rest):
        if t == "--output" or t.startswith("--output="):
            target = t.split("=", 1)[1] if "=" in t else (rest[i + 1] if i + 1 < len(rest) else "")
            cls = _severity_max(cls or READ_ONLY, _write_class(target, project_root, "git --output"))
        elif verb == "grep" and (t.startswith("-O") or t.startswith("--open-files-in-pager")):
            body = t[2:] if t.startswith("-O") else t.partition("=")[2]
            inner = classify_command(body, project_root) if body else READ_ONLY
            cls = _severity_max(cls or READ_ONLY, _severity_max(MODIFIES_PROJECT, inner))
    return cls


def _tool_flag_class(binary: str, rest: list[str], project_root: Optional[Path]) -> Optional[str]:
    """The class a read-only tool's executing or writing flag earns, or None."""
    if binary == "sed":
        return _sed_class(rest, project_root)
    if binary in ("fd", "fdfind"):
        return _fd_class(rest, project_root)
    if binary == "git":
        return _git_flag_class(rest, project_root)
    cls: Optional[str] = None
    if binary == "rg":
        for i, t in enumerate(rest):
            if t == "--pre" or t.startswith("--pre="):
                body = t.split("=", 1)[1] if "=" in t else (rest[i + 1] if i + 1 < len(rest) else "")
                cls = _severity_max(cls or READ_ONLY, classify_command(body, project_root) if body else MODIFIES_PROJECT)
        return cls
    if binary == "sort":
        i = 0
        while i < len(rest):
            if rest[i].startswith("--compress-program"):
                prog, used = _flag_value(rest, i, "", "--compress-program")
                cls = _severity_max(cls or READ_ONLY, classify_command(prog, project_root) if prog else MODIFIES_PROJECT)
                i += used
                continue
            target, used = _flag_value(rest, i, "o", "--output", value_letters="ktST")
            if target is not None:
                cls = _severity_max(cls or READ_ONLY, _write_class(target, project_root, "sort -o"))
            i += used
        return cls
    if binary in ("uniq", "xxd"):
        # `uniq IN OUT` / `xxd [-r] IN OUT`: a second operand is a file written
        value_flags = ({"-f", "-s", "-w", "--skip-fields", "--skip-chars", "--check-chars"} if binary == "uniq"
                       else {"-c", "-cols", "-g", "-groupsize", "-l", "-len", "-o", "-offset",
                             "-s", "-seek", "-n", "-name"})
        operands: list[str] = []
        i = 0
        while i < len(rest):
            t = rest[i]
            if t in value_flags:
                i += 2
                continue
            if not t.startswith("-") or t == "-":
                operands.append(t)
            i += 1
        if len(operands) >= 2 and operands[1] != "-":
            cls = _write_class(operands[1], project_root, f"{binary} output")
        return cls
    if binary == "yq":
        for t in rest:
            if t in ("-i", "--inplace", "-s", "--split-exp") or t.startswith(("--inplace=", "--split-exp=")):
                cls = _bump(cls or READ_ONLY, MODIFIES_PROJECT, f"yq {t.split('=', 1)[0]} writes files")
            elif t.startswith("-") and not t.startswith("--"):
                for ch in t[1:]:
                    if ch in "is":
                        cls = _bump(cls or READ_ONLY, MODIFIES_PROJECT, f"yq -{ch} writes files")
                        break
                    if ch in "opI":
                        break
        return cls
    return None


# --------------------------------------------------------------------------- #
# speak-easy #75: the files a tool writes where it is pointed. Each one goes
# through `_write_class` (the plain `>` rule): inside the root it is project
# mutation, outside it (or built at run time) it is system-level, which asks
# the owner as `rm` there does. A tool's own flags are walked so the paths it
# WRITES are found, not the ones it only reads.
# --------------------------------------------------------------------------- #

# The plain file tools whose every operand is a path they change.
_OPERAND_WRITERS = {"rm", "mv", "cp", "chmod", "chown", "chgrp", "ln", "shred", "truncate", "tee",
                    "install", "touch", "mkdir", "rmdir", "rename"}
# A long flag whose `=VALUE` is a folder or file the tool writes into.
_WRITE_DIR_LONG = ("--target-directory=", "--directory=", "--output=")


def _written(paths: list[str], project_root: Optional[Path], what: str, *, sinks: bool = False) -> Optional[str]:
    """The class of writing *paths*, as `_write_class` grades it; a path
    inside the root adds no reason of its own (the tool's own reason, such
    as ``sed in-place``, stays the one shown). *sinks*: `/dev/null` and its
    kind are no file (for a tool that only writes into them, as `tee`)."""
    cls: Optional[str] = None
    for p in paths:
        if not p or p == "-" or (sinks and p in _WRITE_SINKS):
            continue
        if _outside_root(p, project_root):
            _note(MODIFIES_SYSTEM, f"{what} target outside root: {p}")
            cls = MODIFIES_SYSTEM
        else:
            cls = _severity_max(cls or READ_ONLY, MODIFIES_PROJECT)
    return cls


def _interp_inplace_files(binary: str, rest: list[str]) -> Optional[list[str]]:
    """The files `perl -i` / `ruby -i` rewrite in place, or None when the
    call is not an in-place edit. A cluster's `i` takes the rest of it as the
    backup suffix; `e`/`E` carry the script (the next word when bare); with
    no `-e` the first operand is the script file, read, not written."""
    attached = "IMmxdDCF" if binary == "perl" else "IrCEFWxKT"
    takes_next = "eE" if binary == "perl" else "eIrCE"
    inplace = False
    script_given = False
    operands: list[str] = []
    i = 0
    while i < len(rest):
        t = rest[i]
        if t == "--":
            operands += rest[i + 1:]
            break
        if t.startswith("--") or not t.startswith("-") or t == "-":
            if not t.startswith("--"):
                operands.append(t)
            i += 1
            continue
        used = 1
        k = 1
        while k < len(t):
            ch = t[k]
            if ch == "i":
                inplace = True
                break
            if ch in takes_next:
                script_given = script_given or ch in "eE"
                if k + 1 == len(t):
                    used = 2
                break
            if ch in attached:
                break
            if ch in "l0":
                k += 1
                while k < len(t) and t[k] in "0123456789abcdefxABCDEF":
                    k += 1
                continue
            k += 1
        i += used
    if not inplace:
        return None
    return operands if script_given else operands[1:]


def _awk_inplace_files(rest: list[str]) -> Optional[list[str]]:
    """The files gawk's `inplace` extension rewrites (`-i inplace`,
    `-iinplace`, `--include=inplace`, `inplace.awk`), or None."""
    value_short = {"-f", "-v", "-F", "-i", "-l", "-E", "-W"}
    value_long = {"--file", "--assign", "--field-separator", "--include", "--load", "--exec"}
    inplace = False
    program_file = False
    operands: list[str] = []
    i = 0
    while i < len(rest):
        t = rest[i]
        if t == "--":
            operands += rest[i + 1:]
            break
        name, _, glued = t.partition("=") if t.startswith("--") else (t[:2], "", t[2:])
        if t.startswith("-") and t != "-" and (name in value_short or name in value_long):
            value = glued if glued else (rest[i + 1] if i + 1 < len(rest) else "")
            if name in ("-i", "--include") and value in ("inplace", "inplace.awk"):
                inplace = True
            if name in ("-f", "--file", "-E", "--exec"):
                program_file = True
            i += 1 if glued else 2
            continue
        if t.startswith("-") and t != "-":
            i += 1
            continue
        operands.append(t)
        i += 1
    if not inplace:
        return None
    files = operands if program_file else operands[1:]
    return [f for f in files if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", f)]


def _value_operands(rest: list[str], takes_value: set[str]) -> tuple[list[str], dict[str, list[str]]]:
    """``(operands, values)``: the non-flag words, and each value-taking
    flag's values (`-o X`, `-oX`, `--output=X`, `--output X`)."""
    operands: list[str] = []
    values: dict[str, list[str]] = {}
    i = 0
    while i < len(rest):
        t = rest[i]
        if t == "--":
            operands += rest[i + 1:]
            break
        if t.startswith("--") and "=" in t:
            name, _, v = t.partition("=")
            values.setdefault(name, []).append(v)
            i += 1
            continue
        if t in takes_value:
            values.setdefault(t, []).append(rest[i + 1] if i + 1 < len(rest) else "")
            i += 2
            continue
        if t.startswith("-") and not t.startswith("--") and len(t) > 2 and t[:2] in takes_value:
            values.setdefault(t[:2], []).append(t[2:])
            i += 1
            continue
        if not t.startswith("-") or t == "-":
            operands.append(t)
        i += 1
    return operands, values


def _tar_writes(rest: list[str]) -> list[str]:
    """Where tar writes: the folder it extracts into (`-C`, `--directory`),
    and the archive it creates or adds to (`-f` with c/r/u/A)."""
    out: list[str] = []
    creating = any(t in ("--create", "--append", "--update", "--concatenate") for t in rest)
    archive = ""
    i = 0
    first = True
    while i < len(rest):
        t = rest[i]
        if t.startswith("--"):
            name, eq, v = t.partition("=")
            if name in ("--directory", "--file"):
                v = v if eq else (rest[i + 1] if i + 1 < len(rest) else "")
                if name == "--directory":
                    out.append(v)
                else:
                    archive = v
                i += 1 if eq else 2
                continue
            if name in ("--absolute-names",):
                out.append("/")                       # members are written where they name
            i += 1
            continue
        cluster = t[1:] if t.startswith("-") else (t if first else "")
        first = False
        if not cluster:
            i += 1
            continue
        used = 1
        for k, ch in enumerate(cluster):
            if ch in "cruA":
                creating = True
            if ch == "P":
                out.append("/")
            if ch in "fC":
                rest_of = cluster[k + 1:]
                if t.startswith("-") and rest_of:
                    v = rest_of
                else:
                    v = rest[i + used] if i + used < len(rest) else ""
                    used += 1
                if ch == "C":
                    out.append(v)
                else:
                    archive = v
                if t.startswith("-") and rest_of:
                    break
        i += used
    if creating and archive:
        out.append(archive)
    return out


def _rsync_dest(rest: list[str]) -> str:
    """rsync's destination when it is a path on this box, else ''."""
    operands, _values = _value_operands(rest, {"-e", "-f", "-T", "-B", "--rsh", "--filter", "--temp-dir"})
    if len(operands) < 2:
        return ""
    dest = operands[-1]
    if dest.startswith("rsync://") or "::" in dest or re.match(r"^[^/]*:", dest):
        return ""
    return dest


def _write_target_class(binary: str, rest: list[str], project_root: Optional[Path]) -> Optional[str]:
    """The class of the files *binary* writes where it is pointed (#75), or None."""
    if binary == "sed" and _sed_in_place(rest):
        return _written(_sed_files(rest), project_root, "sed -i")
    if binary in ("perl", "ruby"):
        files = _interp_inplace_files(binary, rest)
        return _written(files, project_root, f"{binary} -i") if files is not None else None
    if binary in ("awk", "gawk"):
        files = _awk_inplace_files(rest)
        if files is None:
            return None
        _note(MODIFIES_PROJECT, f"{binary} -i inplace rewrites its files")
        return _severity_max(MODIFIES_PROJECT, _written(files, project_root, f"{binary} -i inplace") or READ_ONLY)
    if binary == "yq" and any(t in ("-i", "--inplace") or t.startswith("--inplace=")
                              or (t.startswith("-") and not t.startswith("--") and "i" in t[1:2]) for t in rest):
        operands, _v = _value_operands(rest, {"-o", "-p", "-I", "--output-format", "--input-format", "--indent",
                                              "--expression", "--from-file", "--front-matter"})
        return _written(operands[1:] if len(operands) > 1 else operands, project_root, "yq -i")
    if binary in _OPERAND_WRITERS:
        paths = [t for t in rest if not t.startswith("-")]
        paths += [t.split("=", 1)[1] for t in rest if t.startswith(_WRITE_DIR_LONG)]
        return _written(paths, project_root, f"'{binary}'", sinks=binary == "tee")
    if binary == "patch":
        operands, values = _value_operands(rest, {"-p", "-i", "-B", "-F", "-z", "-D", "-V", "-Y", "-g", "-o", "-d",
                                                  "-r", "--output", "--directory", "--reject-file", "--input"})
        paths = operands[:1] if not values.get("-o") and not values.get("--output") else []
        for flag in ("-o", "--output", "-d", "--directory", "-r", "--reject-file"):
            paths += values.get(flag, [])
        return _written(paths, project_root, "patch")
    if binary == "tar":
        return _written(_tar_writes(rest), project_root, "tar")
    if binary == "unzip":
        _ops, values = _value_operands(rest, {"-d", "-x"})
        return _written(values.get("-d", []), project_root, "unzip -d")
    if binary == "rsync":
        dest = _rsync_dest(rest)
        return _written([dest], project_root, "rsync") if dest else None
    return None


# Test runners and linters a read worker may run (OPERATOR DECIDES in
# proposals/done/shellgate-fail-closed.md): read-only as typed plainly, but a
# flag that loads a chosen plugin or config, moves pytest's writes, clears its
# cache or rewrites files is not a read. `-p no:NAME` only disables.
_RUNNERS = {"pytest", "ruff", "mypy"}
_PYTEST_WRITE_LONG = ("--basetemp", "--config-file", "--override-ini", "--cache-clear", "--rootdir",
                      "--junitxml", "--junit-xml", "--log-file", "--debug")


def _runner_class(runner: str, args: list[str]) -> str:
    if runner == "pytest":
        for i, t in enumerate(args):
            if t.startswith("--pastebin"):
                _note(NETWORK, "pytest --pastebin uploads")
                return NETWORK
            if any(t == f or t.startswith(f + "=") for f in _PYTEST_WRITE_LONG):
                _note(MODIFIES_PROJECT, f"pytest {t.split('=', 1)[0]}")
                return MODIFIES_PROJECT
            if t.startswith("-") and not t.startswith("--"):
                for k, ch in enumerate(t[1:], 1):
                    if ch in "co":
                        _note(MODIFIES_PROJECT, f"pytest -{ch}")
                        return MODIFIES_PROJECT
                    if ch == "p":
                        val = t[k + 1:] or (args[i + 1] if i + 1 < len(args) else "")
                        if not val.startswith("no:"):
                            _note(MODIFIES_PROJECT, "pytest -p loads a plugin")
                            return MODIFIES_PROJECT
                        break
                    if ch in "kmrnW":
                        break
        return READ_ONLY
    if runner == "mypy":
        if "--install-types" in args:
            _note(NETWORK, "mypy --install-types installs packages")
            return NETWORK
        return READ_ONLY
    verbs = [t for t in args if not t.startswith("-")]
    verb = verbs[0] if verbs else ""
    writes = {"--fix", "--fix-only", "--add-noqa", "-o", "--output-file"} & {t.split("=", 1)[0] for t in args}
    if verb == "format" and not ({"--check", "--diff"} & set(args)):
        writes.add("format")
    if verb == "clean":
        writes.add("clean")
    if writes:
        _note(MODIFIES_PROJECT, f"ruff {sorted(writes)[0]} writes files")
        return MODIFIES_PROJECT
    return READ_ONLY


def _classify_segment(segment: str, project_root: Optional[Path]) -> str:
    segment = _strip_shell_keywords(segment)
    if not segment:
        return READ_ONLY
    try:
        tokens = shlex.split(segment)
    except ValueError:
        # Unparseable quoting — be conservative.
        _note(MODIFIES_PROJECT, "unparseable quoting (fail-closed)")
        return MODIFIES_PROJECT

    # Leading env assignments (FOO=bar cmd ...): skipped, unless the name
    # makes the command run code (LESSOPEN, LD_PRELOAD, …)
    assignments: list[str] = []
    while tokens and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0]):
        assignments.append(tokens.pop(0))
    cls = _assignment_class(assignments, project_root)
    if tokens:
        cls = _severity_max(cls, _classify_tokens(segment, tokens, project_root))
    # Output redirection writes a file; an absolute/home target outside the
    # project is system-level (echo secret > /etc/cron.d/x). Checked on the
    # segment as typed, after every early return of the command's own class.
    return _severity_max(cls, _redirect_class(segment, project_root))


def _classify_tokens(segment: str, tokens: list[str], project_root: Optional[Path]) -> str:
    if tokens[0].startswith("$") or "$(" in tokens[0] or "`" in tokens[0]:
        # the binary's name is built at run time — not knowable here (G3)
        _note(MODIFIES_PROJECT, "command word built at run time")
        return _severity_max(MODIFIES_PROJECT, _classify_tail_segments(tokens[1:], project_root))
    binary = Path(tokens[0]).name or tokens[0]
    rest = tokens[1:]
    # The default is the wall: an unknown binary is project mutation, never
    # "harmless" (shellgate-fail-closed G1). A path-prefixed executable is
    # arbitrary code unless it is the system's own copy of a read-only tool.
    if "/" in tokens[0]:
        if tokens[0].startswith(_SYSTEM_BIN_DIRS) and binary in READ_ONLY_BINARIES:
            cls = _bump(READ_ONLY, READ_ONLY, f"known read-only binary '{binary}'")
        else:
            cls = _bump(READ_ONLY, MODIFIES_PROJECT, f"path-prefixed executable '{tokens[0]}'")
    elif _known_binary(binary):
        cls = _bump(READ_ONLY, READ_ONLY, f"known read-only binary '{binary}'")
    else:
        cls = _bump(READ_ONLY, MODIFIES_PROJECT, f"unknown binary '{binary}'")
    if _formatter_writes(binary, rest):
        cls = _bump(cls, MODIFIES_PROJECT, f"formatter '{binary}' writes")

    # Irreversible corpus — the top tier; runs before wrapper dispatch so a
    # bare `terraform destroy` is caught, and after (via recursion) for
    # `ssh box "..."` / `timeout terraform destroy` etc.
    if _irreversible_check(binary, rest, segment, project_root):
        _note(IRREVERSIBLE, f"irreversible '{binary}'")
        return IRREVERSIBLE

    if binary == "eval":
        return _bump_from(READ_ONLY, classify_command(" ".join(rest), project_root), "eval body") if rest else READ_ONLY
    if binary in _SOURCE_BUILTINS:
        _note(MODIFIES_PROJECT, f"source builtin '{binary}'")
        return MODIFIES_PROJECT
    if binary in _WRAPPERS:
        return _bump_from(READ_ONLY, _wrapper_class(binary, rest, project_root), f"wrapper '{binary}' body")

    if binary in SYSTEM_BINARIES:
        if "/" not in tokens[0] and _system_look(binary, rest):
            # `dpkg -l`, `systemctl status x`: the binary's own read-only look
            return _bump(READ_ONLY, READ_ONLY, f"read-only look '{binary} {rest[0]}'")
        _note(MODIFIES_SYSTEM, f"'{binary}' in SYSTEM_BINARIES")
        return MODIFIES_SYSTEM
    if binary == "ssh":
        cls = _bump(cls, NETWORK, "'ssh' in NETWORK_BINARIES")
        i = 0
        takes_value = {
            "-B", "-b", "-c", "-D", "-E", "-e", "-F", "-I", "-i", "-J", "-L",
            "-l", "-m", "-O", "-o", "-p", "-Q", "-R", "-S", "-W", "-w",
        }
        while i < len(rest):
            t = rest[i]
            if t == "--":
                i += 1
                break
            if t.startswith("-"):
                if t in takes_value and i + 1 < len(rest):
                    i += 2
                    continue
                i += 1
                continue
            break
        if i < len(rest):
            i += 1  # destination (user@host / host)
        if i < len(rest):
            remote_cmd = " ".join(rest[i:])
            cls = _bump_from(cls, classify_command(remote_cmd, project_root), "ssh remote command")
        return cls
    if binary in NETWORK_BINARIES:
        cls = _bump(cls, NETWORK, f"'{binary}' in NETWORK_BINARIES")
    if binary in PKG_MANAGERS and any(t in PKG_NET_VERBS for t in rest):
        cls = _bump(cls, NETWORK, f"package manager '{binary}' network verb")
    pymod = _python_module(binary, rest)
    if pymod in PKG_MANAGERS and any(t in PKG_NET_VERBS for t in rest):
        # `<venv>/bin/python -m pip install …` IS pip (instruments P4.2: the extras'
        # install line runs that way, into xlii's own interpreter) — the same gate
        cls = _bump(cls, NETWORK, f"package manager '{pymod}' via {binary} -m, network verb")
    if pymod in SPENDING_INSTRUMENT_SCRIPTS:
        cls = _bump(cls, NETWORK, f"instrument script '{pymod}' spends or sends off the box")
    elif pymod in NETWORK_INSTRUMENT_SCRIPTS:
        cls = _bump(cls, NETWORK, f"instrument script '{pymod}' reaches the network")
    elif pymod and _VAULT_REACH_RE.search(pymod):
        cls = _bump(cls, NETWORK, f"module '{pymod}' reads the vault or Google's sign-in")
    xlii_argv = _xlii_args(binary, rest)
    if xlii_argv is not None:
        x_cls, x_why = _xlii_class(xlii_argv)
        if x_cls != MODIFIES_PROJECT:
            cls = _bump(cls, x_cls, x_why or "xlii command class")
    split = _verb_class(binary, rest, _VERB_TABLE)
    if split is not None:
        first = next((t for t in rest if not t.startswith("-")), "")
        cls = _bump_from(cls, split, f"verb '{binary} {first}'".rstrip())
    if binary == "ip":
        first = next((t for t in rest if not t.startswith("-")), "")
        cls = _bump_from(cls, _ip_class(rest), f"ip object '{first}'")
    shellout = _shellout_class(binary, rest, project_root)
    if shellout is not None:
        cls = _bump_from(cls, shellout, f"shellout body: {binary}")
    if binary in _SQL_CLIENTS:
        # a database client executes statements (and \! / .shell run a shell): the project floor
        cls = _bump(cls, MODIFIES_PROJECT, f"sql client '{binary}'")
    if binary in INTERPRETERS or binary in BUILD_TOOLS:
        if not _python_read_only_module(binary, rest):
            cls = _bump(cls, MODIFIES_PROJECT,
                        f"interpreter '{binary}'" if binary in INTERPRETERS else f"build tool '{binary}'")
        if binary in INTERPRETERS:
            body = _interpreter_script_body(binary, rest)
            if body:
                cls = _bump_from(cls, classify_command(body, project_root), f"interpreter body: {binary}")
                if _script_uses_network(body):
                    cls = _bump(cls, NETWORK, "script uses network")
                elif _VAULT_REACH_RE.search(body):
                    cls = _bump(cls, NETWORK, "script reads the vault or Google's sign-in")
    if binary == "find":
        cls = _bump_from(cls, _find_class(rest, project_root), "find -exec body")
    if binary == "xargs":
        cls = _bump_from(cls, _xargs_class(rest, project_root), "xargs body")
    if binary == "git":
        verb, configs = _git_verb(rest)
        installing = next((k for k in configs if _git_key_installs_a_command(k)), None)
        if installing is not None:
            # -c core.sshCommand=… / core.hooksPath=… install a command git
            # will later run: system-level, whatever the verb (G3)
            cls = _bump(cls, MODIFIES_SYSTEM, f"git config key installs a command: {installing.split('=', 1)[0]}")
        if verb in GIT_NETWORK_VERBS:
            cls = _bump(cls, NETWORK, f"git verb '{verb}'")
        elif verb == "config":
            keys = [t for t in rest[rest.index("config") + 1:] if not t.startswith("-")]
            if keys and _git_key_installs_a_command(keys[0]):
                cls = _bump(cls, MODIFIES_SYSTEM, f"git config key installs a command: {keys[0]}")
            else:
                cls = _bump(cls, MODIFIES_PROJECT, "git verb 'config'")
        elif verb and verb not in GIT_READONLY_VERBS:
            cls = _bump(cls, MODIFIES_PROJECT, f"git verb '{verb}'")
    if binary == "sed" and _sed_in_place(rest):
        cls = _bump(cls, MODIFIES_PROJECT, "sed in-place")
    flagged = _tool_flag_class(binary, rest, project_root)
    if flagged is not None:
        cls = _bump_from(cls, flagged, f"'{binary}' flag runs or writes")
    written = _write_target_class(binary, rest, project_root)
    if written is not None:
        cls = _severity_max(cls, written)
    runner = binary if binary in _RUNNERS else (pymod if pymod in _RUNNERS else "")
    if runner:
        args = rest if runner == binary else rest[rest.index("-m") + 2:]
        cls = _bump_from(cls, _runner_class(runner, args), f"'{runner}' flag runs or writes")
    if binary in MUTATING_BINARIES:
        cls = _bump(cls, MODIFIES_PROJECT, f"'{binary}' in MUTATING_BINARIES")
        # where each one writes (outside the project → system-level) is
        # _write_target_class's, above (speak-easy #75)

    return cls


_ANSI_ESCAPE_RE = re.compile(r"\\(x[0-9a-fA-F]{1,2}|u[0-9a-fA-F]{1,4}|U[0-9a-fA-F]{1,8}|[0-7]{1,3}|c.|.)", re.DOTALL)
_ANSI_LETTERS = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v",
                 "e": "\x1b", "E": "\x1b"}


def _ansi_decode(raw: str) -> str:
    def one(m: re.Match) -> str:
        e = m.group(1)
        if e[0] in "xuU" and len(e) > 1:
            return chr(int(e[1:], 16))
        if e[0] in "01234567":
            return chr(int(e, 8) & 0xFF)
        if e[0] == "c" and len(e) == 2:
            return chr(ord(e[1]) & 31)
        return _ANSI_LETTERS.get(e, e)
    return _ANSI_ESCAPE_RE.sub(one, raw)


def _normalize_ansi_quotes(cmd: str) -> tuple[str, bool]:
    """Rewrite bash's ``$'…'`` (backslash escapes inside, closed by the first
    unescaped ``'``) as the same word in plain single quotes, and ``$"…"`` as
    ``"…"``, so the splitter, the substitution scanner and shlex — none of
    which know ANSI-C quoting — read the line as bash does
    (security-audit-2026-11 S1: ``echo $'a\\';' ; rm -rf ~`` hid the rm).
    Quote state restarts inside ``$(…)`` / ``<(…)`` / ``>(…)``. Returns
    ``(line, complete)``; an unterminated ``$'`` leaves the rest as typed and
    is not complete."""
    out: list[str] = []
    stack = [[False, False, 0]]                      # per level: in single, in double, paren depth
    i, n = 0, len(cmd)
    while i < n:
        st = stack[-1]
        ch = cmd[i]
        if st[0]:
            out.append(ch)
            st[0] = ch != "'"
            i += 1
            continue
        if ch == "\\":
            out.append(cmd[i:i + 2])
            i += 2
            continue
        if ch == "$" and not st[1] and cmd[i + 1:i + 2] == '"':
            i += 1                                   # $"…" is "…" (a locale lookup)
            continue
        if ch == "$" and not st[1] and cmd[i + 1:i + 2] == "'":
            j = i + 2
            while j < n and cmd[j] != "'":
                j += 2 if cmd[j] == "\\" else 1
            if j >= n:
                out.append(cmd[i:])
                return "".join(out), False
            out.append(shlex.quote(_ansi_decode(cmd[i + 2:j])))
            i = j + 1
            continue
        if ch == "'" and not st[1]:
            st[0] = True
        elif ch == '"':
            st[1] = not st[1]
        elif cmd.startswith("$(", i) or (not st[1] and cmd[i:i + 2] in ("<(", ">(")):
            out.append(cmd[i:i + 2])
            stack.append([False, False, 0])
            i += 2
            continue
        elif ch == "(" and not st[1]:
            st[2] += 1
        elif ch == ")" and not st[1]:
            if st[2]:
                st[2] -= 1
            elif len(stack) > 1:
                stack.pop()
        out.append(ch)
        i += 1
    return "".join(out), True


def classify_command(cmd: str, project_root: Optional[Path] = None) -> str:
    """Return the strongest intent class found anywhere in the command line."""
    if not _CWD_LINE.get():
        # the outermost call: the line starts in the desk (#75); nested calls
        # (a substitution, a wrapper's body, `bash -c`) share where it is
        line_token, cwd_token = _CWD_LINE.set(True), _CWD.set(None)
        try:
            return classify_command(cmd, project_root)
        finally:
            _CWD.reset(cwd_token)
            _CWD_LINE.reset(line_token)
    root = project_root.resolve() if project_root is not None else None
    cls = READ_ONLY
    # Fail-closed substring scan: if the line names an irreversible verb family
    # but is too tangled to tokenize cleanly, grade it irreversible rather than
    # trust a lower parse. Never grades DOWN — only ever bumps up.
    low = cmd.lower()
    marker = next((m for m in _IRREVERSIBLE_SCAN if m in low), None)
    if marker is not None:
        cls = _bump(cls, IRREVERSIBLE, f"irreversible marker '{marker.strip()}'")
    cmd, complete = _normalize_ansi_quotes(cmd)
    if not complete:
        cls = _bump(cls, MODIFIES_PROJECT, "unterminated $'…' quote (fail-closed)")
    # Command/process substitution can hide anything — one scanner pulls out
    # the outermost bodies (`$(…)`, backticks, `<(…)`, `>(…)`, nested to any
    # depth through recursion) and each is classified as a command in its
    # own right; an unbalanced line is project mutation at least (G3).
    bodies, complete = _find_substitution_bodies(cmd)
    if not complete:
        cls = _bump(cls, MODIFIES_PROJECT, "unparsed substitution (fail-closed)")
    for body in bodies:
        if body.strip():
            reasons = _REASONS.get()
            n = len(reasons) if reasons is not None else 0
            inner = classify_command(body, root)
            if reasons is not None and inner != READ_ONLY:
                reasons.insert(n, (inner, f"substitution body: {_first_word(body)}"))
            cls = _severity_max(cls, inner)
    for segment in _split_segments(cmd):
        cls = _severity_max(cls, _classify_segment(segment, root))
        _cd_move(segment, root)
    return cls


def classify_command_explained(cmd: str, project_root: Optional[Path] = None) -> tuple[str, str]:
    """`classify_command` plus the reason for its answer (G5): one short phrase
    from a fixed vocabulary — ``unknown binary 'docker'``, ``'sudo' in
    SYSTEM_BINARIES``, ``substitution body: curl``, ``redirect target outside
    root: /etc/cron.d/x``, ``git verb 'push'``, ``interpreter body: bash``,
    ``unparsed substitution (fail-closed)`` … The reason for the final tier is
    the first reason recorded at that tier; an empty command has none."""
    reasons: list = []
    token = _REASONS.set(reasons)
    try:
        cls = classify_command(cmd, project_root)
    finally:
        _REASONS.reset(token)
    return cls, next((phrase for tier, phrase in reasons if tier == cls), "")
