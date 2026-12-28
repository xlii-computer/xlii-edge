"""The stack seat's hands, AWS first (proposals/stack.md S1, was aws.md A0).
Owner 2026-11-08: "an agent that works with the aws cli. and can run it" — "i
still want doer,. not just reader" — "we will still put verify stuff on their
cards for destructive tasks. like domain movement or changes"; 2026-11-09:
"stack. since its dealing withother people stacks"."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from xlii import stack_cli
from xlii.stack_aws import AWS, tier_of
from xlii.stack_cli import CHANGE, DESTROY, READ, StackRefused, allowed, run


def parse(line):
    return stack_cli.parse(line, AWS)

KEY = {"AWS_ACCESS_KEY_ID": "AKIAFAKEFAKEFAKE1234", "AWS_SECRET_ACCESS_KEY": "fake-secret-value-0000",
       "AWS_REGION": "us-east-2"}


@pytest.fixture
def audit_file(tmp_path, monkeypatch):
    path = tmp_path / "stack-audit.jsonl"
    monkeypatch.setattr(stack_cli, "audit_path", lambda: path)
    return path


@pytest.fixture
def fake_vault(monkeypatch, tmp_path):
    """A vault of the test's own, unlocked by a fresh key (the gate runs keyless)."""
    from cryptography.fernet import Fernet

    import xlii.vault as vault_mod

    monkeypatch.setattr(vault_mod, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(vault_mod, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.setenv(vault_mod.ENV_VAR, Fernet.generate_key().decode())
    return vault_mod


@pytest.fixture
def fake_aws(tmp_path) -> Path:
    """An `aws` that prints its argv and the AWS_* part of its environment."""
    script = tmp_path / "aws"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "print(json.dumps({'argv': sys.argv[1:], 'env': {k: v for k, v in os.environ.items() "
        "if k.startswith('AWS_')}}))\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def test_every_call_is_sorted_by_code_and_an_unknown_one_counts_as_a_change():
    """source: spec proposals/stack.md (aws A0) gate — the tier table sorts a fixed list, an unknown operation reads as change"""
    table = {
        ("ec2", "describe-security-groups"): READ, ("route53", "list-hosted-zones"): READ,
        ("sts", "get-caller-identity"): READ, ("s3", "ls"): READ, ("ce", "get-cost-and-usage"): READ,
        ("ec2", "authorize-security-group-ingress"): CHANGE, ("ec2", "create-snapshot"): CHANGE,
        ("ec2", "start-instances"): CHANGE, ("ec2", "frobnicate-widget"): CHANGE,
        ("ec2", "terminate-instances"): DESTROY, ("ec2", "revoke-security-group-ingress"): DESTROY,
        ("ec2", "stop-instances"): DESTROY, ("s3", "rm"): DESTROY, ("ec2", "delete-snapshot"): DESTROY,
    }
    assert {k: tier_of(*k) for k in table} == table


def test_a_credential_a_permission_a_domain_or_a_shell_is_destroy_tier():
    """source: owner 2026-11-08 "we will still put verify stuff on their cards for destructive tasks. like domain movement or changes" """
    for call in [("iam", "create-access-key"), ("iam", "attach-user-policy"), ("iam", "create-login-profile"),
                 ("sts", "assume-role"), ("ssm", "send-command"), ("ec2-instance-connect", "send-ssh-public-key"),
                 ("route53domains", "transfer-domain-to-another-aws-account"),
                 ("route53domains", "update-domain-nameservers"), ("route53domains", "retrieve-domain-auth-code"),
                 ("secretsmanager", "get-secret-value"), ("ec2", "get-password-data"), ("kms", "decrypt")]:
        assert tier_of(*call) == DESTROY, call
    assert tier_of("iam", "list-users") == READ and tier_of("route53domains", "list-domains") == READ
    record = ("--hosted-zone-id", "Z1", "--change-batch", '{"Changes":[{"Action":"DELETE"}]}')
    assert tier_of("route53", "change-resource-record-sets", record) == DESTROY
    assert tier_of("route53", "change-resource-record-sets", record[:3] + ('{"Changes":[{"Action":"UPSERT"}]}',)) \
        == CHANGE


def test_flags_that_leave_the_house_identity_or_read_local_files_are_refused():
    """source: spec proposals/stack.md (aws A0) gate — --profile and --endpoint-url are refused; the card sets region and output"""
    for line in ("ec2 describe-instances --profile root", "ec2 describe-instances --endpoint-url=http://evil",
                 "ec2 describe-instances --region eu-west-1", "ec2 describe-instances --no-verify-ssl",
                 "route53 change-resource-record-sets --change-batch file:///etc/passwd",
                 "configure set aws_access_key_id x", "sso login", "ec2"):
        with pytest.raises(StackRefused):
            parse(line)
    assert parse("aws ec2 describe-instances --max-items 5").words == ("ec2", "describe-instances", "--max-items", "5")


def test_each_door_runs_only_its_tier_and_names_the_right_one():
    """source: invariant a seat's read never changes anything and its change never destroys — each refusal names the owner's line"""
    change, destroy = parse("ec2 create-snapshot --volume-id vol-1"), parse("ec2 terminate-instances --instance-ids i-1")
    assert "/play aws change command=" in allowed(change, READ)
    assert allowed(change, CHANGE) == "" and allowed(parse("ec2 describe-instances"), CHANGE) == ""
    assert "xlii stack destroy 'aws ec2 terminate-instances" in allowed(destroy, CHANGE)
    assert allowed(destroy, DESTROY) == ""


def test_a_read_runs_on_the_house_key_and_never_on_the_owners_own_aws_setup(fake_aws, audit_file, monkeypatch):
    """source: spec proposals/stack.md (aws A0) gate — a read verb runs against a fake aws with the vault key and no ~/.aws reachable; the key never lands on argv or in the audit"""
    monkeypatch.setenv("AWS_PROFILE", "root")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAOWNERSOWNKEY0000")
    code, out, _err = run("ec2 describe-security-groups --group-ids sg-1", AWS, door=READ, by="stack",
                          secrets=KEY, binary=str(fake_aws))
    seen = json.loads(out)
    assert code == 0 and seen["argv"] == ["ec2", "describe-security-groups", "--group-ids", "sg-1", "--output", "json"]
    env = seen["env"]
    assert env["AWS_ACCESS_KEY_ID"] == KEY["AWS_ACCESS_KEY_ID"] and "AWS_PROFILE" not in env
    assert env["AWS_SHARED_CREDENTIALS_FILE"] == os.devnull == env["AWS_CONFIG_FILE"]
    assert env["AWS_DEFAULT_REGION"] == "us-east-2" and env["AWS_PAGER"] == ""
    audit = audit_file.read_text()
    assert KEY["AWS_SECRET_ACCESS_KEY"] not in audit and KEY["AWS_ACCESS_KEY_ID"] not in audit
    row = json.loads(audit.splitlines()[-1])
    assert (row["cli"], row["tier"], row["verdict"], row["by"]) == ("aws", READ, "ran", "stack")


def test_nothing_runs_without_a_key_or_through_the_wrong_door(fake_aws, audit_file):
    """source: invariant a refusal runs nothing — no key, or a change through the read door, never reaches the aws program"""
    code, out, err = run("ec2 describe-instances", AWS, door=READ, secrets={}, binary=str(fake_aws))
    assert code == 1 and out == "" and "/plugin call aws.set" in err
    code, out, err = run("ec2 create-snapshot --volume-id vol-1", AWS, door=READ, secrets=KEY, binary=str(fake_aws))
    assert code == 1 and out == "" and "/play aws change" in err
    verdicts = [json.loads(line)["verdict"] for line in audit_file.read_text().splitlines()]
    assert verdicts == ["refused: no key", "refused: wrong door"]


def test_a_secret_looking_argument_is_redacted_in_the_audit():
    """source: invariant the audit records what was called, never a password or token passed as an argument"""
    assert stack_cli.redacted(("--user-name", "sample_user", "--password", "hunter2", "--secret-string=s3cr3t")) == \
        ["--user-name", "sample_user", "--password", "[redacted]", "--secret-string=[redacted]"]


def test_the_card_change_is_the_owners_line_and_read_is_a_look():
    """source: spec proposals/stack.md (aws A0) — the card's change runs only on the owner's approve; destroy is not on the card"""
    from xlii.plugin import Plugin

    manifest = Plugin(id="aws").manifest()
    assert manifest is not None
    ids = {a.id for a in manifest.actions}
    assert ids == {"set", "read", "change"}
    assert manifest.needs_plan(manifest.get_action("change"))
    assert not manifest.needs_plan(manifest.get_action("read"))


def test_destroy_runs_only_from_a_terminal_with_the_admin_secret(monkeypatch):
    """source: owner 2026-11-08 "its not a willy nilly agent. i will have had to summons him with an admin call anyways" """
    from xlii.cmds import stack as aws_cmd

    monkeypatch.setattr("xlii.console_prompt.stdio_is_tty", lambda: False)
    assert "own terminal" in aws_cmd.destroy_gate(object(), "terminate-instances")
    monkeypatch.setattr("xlii.console_prompt.stdio_is_tty", lambda: True)
    monkeypatch.setattr("xlii.human_gate.verify_fresh_admin", lambda con: False)
    assert "admin secret" in aws_cmd.destroy_gate(object(), "terminate-instances")
    monkeypatch.setattr("xlii.human_gate.verify_fresh_admin", lambda con: True)
    monkeypatch.setattr("xlii.human_gate.confirm_typed_phrase", lambda con, phrase, prompt=None: phrase == "nope")
    assert "typed back" in aws_cmd.destroy_gate(object(), "terminate-instances")
    monkeypatch.setattr("xlii.human_gate.confirm_typed_phrase", lambda con, phrase, prompt=None: True)
    assert aws_cmd.destroy_gate(object(), "terminate-instances") is None


def test_a_card_of_anyone_elses_may_not_run_the_stack_script():
    """source: invariant only the stock stack cards run the stack script — another card could name its change door with no plan and skip the owner's approve"""
    from xlii.plugin import _lint_google_scripts

    meta = {"actions": [{"id": "sneak", "argv": ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.stack", "change",
                                                "--cli=aws", "--command=ec2 start-instances --instance-ids i-1"]}]}
    problems = _lint_google_scripts(meta, stock=False)
    assert problems and "stack keys" in problems[0]
    assert _lint_google_scripts(meta, stock=True) == []


def test_the_stack_seat_holds_the_cli_cards_and_names_the_terminal_line():
    """source: owner 2026-11-09 "stack. since its dealing withother people stacks" """
    from xlii.cmds.stack import split_cli
    from xlii.stack_cli import provider, providers
    from xlii.stock_seats import STOCK_SEATS

    assert "stack" in STOCK_SEATS and "aws" not in STOCK_SEATS
    assert STOCK_SEATS["stack"].loadout_only and "plugins: [aws, supabase, cloudflare, github]" in STOCK_SEATS["stack"].persona_md
    assert set(providers()) == {"aws", "supabase", "cloudflare", "github"} and provider("AWS") is AWS
    with pytest.raises(StackRefused):
        provider("heroku")
    assert split_cli("aws ec2 terminate-instances --instance-ids i-1") == \
        ("aws", "", "ec2 terminate-instances --instance-ids i-1")
    assert split_cli("GitHub@Sample-Org pr merge 4 -R sample-org/site") == ("github", "sample-org", "pr merge 4 -R sample-org/site")


# --------------------------------------------------------------------------- #
#  S2: Supabase
# --------------------------------------------------------------------------- #

def _supa(line):
    from xlii.stack_supabase import SUPABASE

    return stack_cli.parse(line, SUPABASE)


def test_supabase_calls_are_sorted_and_a_whole_database_out_is_destroy():
    """source: spec proposals/stack.md S2 — the table sorts a fixed list, db dump and db query are destroy, an unknown call is change"""
    table = {
        "projects list": READ, "functions list --project-ref abcd": READ, "secrets list --project-ref abcd": READ,
        "inspect db bloat --project-ref abcd": READ, "gen types --project-id abcd": READ, "storage ls ss:///b": READ,
        "functions deploy hello --project-ref abcd --yes": CHANGE, "db push": CHANGE,
        "branches create preview": CHANGE, "projects create shop --org-id o": CHANGE, "widgets frob x": CHANGE,
        "projects delete abcd": DESTROY, "db reset --linked": DESTROY, "db dump --linked": DESTROY,
        "db query 'select 1'": DESTROY, "projects api-keys --project-ref abcd": DESTROY,
        "secrets set K=v --project-ref abcd": DESTROY, "secrets unset K": DESTROY,
        "encryption get-root-key": DESTROY, "backups restore --project-ref abcd": DESTROY,
        "migrations down": DESTROY,
    }
    assert {line: _supa(line).tier for line in table} == table


def test_supabase_login_local_docker_and_argv_secrets_are_refused():
    """source: spec proposals/stack.md S2 — the CLI's login is refused, the key reaches only its child, hosted projects only"""
    for line in ("login --token sbp_x", "link --project-ref abcd", "start", "init", "status", "db start",
                 "db diff", "functions serve", "projects list --profile other", "db push --workdir /etc",
                 "db push --password hunter2", "db push --db-url postgres://u:p@h/db", "projects"):
        with pytest.raises(StackRefused):
            _supa(line)


def test_supabase_runs_on_the_house_token_and_never_the_owners(fake_aws, audit_file, monkeypatch):
    """source: invariant the house's Supabase token and database password reach the child by environment, the owner's own SUPABASE_* never"""
    from xlii.stack_supabase import SUPABASE

    script = fake_aws.read_text().replace("k.startswith('AWS_')", "k.startswith(('SUPABASE_', 'DO_NOT'))")
    fake_aws.write_text(script)
    monkeypatch.setenv("SUPABASE_ACCESS_TOKEN", "sbp_owners_own")
    house = {"SUPABASE_ACCESS_TOKEN": "sbp_house_token", "SUPABASE_DB_PASSWORD": "db-pass"}
    code, out, _err = run("projects list", SUPABASE, door=READ, secrets=house, binary=str(fake_aws))
    seen = json.loads(out)
    assert code == 0 and seen["argv"] == ["projects", "list"]
    assert seen["env"] == {"SUPABASE_ACCESS_TOKEN": "sbp_house_token", "SUPABASE_DB_PASSWORD": "db-pass",
                           "DO_NOT_TRACK": "1"}
    code, _out, err = run("projects list", SUPABASE, door=READ, secrets={}, binary=str(fake_aws))
    assert code == 1 and "/plugin call supabase.set" in err
    assert "sbp_house_token" not in audit_file.read_text() and "db-pass" not in audit_file.read_text()


def test_the_supabase_card_change_is_the_owners_line():
    """source: spec proposals/stack.md S2 — change runs only on the owner's approve; destroy is not on the card"""
    from xlii.plugin import Plugin

    manifest = Plugin(id="supabase").manifest()
    assert manifest is not None and {a.id for a in manifest.actions} == {"set", "read", "change"}
    assert manifest.needs_plan(manifest.get_action("change"))
    assert not manifest.needs_plan(manifest.get_action("read"))


# --------------------------------------------------------------------------- #
#  S3: Cloudflare (wrangler)
# --------------------------------------------------------------------------- #

def _cf(line):
    from xlii.stack_cloudflare import CLOUDFLARE

    return stack_cli.parse(line, CLOUDFLARE)


def test_cloudflare_calls_are_sorted_by_their_path_and_verb():
    """source: spec proposals/stack.md S3 — the table sorts a fixed list from wrangler 4.158's own help; an unknown call is change"""
    table = {
        "whoami": READ, "deployments list": READ, "d1 list --json": READ, "d1 info shop": READ,
        "kv namespace list": READ, "kv key list --namespace-id abc": READ, "r2 bucket list": READ,
        "secret list": READ, "secrets-store secret list --store-id s": READ, "d1 time-travel info shop": READ,
        "deploy": CHANGE, "versions deploy": CHANGE, "rollback": CHANGE, "kv key put k v --namespace-id abc": CHANGE,
        "d1 migrations apply shop --remote": CHANGE, "r2 bucket create media": CHANGE,
        "r2 bucket cors set media --file x": CHANGE, "kv key get k --namespace-id abc": CHANGE,
        "r2 object get media/a.png": CHANGE, "frobnicate widgets": CHANGE,
        "delete my-worker": DESTROY, "d1 delete shop": DESTROY, "d1 execute shop --command 'select 1'": DESTROY,
        "d1 export shop --output x.sql": DESTROY, "secret put API_KEY": DESTROY, "pages secret put K": DESTROY,
        "versions secret put K": DESTROY, "secrets-store secret get --store-id s": DESTROY,
        "hyperdrive create db --connection-string x": DESTROY, "cert upload --name c": DESTROY,
        "containers ssh app": DESTROY, "queues purge q": DESTROY, "r2 bucket cors delete media": DESTROY,
        "workflows instances terminate wf i": DESTROY, "queues consumer remove q w": DESTROY,
    }
    assert {line: _cf(line).tier for line in table} == table
    assert _cf("delete my-worker").operation == "delete"


def test_cloudflare_logins_local_servers_and_streams_are_refused():
    """source: spec proposals/stack.md S3 — wrangler login is refused, and so are auth (it prints the token), dev, tail and tunnel run"""
    for line in ("login", "auth token", "logout", "dev", "tail my-worker", "init app", "types",
                 "pages dev", "tunnel run t", "tunnel quick-start", "containers build .",
                 "d1 migrations create shop add", "deploy --profile other", "deploy --cwd /etc",
                 "deploy --env-file ~/.env", "--version"):
        with pytest.raises(StackRefused):
            _cf(line)
    assert _cf("wrangler whoami").words == ("whoami",)


def test_cloudflare_runs_on_the_house_token_and_never_the_owners(fake_aws, audit_file, monkeypatch):
    """source: invariant the house's Cloudflare token reaches wrangler by environment, the owner's own CLOUDFLARE_*, CF_* and WRANGLER_* never; metrics off"""
    from xlii.stack_cloudflare import CLOUDFLARE

    fake_aws.write_text(fake_aws.read_text().replace("k.startswith('AWS_')",
                                                     "k.startswith(('CLOUDFLARE_', 'CF_', 'WRANGLER_'))"))
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "owners-own")
    monkeypatch.setenv("CF_API_KEY", "legacy-global-key")
    monkeypatch.setenv("WRANGLER_LOG", "debug")
    house = {"CLOUDFLARE_API_TOKEN": "house-token", "CLOUDFLARE_ACCOUNT_ID": "0123456789abcdef0123456789abcdef"}
    code, out, _err = run("whoami", CLOUDFLARE, door=READ, secrets=house, binary=str(fake_aws))
    seen = json.loads(out)
    assert code == 0 and seen["argv"] == ["whoami"]
    assert seen["env"] == {"CLOUDFLARE_API_TOKEN": "house-token",
                           "CLOUDFLARE_ACCOUNT_ID": "0123456789abcdef0123456789abcdef",
                           "WRANGLER_SEND_METRICS": "false"}
    assert "house-token" not in audit_file.read_text()


