---
id: aws
name: AWS CLI
style: instrument
description: The AWS CLI on the house's own IAM identity — store its access key here (set), then read runs any look (describe, list, get) at once and change runs on the owner's approve; destroy-tier calls (terminate, delete, revoke, stop, anything that grants a credential or a shell) are refused here and run only from the owner's terminal (xlii stack destroy); the owner's own ~/.aws never reaches it
categories: [cloud, infrastructure, aws, instrument]
effect: external-write
trust: subscription
risk: act
plan: false
untrusted_label: an AWS API's answer
probe:
  binary: aws
transport:
  kind: argv
actions:
  - id: set
    description: Store the house's IAM access key (an IAM user of its own — never root, never yours) and its region in the vault
    risk: act
    params:
      account: {account: true, form: true, default: "", description: "Which account this key is for (e.g. sample-org, or a client's name) — blank for the default; a call picks it with account=NAME"}
      AWS_ACCESS_KEY_ID: {store: true, required: true, description: "The IAM user's access key id (AKIA…)"}
      AWS_SECRET_ACCESS_KEY: {secret: true, store: true, required: true, description: "The access key's secret"}
      AWS_REGION: {store: true, default: "us-east-2", description: "The region calls go to (us-east-2 is Ohio)"}
    output: raw
  - id: read
    description: One look at the account — describe-*, list-*, get-* and the like, sorted by code before it runs; a call that would change or destroy anything is refused with the line that runs it; output is JSON, cut at 16,000 characters (narrow with --filters, --max-items, --query)
    risk: observe
    untrusted_output: true
    output: interpret
    timeout: 130
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.stack", "read", "--cli=aws", "--command=${command}", "--by=${XLII_SEAT}", "--account=${account}"]
    params:
      command: {required: true, description: "service operation [args] — e.g. ec2 describe-security-groups --group-ids sg-0abc"}
      account: {default: "", description: "Which stored account runs it (blank: the default)"}
  - id: change
    description: One call that changes the account and can be undone (authorize an ingress rule, create a snapshot, start an instance, add a DNS record) — the owner's approve runs it; destroy-tier calls are refused here too
    risk: act
    plan: true
    untrusted_output: true
    output: interpret
    timeout: 130
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.stack", "change", "--cli=aws", "--command=${command}", "--by=${XLII_SEAT}", "--account=${account}"]
    params:
      command: {required: true, description: "service operation [args] — e.g. ec2 create-snapshot --volume-id vol-0abc --description before-update"}
      account: {default: "", description: "Which stored account runs it (blank: the default)"}
---

# AWS CLI

The stack seat's AWS hands (proposals/stack.md). Every call is sorted **by code**
before anything runs, never by the seat:

- **read:** describe, list, get, … runs at once.
- **change:** alters the account and can be undone. It runs on the owner's
  approve: a seat proposes `/play aws change command=…`, the owner approves it
  on the face or types it.
- **destroy:** terminate, delete, revoke, stop, and every call that hands
  out a credential, a permission or a shell (`iam …`, `sts assume-role`,
  `ssm send-command`, `route53domains …`). Never here: the owner runs it from
  their own terminal with `xlii stack destroy "aws <call>"`, after the admin secret
  and the operation typed back.

An operation the table does not know counts as a change. `--profile`,
`--endpoint-url`, `--region`, `--output`, `--debug`, `--no-verify-ssl` and
`file://` values are refused; the card sets region and output itself.

**The key.** Give the house its own IAM user, never root and never your own
login: in the console, IAM → Users → Create user (no console access), attach
**SecurityAudit** and **ViewOnlyAccess**, then Security credentials → Create
access key. Store it with `/plugin call aws.set`; the secret goes through the form,
straight to the vault. A change needs the permission on that user too, so add
narrow policies (a DNS-records-only one for your hosted zones, snapshots) as
the jobs need them. The `aws` program gets this key and nothing else: your own
`~/.aws` files and `AWS_*` variables never reach it.

Every call and every refusal is a line in `~/.xlii/stack-audit.jsonl` (the
secret-looking values redacted); AWS keeps its own record in CloudTrail.
