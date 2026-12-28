"""AWS for the stack seat (proposals/stack.md S1; was proposals/aws.md A0).

``<service> <operation> [args…]`` sorted into read · change · destroy. Reads
that hand back a secret, every credential or permission verb, every domain
verb past a look and every remote-exec verb are destroy, though most delete
nothing: one call gives the agent more power or a shell on a box. The key is
an IAM user of the house's own (vault namespace ``aws``); ``~/.aws`` and the
owner's ``AWS_*`` variables never reach the child."""

from __future__ import annotations

import os
import re
from typing import Mapping

from xlii.stack_cli import CHANGE, DESTROY, READ, Call, Provider, StackRefused

KEY_ID = "AWS_ACCESS_KEY_ID"
SECRET = "AWS_SECRET_ACCESS_KEY"
REGION = "AWS_REGION"
DEFAULT_REGION = "us-east-2"

_READ_PREFIXES = ("describe-", "list-", "get-", "lookup-", "search-", "batch-get-", "head-",
                  "test-dns-answer", "check-domain-")
_DESTROY_PREFIXES = ("terminate-", "delete-", "revoke-", "deregister-", "detach-", "disassociate-",
                     "remove-", "disable-", "cancel-", "purge-", "release-", "stop-", "transfer-",
                     "reject-", "close-", "leave-", "schedule-key-deletion")
# reads that hand back a secret: a password, a key, a token, decrypted data
_SECRET_READS = {
    ("secretsmanager", "get-secret-value"), ("ssm", "get-parameter"), ("ssm", "get-parameters"),
    ("ssm", "get-parameters-by-path"), ("ssm", "get-parameter-history"), ("kms", "decrypt"),
    ("ecr", "get-login-password"), ("ecr", "get-authorization-token"), ("ec2", "get-password-data"),
    ("lightsail", "get-instance-access-details"), ("sts", "get-session-token"),
    ("sts", "get-federation-token"), ("rds", "generate-db-auth-token"),
    ("cognito-identity", "get-credentials-for-identity"), ("codeartifact", "get-authorization-token"),
    ("route53domains", "retrieve-domain-auth-code"), ("iam", "get-credential-report"),
}
# services where anything but a look is power over the account: who may do
# what (iam, sts, organizations), the account itself, and the domains
_POWER_SERVICES = {"iam", "sts", "organizations", "account", "sso-admin", "identitystore",
                   "route53domains", "kms", "secretsmanager"}
# a shell on a box, or a key that opens one
_REMOTE_EXEC = {
    ("ssm", "send-command"), ("ssm", "start-session"), ("ssm", "start-automation-execution"),
    ("ecs", "execute-command"), ("ec2-instance-connect", "send-ssh-public-key"),
    ("ec2-instance-connect", "ssh"), ("ec2", "import-key-pair"), ("ec2", "create-key-pair"),
    ("lightsail", "download-default-key-pair"), ("lightsail", "create-key-pair"),
}
# the CLI's own setup, never the seat's to touch
_REFUSED_SERVICES = {"configure", "login", "logout", "sso", "history", "help"}
# flags that move the call off the house's identity, off TLS, or onto local files
_REFUSED_FLAGS = {"--profile", "--endpoint-url", "--no-verify-ssl", "--ca-bundle", "--debug",
                  "--region", "--output", "--cli-input-json", "--cli-input-yaml", "--cli-binary-format",
                  "--no-sign-request", "--cli-auto-prompt", "--query-file"}
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def tier_of(service: str, operation: str, args: tuple[str, ...] = ()) -> str:
    """read · change · destroy for one operation."""
    svc, op = service.lower(), operation.lower()
    if (svc, op) in _SECRET_READS or (svc, op) in _REMOTE_EXEC:
        return DESTROY
    if svc == "s3":                                    # the high-level s3 commands
        if op == "ls":
            return READ
        return DESTROY if op in ("rm", "rb") or "--delete" in args else CHANGE
    if svc == "route53" and op == "change-resource-record-sets":
        return DESTROY if "DELETE" in " ".join(args).upper() else CHANGE
    if op.startswith(_READ_PREFIXES):
        return READ
    if svc in _POWER_SERVICES:
        return DESTROY
    if op.startswith(_DESTROY_PREFIXES):
        return DESTROY
    return CHANGE


def parse_words(words: list[str]) -> Call:
    if len(words) < 2:
        raise StackRefused("name a service and an operation: `ec2 describe-instances`")
    service, operation, args = words[0].lower(), words[1].lower(), tuple(words[2:])
    if service in _REFUSED_SERVICES:
        raise StackRefused(f"`aws {service}` is the CLI's own setup — never the seat's")
    if not _NAME.match(service) or not _NAME.match(operation):
        raise StackRefused("a service and an operation are lowercase words: `ec2 describe-instances`")
    for arg in args:
        flag = arg.split("=", 1)[0]
        if flag in _REFUSED_FLAGS:
            raise StackRefused(f"{flag} is set by the card, never by the call")
        if "file://" in arg or "fileb://" in arg:
            raise StackRefused("a file:// value reads a local file — pass the value itself")
    return Call("aws", (service, operation, *args), tier_of(service, operation, args), operation,
                f"{service} {operation}")


def key_env(secrets: Mapping[str, str]) -> dict[str, str]:
    key_id, secret = str(secrets.get(KEY_ID) or "").strip(), str(secrets.get(SECRET) or "").strip()
    if not key_id or not secret:
        raise StackRefused("no AWS key in the vault — run the card's set: /plugin call aws.set "
                           "(the IAM user's access key id and secret)")
    return {KEY_ID: key_id, SECRET: secret,
            "AWS_DEFAULT_REGION": str(secrets.get(REGION) or "").strip() or DEFAULT_REGION}


AWS = Provider(
    name="aws",
    binary="aws",
    parse=parse_words,
    key_env=key_env,
    drop_prefixes=("AWS_",),
    fixed_env={"AWS_SHARED_CREDENTIALS_FILE": os.devnull, "AWS_CONFIG_FILE": os.devnull,
               "AWS_PAGER": "", "AWS_CLI_AUTO_PROMPT": "off", "AWS_EC2_METADATA_DISABLED": "true"},
    extra_argv=("--output", "json"),
    install_hint="AWS CLI v2, from awscli.amazonaws.com",
)