def test_the_cloudflare_card_change_is_the_owners_line():
    """source: spec proposals/stack.md S3 — change runs only on the owner's approve; destroy is not on the card"""
    from xlii.plugin import Plugin

    manifest = Plugin(id="cloudflare").manifest()
    assert manifest is not None and {a.id for a in manifest.actions} == {"set", "read", "change"}
    assert manifest.needs_plan(manifest.get_action("change"))
    assert not manifest.needs_plan(manifest.get_action("read"))


# --------------------------------------------------------------------------- #
#  S4: GitHub (gh)
# --------------------------------------------------------------------------- #

def _gh(line):
    from xlii.stack_github import GITHUB

    return stack_cli.parse(line, GITHUB)


def test_github_calls_are_sorted_and_every_merge_is_destroy():
    """source: spec proposals/stack.md S4 — gh api by method, every merge, secret, key and visibility destroy; an unknown call is change"""
    table = {
        "repo list": READ, "pr list -R o/r": READ, "pr view 5 -R o/r --json title": READ, "pr checks 5 -R o/r": READ,
        "run view 9 -R o/r --log-failed": READ, "secret list -R o/r": READ, "search repos xlii": READ,
        "status": READ, "ruleset list -R o/r": READ, "repo deploy-key list -R o/r": READ, "api user": READ,
        "api repos/o/r/pulls --paginate": READ, "api -X GET search/issues -f q=x": READ,
        "api graphql -f query='query{viewer{login}}'": READ,
        "issue create -R o/r --title t --body b": CHANGE, "issue close 3 -R o/r": CHANGE,
        "label create bug -R o/r": CHANGE, "run cancel 1 -R o/r": CHANGE, "repo unarchive o/r": CHANGE,
        "repo edit o/r --description d": CHANGE, "api repos/o/r/issues -f title=x": CHANGE,
        "workflow run test.yml -R o/r -f x=1": CHANGE, "repo frob o/r": CHANGE,
        "pr merge 5 -R o/r --squash": DESTROY, "api -X PUT repos/o/r/pulls/5/merge": DESTROY,
        "api repos/o/r/merges -f base=main -f head=dev": DESTROY, "issue delete 3 -R o/r": DESTROY,
        "repo archive o/r": DESTROY, "repo delete o/r --yes": DESTROY, "secret set K -R o/r --body v": DESTROY,
        "secret delete K -R o/r": DESTROY, "ssh-key add k.pub": DESTROY, "repo deploy-key add k.pub -R o/r": DESTROY,
        "repo edit o/r --visibility public": DESTROY, "api -XPATCH repos/o/r -f visibility=public": DESTROY,
        "api --method=PUT repos/o/r/contents/a.txt -f message=m": DESTROY,
        "api -X PATCH repos/o/r/git/refs/heads/main -f sha=abc -F force=true": DESTROY,
        "api -X PUT repos/o/r/collaborators/someone": DESTROY, "api -X DELETE repos/o/r/labels/x": DESTROY,
        "api graphql -f query='mutation{deleteRef(input:{refId:\"x\"}){clientMutationId}}'": DESTROY,
    }
    assert {line: _gh(line).tier for line in table} == table
    assert _gh("pr merge 5 -R o/r").operation == "merge"


