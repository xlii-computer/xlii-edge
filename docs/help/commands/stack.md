# xlii stack

`xlii stack` is the owner's side of the **stack** seat's cards: other people's
stacks (AWS, Supabase, Cloudflare and GitHub) through their own
CLIs, on keys of the house's own (proposals/stack.md). The seat reads with a
card at once and proposes changes for your approve. Anything destroy-tier runs
only here.

```
xlii stack status
xlii stack destroy "aws ec2 terminate-instances --instance-ids i-0abc"
xlii stack destroy "supabase projects delete abcd1234 --yes"
xlii stack destroy "cloudflare delete my-worker"
xlii stack destroy "github pr merge 12 -R owner/repo --squash"
xlii stack destroy "github@sample-org pr merge 4 -R sample-org/site"
```

- **status** shows each stack CLI: whether it is installed, every key the
  vault holds for it — the default and each named account (for AWS its last
  four characters and the region) — and who AWS says each key is
  (`sts get-caller-identity`).
- **destroy "<cli> <call>"** runs one call of any tier, the only door for
  destroy-tier ones: terminate, delete, revoke, stop, and anything that hands
  out a credential, a permission or a shell (`iam …`, `sts assume-role`,
  `ssm send-command`, `route53domains …`; on GitHub, every merge). It needs a terminal, asks for your
  admin secret fresh (`/admin set-key` sets one), then makes you type the
  operation back. A seat never reaches it.

Store a key with `/plugin subscribe <card>` and `/plugin call <card>.set`; the
secret goes through the form to the vault. A second key for the same card is a
named account: `/plugin call <card>.set account=<name>`, and `<card>@<name>`
in a destroy line runs on it. Every call and refusal is a line in
`~/.xlii/stack-audit.jsonl`.
