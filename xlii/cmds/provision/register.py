"""Argparse registration for provision subcommands."""

from __future__ import annotations

from xlii.bootstrap import DEFAULT_EXPIRE_DAYS

from .auth import cmd_auth
from .bootstrap import cmd_bootstrap
from .keys import cmd_keys
from .migrate import cmd_keys_migrate
from .models import cmd_models
from .setup import cmd_setup
from .shell import cmd_config, cmd_shell_init
from .team import cmd_team, cmd_team_interactive
from .onboard import cmd_onboard


def register(sub) -> None:
        p_config = sub.add_parser(
            "config",
            help="Create the config template at ~/.config/xlii/config.json (only if absent; never clobbers keys).",
            description=(
                "Create a config template at ~/.config/xlii/config.json. The management "
                "key never goes in it — store it with `xlii auth mgmt set` — and `xlii setup` "
                "provisions chat keys into the keys[] list. "
                "Safe to re-run: it writes the template only when no config exists — it "
                "never clobbers real keys — and otherwise just repairs the file's "
                "permissions. `xlii setup` does this and also provisions worker keys."
            ),
        )
        p_config.set_defaults(func=cmd_config)

        p_shell_init = sub.add_parser(
            "shell-init",
            help="Print a shell wrapper so `cd` inside `xlii code` follows you out on exit "
                 "(opt-in; add `eval \"$(xlii shell-init)\"` to your rc file).",
        )
        p_shell_init.add_argument(
            "shell", nargs="?", choices=["bash", "zsh", "fish"],
            help="Target shell syntax (default: detect from $SHELL).",
        )
        p_shell_init.set_defaults(func=cmd_shell_init)

        p_setup = sub.add_parser(
            "setup",
            help="One-shot first-time setup: writes config, checks env mgmt key, provisions primary + workers.",
        )
        p_setup.add_argument("--workers", type=int, default=8, help="Number of worker keys to create (default: 8)")
        p_setup.add_argument("--expire-days", type=int, default=DEFAULT_EXPIRE_DAYS,
                             help=f"Key expiration in days (default: {DEFAULT_EXPIRE_DAYS}; 0 = no expiry)")
        p_setup.add_argument("--force", action="store_true", help="Re-run bootstrap even if pool already populated")
        p_setup.add_argument(
            "--journal", default="",
            help="Mojo nickname for this body (limb: the throne's /name). "
                 "Default: $XLII_MOJO_NAME, else mojo. Daemon cannot /name.",
        )
        p_setup.add_argument(
            "--provider",
            default="",
            help="Parallel first-run: write a gigwork provider + home.provider, "
                 "skip xAI mint (preset name or existing gigwork provider; 'xai' refused).",
        )
        p_setup.add_argument(
            "--model",
            default="",
            help="Override the preset's default model when using --provider.",
        )
        p_setup.set_defaults(func=cmd_setup)

        p_onboard = sub.add_parser(
            "onboard",
            help="Lifecycle wizard — install, switch, repair, update, leave, launch prefs.",
            description=(
                "Human front door for xlii: first install, change brain/memory, set bare "
                "`xlii` launch, repair keys/team, check updates, or print leave inventory. "
                "Composes existing commands; secrets stay env-only."
            ),
        )
        p_onboard.add_argument(
            "--interview",
            action="store_true",
            help="The first-run interview: xlii looks at this machine and asks about what it finds.",
        )
        p_onboard.add_argument(
            "--switch",
            action="store_true",
            help="Change brain, default memory, and/or launch prefs (local files untouched).",
        )
        p_onboard.add_argument(
            "--leave",
            action="store_true",
            help="Plan-only teardown inventory (does not delete anything).",
        )
        p_onboard.add_argument(
            "--housekeep",
            action="store_true",
            help="Open the housekeeping wizard (scan, registry, persona tapes, gc preview).",
        )
        p_onboard.add_argument(
            "--update",
            action="store_true",
            help="Check package/extras freshness and run doctor.",
        )
        p_onboard.add_argument(
            "--mode",
            choices=["install", "switch", "repair", "update", "leave"],
            help="Explicit lifecycle mode (overrides --switch/--leave/--update).",
        )
        p_onboard.add_argument(
            "--repair",
            action="store_true",
            help="Skip intent question; rediscover team / reprovision pool when possible.",
        )
        p_onboard.add_argument(
            "--dry-run",
            action="store_true",
            help="Print the planned steps (use with --json); no writes.",
        )
        p_onboard.add_argument(
            "--json",
            action="store_true",
            help="Emit machine-readable plan (CI / smoke).",
        )
        p_onboard.add_argument(
            "--system-brain",
            default="",
            help="The system agents' standard brain (model:latest, model:<id>, gig:<provider>, home).",
        )
        p_onboard.add_argument(
            "--intent",
            choices=["xai", "foreign", "local"],
            help="Non-interactive intent (requires --provider for foreign).",
        )
        p_onboard.add_argument(
            "--provider",
            default="",
            help="Gigwork preset for foreign intent (e.g. kimi, ollama).",
        )
        p_onboard.add_argument(
            "--model",
            default="",
            help="Override preset model for foreign/local intent.",
        )
        p_onboard.add_argument(
            "--storage",
            choices=["collections", "local", "pinecone"],
            default="",
            help="Default project memory for new inits.",
        )
        p_onboard.add_argument(
            "--workers",
            type=int,
            default=8,
            help="Worker keys to mint on xAI path (default: 8).",
        )
        p_onboard.add_argument(
            "--clear-keys",
            action="store_true",
            help="Clear cached keys[] before reprovisioning.",
        )
        p_onboard.add_argument(
            "--journal",
            default="",
            help="Mojo nickname (same as xlii setup --journal).",
        )
        p_onboard.add_argument(
            "--launch-session",
            choices=["scratch", "chat", "code"],
            default="",
            help="Bare `xlii` session kind.",
        )
        p_onboard.add_argument(
            "--launch-face",
            choices=["repl", "tui", "tauri", "serve"],
            default="",
            help="Bare `xlii` surface (tauri recommended).",
        )
        p_onboard.add_argument(
            "--resync-project",
            action="append",
            default=[],
            metavar="PATH:STORAGE",
            help="Re-sync one project from disk (repeatable). STORAGE=collections|local|pinecone.",
        )
        p_onboard.set_defaults(func=cmd_onboard)

        p_team = sub.add_parser(
            "team",
            help="Discover, set, or verify the xAI team_id (needed before key provisioning).",
            description=(
                "Bind your xAI management key to a team. Team-scoped management keys "
                "cannot list all teams — `xlii team discover` reads scopeId from the "
                "validation endpoint and caches it in config.json. Run this after "
                "storing the management key (`xlii auth mgmt set`), before `xlii setup`."
            ),
        )
        p_team_sub = p_team.add_subparsers(dest="action")
        p_team_show = p_team_sub.add_parser("show", help="Show cached team_id and management-key scope.")
        p_team_show.set_defaults(func=cmd_team)
        p_team_disc = p_team_sub.add_parser(
            "discover",
            help="Auto-detect team_id from the management key and save to config.",
        )
        p_team_disc.add_argument(
            "--force",
            action="store_true",
            help="Replace a cached team_id with the value from the management key.",
        )
        p_team_disc.add_argument(
            "--verify",
            action="store_true",
            help="Also confirm the key can list API keys for that team.",
        )
        p_team_disc.set_defaults(func=cmd_team)
        p_team_set = p_team_sub.add_parser(
            "set",
            help="Set team_id manually (from console.x.ai team settings).",
        )
        p_team_set.add_argument("team_id", help="Team UUID")
        p_team_set.add_argument(
            "--verify",
            action="store_true",
            help="Confirm the management key can list API keys for this team before saving.",
        )
        p_team_set.set_defaults(func=cmd_team)
        p_team_ver = p_team_sub.add_parser(
            "verify",
            help="Check that the cached team_id works with the management key.",
        )
        p_team_ver.set_defaults(func=cmd_team)
        p_team.set_defaults(func=cmd_team_interactive, action="show")

        p_bootstrap = sub.add_parser(
            "bootstrap",
            help="Provision worker API keys via the management API (lower-level than `setup`).",
        )
        p_bootstrap.add_argument("--count", type=int, default=8, help="How many worker keys to create (default: 8)")
        p_bootstrap.add_argument("--prefix", default="worker", help="Label prefix for created keys (default: 'worker')")
        p_bootstrap.add_argument("--expire-days", type=int, default=DEFAULT_EXPIRE_DAYS,
                                 help=f"Key expiration in days (default: {DEFAULT_EXPIRE_DAYS}; 0 = no expiry)")
        p_bootstrap.add_argument("--force", action="store_true", help="Add new keys even if matching prefix already exists")
        p_bootstrap.add_argument("--revoke", action="store_true", help="Revoke (delete) all keys with matching prefix")
        p_bootstrap.add_argument("--yes", action="store_true", help="Skip confirmation when revoking")
        p_bootstrap.set_defaults(func=cmd_bootstrap)

        p_models = sub.add_parser(
            "models", help="Inspect or set orchestrator/worker/chat/help models."
        )
        p_models_sub = p_models.add_subparsers(dest="action", required=True)

        p_models_list = p_models_sub.add_parser(
            "list", help="List models the team has access to, or any configured provider's."
        )
        p_models_list.add_argument(
            "--provider", default="",
            help="A gigwork provider row (kimi, gemini, anthropic, ollama, …); xai = the home",
        )
        p_models_list.add_argument(
            "--all", dest="every", action="store_true",
            help="Every configured provider (and the xAI home when it has keys)",
        )
        p_models_list.add_argument(
            "--check", action="store_true",
            help="Native rows only: print where the live list disagrees with the caps table",
        )
        p_models_list.add_argument(
            "--all-models", dest="all_models", action="store_true",
            help="Gemini: also list models that cannot chat (no generateContent)",
        )
        p_models_list.set_defaults(func=cmd_models)

        p_models_rec = p_models_sub.add_parser("recommended", help="Show heuristic best-of-class picks.")
        p_models_rec.set_defaults(func=cmd_models)

        p_models_set = p_models_sub.add_parser(
            "set", help="Pin orchestrator, worker, chat, and/or help model(s)."
        )
        p_models_set.add_argument("--orchestrator", help="Model id for the main code agent")
        p_models_set.add_argument("--worker", help="Model id for dispatched workers")
        p_models_set.add_argument("--chat", help="Model id for persona / conversational chat")
        p_models_set.add_argument(
            "--help-model",
            dest="help_model",
            help="Model id for /howto (help role)",
        )
        p_models_set.set_defaults(func=cmd_models)

        p_models_profile = p_models_sub.add_parser(
            "profile", help="List or apply named model profiles (build, reason, vision, …)."
        )
        p_models_prof_sub = p_models_profile.add_subparsers(dest="profile_action", required=True)
        p_models_prof_list = p_models_prof_sub.add_parser("list", help="Show built-in and custom profiles.")
        p_models_prof_list.set_defaults(func=cmd_models)
        p_models_prof_set = p_models_prof_sub.add_parser(
            "set", help="Apply a profile to orchestrator, worker, chat, and help (persisted)."
        )
        p_models_prof_set.add_argument("name", help="Profile name (e.g. vision, build, reason)")
        p_models_prof_set.set_defaults(func=cmd_models)

        p_keys = sub.add_parser("keys", help="Manage chat keys (list / rotate / expire / revoke / prune / add / migrate).")
        p_keys_sub = p_keys.add_subparsers(dest="action", required=True)

        p_keys_add = p_keys_sub.add_parser(
            "add",
            help="Store one chat key typed hidden, sealed in this machine's vault — a node's own key "
                 "(no management key, no network).",
        )
        p_keys_add.add_argument("label", help="Label for the entry, e.g. node-node1 (what `node setup --mint-xai` printed)")
        p_keys_add.add_argument("--replace-all", action="store_true", dest="replace_all",
                                help="Drop every local entry first (a dead pool); xAI is untouched.")
        p_keys_add.add_argument("--stdin", action="store_true",
                                help="Read the key from one line of stdin, not a hidden prompt "
                                     "(the throne's key swap hands it over SSH).")
        p_keys_add.set_defaults(func=cmd_keys)

        p_keys_test = p_keys_sub.add_parser(
            "test",
            help="Test this machine's home brain with its own key: one short ask; says ok, no key, "
                 "key refused, out of credit or at limit, throttled or unreachable.",
        )
        p_keys_test.add_argument("--json", action="store_true", help="Print the kept result as JSON.")
        p_keys_test.set_defaults(func=cmd_keys)

        p_keys_list = p_keys_sub.add_parser("list", help="List local chat keys with their server-side expiration.")
        p_keys_list.set_defaults(func=cmd_keys)

        p_keys_rot = p_keys_sub.add_parser("rotate", help="Rotate the secret of one or all keys (same key_id, new value).")
        p_keys_rot.add_argument("--label", help="Rotate only this label (otherwise: all)")
        p_keys_rot.set_defaults(func=cmd_keys)

        p_keys_exp = p_keys_sub.add_parser("expire", help="Update expireTime on existing key(s).")
        p_keys_exp.add_argument("--days", type=int, required=True, help="Days from now (0 = remove expiry)")
        p_keys_exp.add_argument("--label", help="Apply to a single label (otherwise: all)")
        p_keys_exp.set_defaults(func=cmd_keys)

        p_keys_rev = p_keys_sub.add_parser("revoke", help="Delete keys by label prefix (server-side + local).")
        p_keys_rev.add_argument("--prefix", default="worker", help="Label prefix to revoke (default: worker)")
        p_keys_rev.add_argument("--yes", action="store_true", help="Skip confirmation")
        p_keys_rev.set_defaults(func=cmd_keys)

        p_keys_prune = p_keys_sub.add_parser(
            "prune",
            help="Delete orphaned xlii-provisioned keys not in this machine's pool.",
        )
        p_keys_prune.add_argument("--name", help="Only keys whose xAI name matches this glob (e.g. '*test*'). Overrides the xlii-only default.")
        p_keys_prune.add_argument("--any-name", action="store_true",
                                  help="Consider keys of ANY name, not just xlii-provisioned (use with care — reaches other tools' keys).")
        p_keys_prune.add_argument("--older-than", type=int, metavar="DAYS", help="Only keys created more than DAYS ago.")
        p_keys_prune.add_argument("--include-active", action="store_true",
                                  help="Also consider your live pool keys (dangerous).")
        p_keys_prune.add_argument("--dry-run", action="store_true", help="Show what would be deleted, then stop.")
        p_keys_prune.add_argument("--yes", action="store_true", help="Skip the confirmation prompt.")
        p_keys_prune.set_defaults(func=cmd_keys)

        p_keys_mig = p_keys_sub.add_parser(
            "migrate",
            help="Move plaintext chat-key secrets from config.json into the encrypted vault (local, no network).",
        )
        p_keys_mig.add_argument("--dry-run", action="store_true", help="Show what would move, then stop.")
        p_keys_mig.add_argument("--no-backup", action="store_true", help="Skip the timestamped config.json backup.")
        p_keys_mig.set_defaults(func=cmd_keys_migrate)

        p_auth = sub.add_parser("auth", help="Manage plugin credentials in the encrypted vault.")
        p_auth_sub = p_auth.add_subparsers(dest="auth_action", required=True)
        p_auth_set = p_auth_sub.add_parser("set", help="Store a credential: xlii auth set <plugin-id> <ENV_VAR> (value prompted, not echoed).")
        p_auth_set.add_argument("plugin_id")
        p_auth_set.add_argument("env_var")
        p_auth_set.set_defaults(func=cmd_auth)
        p_auth_mgmt = p_auth_sub.add_parser(
            "mgmt",
            help="The xAI management key's vault slot: set (value prompted, not echoed) / clear / status.",
            description=(
                "Store the xAI management key in the encrypted vault (reserved namespace "
                "xlii:xai — no plugin card can read it, and no child process inherits it). "
                "`xlii auth mgmt set` asks for it with the input hidden and asks xAI about it "
                "before storing: a value xAI refuses is not stored and the key already there "
                "is kept; an accepted one is stored, and its length, last four characters and "
                "the team xAI names for it are shown. A saved team id is never changed here: "
                "that is `xlii team set <id>`. `clear` removes it; "
                "`status` (the default) says whether it resolves from the vault or from an "
                "exported XAI_MANAGEMENT_API_KEY, which is still read when the vault has none, "
                "with its length and last four characters."
            ),
        )
        p_auth_mgmt.add_argument("mgmt_action", nargs="?", default="status",
                                 choices=("set", "clear", "status"))
        p_auth_mgmt.set_defaults(func=cmd_auth)
        p_auth_google = p_auth_sub.add_parser(
            "google",
            help="Sign one Google card in (drive, drive-files, gmail or calendar) with your Desktop OAuth "
                 "client — prints the scopes, then opens Google's consent page; status lists them all.",
            description=(
                "Each Google card signs in on its own with the one OAuth client stored by the gdrive card "
                "(gdrive.set), and keeps its grant in its own reserved vault slot (xlii:google:<card>) that "
                "no card can read. drive asks drive.readonly; gmail asks gmail.readonly + gmail.compose "
                "(Google's compose grant can also send — the gmail card has no send, and xlii refuses every "
                "Gmail send request); calendar asks calendar.readonly, and calendar.events too with --events; "
                "drive-files asks drive.file (only the files xlii makes — the drive store's copies) and its "
                "status names the account and its storage. "
                "--disconnect forgets one card's grant on this install; remove xlii's access at "
                "https://myaccount.google.com/permissions to end it at Google."
            ),
        )
        p_auth_google.add_argument("card", choices=("drive", "drive-files", "gmail", "calendar", "status"))
        p_auth_google.add_argument("--events", action="store_true",
                                   help="calendar: also ask for calendar.events (the gcal card's propose-event)")
        p_auth_google.add_argument("--disconnect", action="store_true",
                                   help="forget this card's Google grant on this install")
        p_auth_google.set_defaults(func=cmd_auth)
        p_auth_x = p_auth_sub.add_parser(
            "x",
            help="Sign your X account in for the x card (OAuth 2.0 with PKCE) — prints the scopes and the "
                 "exact callback, then opens X's consent page; status says who is signed in.",
            description=(
                "The x card signs in with the X app stored by x.set (its OAuth 2.0 client id, and secret for "
                "a Web App) and keeps the account's grant in a reserved vault slot (xlii:x) no card can read. "
                "It asks tweet.read, users.read and offline.access, and tweet.write too with --post. X matches "
                "the callback exactly: register http://127.0.0.1:8737/callback on the app, or another port "
                "with --port. --disconnect forgets the grant on this install and asks X to revoke it."
            ),
        )
        p_auth_x.add_argument("x_action", nargs="?", default="connect", choices=("connect", "status"))
        p_auth_x.add_argument("--post", action="store_true", help="also ask for tweet.write (the x card's reply and post)")
        p_auth_x.add_argument("--port", type=int, default=8737, help="the loopback port registered in the app's callback (8737)")
        p_auth_x.add_argument("--disconnect", action="store_true", help="forget the X sign-in on this install and revoke it")
        p_auth_x.set_defaults(func=cmd_auth)
        p_auth_list = p_auth_sub.add_parser("list", help="List plugins + env var names in the vault (never values).")
        p_auth_list.set_defaults(func=cmd_auth)
        p_auth_clear = p_auth_sub.add_parser("clear", help="Remove a credential or a plugin's whole entry.")
        p_auth_clear.add_argument("plugin_id")
        p_auth_clear.add_argument("env_var", nargs="?", default=None)
        p_auth_clear.set_defaults(func=cmd_auth)