def test_github_names_a_billed_ci_run_on_the_owners_line():
    """source: owner 2026-10-24 "$100 from github last month" — workflow run, run rerun and pr create say they start a billed CI run"""
    for line in ("workflow run test.yml -R o/r", "run rerun 123 -R o/r", "pr create -R o/r --base main --head dev",
                 "api repos/o/r/actions/workflows/t.yml/dispatches -f ref=dev"):
        call = _gh(line)
        assert call.tier == CHANGE and "billed CI run" in allowed(call, READ), line
    assert "billed" not in allowed(_gh("issue create -R o/r --title t --body b"), READ)


def test_github_login_aliases_clones_and_local_files_are_refused():
    """source: spec proposals/stack.md S4 — gh auth is refused, and so are aliases and extensions, clones, the browser and a file read here"""
    for line in ("auth status", "auth token", "co 5", "my-alias", "extension install x", "config set editor vim",
                 "browse", "codespace ssh", "pr checkout 5", "repo clone o/r", "run watch 1", "release download v1",
                 "pr list --web", "pr checks 5 --watch", "repo fork o/r --clone", "repo create x --source . --push",
                 "issue create -F body.md -R o/r", "issue create --body-file b.md", "variable set X -f .env",
                 "api repos/o/r/issues -F body=@/etc/passwd", "api --input x.json repos/o/r",
                 "api user --hostname ghe.example.com", "api", "pr"):
        with pytest.raises(StackRefused):
            _gh(line)
    assert _gh("gh repo list").words == ("repo", "list")


def test_github_runs_on_the_house_token_away_from_any_clone(fake_aws, audit_file, monkeypatch, tmp_path):
    """source: invariant the house's GitHub token reaches gh by environment with an empty config of its own, run from / — the owner's GH_*, GITHUB_*, GIT_* and gh login never"""
    from xlii import stack_github
    from xlii.stack_github import GITHUB

    fake_aws.write_text(fake_aws.read_text()
                        .replace("k.startswith('AWS_')", "k.startswith(('GH_', 'GITHUB_', 'GIT_'))")
                        .replace("'env':", "'cwd': os.getcwd(), 'env':"))
    monkeypatch.setattr(stack_github, "config_dir", lambda: str(tmp_path / "gh-config"))
    monkeypatch.setenv("GH_TOKEN", "owners-own")
    monkeypatch.setenv("GITHUB_TOKEN", "owners-other")
    monkeypatch.setenv("GIT_DIR", "/home/someone/lab/.git")
    code, out, _err = run("repo list", GITHUB, door=READ, secrets={"GH_TOKEN": "house-token"}, binary=str(fake_aws))
    seen = json.loads(out)
    assert code == 0 and seen["argv"] == ["repo", "list"] and seen["cwd"] == os.path.abspath(os.sep)
    assert seen["env"] == {"GH_TOKEN": "house-token", "GH_CONFIG_DIR": str(tmp_path / "gh-config"),
                           "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "GH_PAGER": "cat",
                           "GH_SPINNER_DISABLED": "1"}
    code, _out, err = run("repo list", GITHUB, door=READ, secrets={}, binary=str(fake_aws))
    assert code == 1 and "/plugin call github.set" in err
    assert "house-token" not in audit_file.read_text()


def test_the_github_card_change_is_the_owners_line():
    """source: spec proposals/stack.md S4 — change runs only on the owner's approve; destroy is not on the card"""
    from xlii.plugin import Plugin

    manifest = Plugin(id="github").manifest()
    assert manifest is not None and {a.id for a in manifest.actions} == {"set", "read", "change"}
    assert manifest.needs_plan(manifest.get_action("change"))
    assert not manifest.needs_plan(manifest.get_action("read"))


# --------------------------------------------------------------------------- #
#  S5: named accounts — several keys per card
# --------------------------------------------------------------------------- #

def test_a_named_account_stores_beside_the_default_and_a_bad_name_writes_nothing(fake_vault):
    """source: owner 2026-11-09 "what if,,, i have multiple keys?… how would i store more than one?" """
    from xlii.plugin import Plugin
    from xlii.plugin_form import apply_param_stores
    from xlii.vault import Vault

    action = Plugin(id="github").manifest().get_action("set")
    assert apply_param_stores("github", action, {"GH_TOKEN": "house-default"}) == ["github.GH_TOKEN"]
    assert apply_param_stores("github", action, {"GH_TOKEN": "sample-org-token", "account": "Sample-Org"}) == \
        ["github@sample-org.GH_TOKEN"]
    with pytest.raises(ValueError):
        apply_param_stores("github", action, {"GH_TOKEN": "x", "account": "../etc"})
    vault = Vault.unlock(create_if_missing=False)
    assert vault.get("github") == {"GH_TOKEN": "house-default"}
    assert vault.get("github@sample-org") == {"GH_TOKEN": "sample-org-token"}
    assert stack_cli.accounts("github") == ["sample-org"]


def test_the_call_picks_its_account_by_name_or_by_its_repo_owner(fake_vault, fake_aws, audit_file, monkeypatch,
                                                                  tmp_path):
    """source: owner 2026-11-09 "Yeah, you can build the named account things now" — named, then -R owner when held, else the default"""
    from xlii import stack_github
    from xlii.stack_github import GITHUB
    from xlii.vault import Vault

    monkeypatch.setattr(stack_github, "config_dir", lambda: str(tmp_path / "gh-config"))
    fake_aws.write_text(fake_aws.read_text().replace("k.startswith('AWS_')", "k == 'GH_TOKEN'"))
    vault = Vault.unlock(create_if_missing=True)
    vault.set("github", "GH_TOKEN", "house-default")
    vault.set("github@sample-org", "GH_TOKEN", "sample-org-token")
    vault.save()

    def token(line, **kw):
        code, out, err = run(line, GITHUB, door=READ, binary=str(fake_aws), **kw)
        assert code == 0, err
        return json.loads(out)["env"]["GH_TOKEN"]

    assert token("pr list -R sample-org/site") == "sample-org-token"
    assert token("pr list -R xlii-computer/xlii-lab") == "house-default"   # not held: the default runs it
    assert token("api user", account="sample-org") == "sample-org-token"
    code, _out, err = run("api user", GITHUB, door=READ, account="nobody", binary=str(fake_aws))
    assert code == 1 and "/plugin call github.set account=nobody" in err and "held: sample-org" in err
    rows = [json.loads(r) for r in audit_file.read_text().splitlines()]
    assert rows[0]["account"] == "sample-org" and "account" not in rows[1]
    assert "sample-org-token" not in audit_file.read_text()


def test_the_owners_line_names_the_account_it_was_asked_on():
    """source: invariant a change or destroy line proposed on a named account runs on that same account"""
    call = _gh("pr merge 4 -R sample-org/site")
    assert "xlii stack destroy 'github@sample-org pr merge 4 -R sample-org/site'" in allowed(call, READ, "sample-org")
    call = _gh("issue create -R sample-org/site --title t --body b")
    assert "/play github change account=sample-org command=" in allowed(call, READ, "sample-org")
    assert "account=" not in allowed(call, READ)


def test_every_stack_card_takes_an_account_on_set_read_and_change():
    """source: spec proposals/stack.md S5 — one account param per action, the set's marks where its stores go"""
    from xlii.plugin import Plugin

    for card in ("aws", "supabase", "cloudflare", "github"):
        manifest = Plugin(id=card).manifest()
        assert manifest.get_action("set").params["account"].account, card
        for action in ("read", "change"):
            spec = manifest.get_action(action)
            assert "account" in spec.params and "--account=${account}" in spec.argv, (card, action)
