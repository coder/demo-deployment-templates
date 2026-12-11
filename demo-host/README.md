# Demo deployment template

## No remote backend

This directory is published as a Coder deployment template. It must not use a
shared remote backend.

The managing Coder instance stores the authoritative Terraform state in each
deployment record and carries that state between builds. A second backend would
create competing owners for the same demo host, target group, and listener rule,
with a risk of orphaning or double-deleting resources.

Do not apply it against an existing managed demo.

All resources in this template are Tier 3 deployment-owned resources. The
ownership contract in DemoBuilder (`docs/ownership-contract.md`) has the
complete boundary and teardown rules.

## What a demo host runs

One docker compose project on the host, started by `user-data.sh.tftpl`:

| Service | Image | Reached at |
|---|---|---|
| `database` | `postgres:16` | compose network only |
| `gitea` | `gitea/gitea:1.27.3-rootless`, SQLite in a named volume | `https://gitea--<ns>.demos.cdrsandboxes.com` (target group `dbz-<ns>-git`, port 3000) |
| `gitea-runner` | `gitea/runner:6.2.0` | compose network only; starts job containers on the host's Docker |
| `coder` | `ghcr.io/coder/coder:<coder_version>` | `https://coder--<ns>.demos.cdrsandboxes.com` and `*--apps--<ns>` (target group `dbz-<ns>`, port 7080) |

The rootless Gitea image is used because the standard image always starts
OpenSSH under s6. Gitea has SSH, registration and the update checker disabled,
migrations limited to GitHub hosts, and Actions enabled for the seeded
workflows only.

Boot order is Postgres and Gitea, then the Gitea bootstrap and runner, then Coder:

1. Create the Gitea administrator `gitea-admin` (`gitea-admin@cdrsandboxes.com`)
   with the Gitea CLI. Its password is the `gitea_admin_password` parameter,
   which DemoBuilder derives per demo and uses to seed Gitea. It is a service
   credential, not a presenter credential. When the parameter is empty, as for
   a deployment created by hand in the manager, the host generates a random
   password that nobody holds.
2. Create a confidential Gitea OAuth2 application `coder` owned by
   `gitea-admin`, with the redirect URI
   `https://coder--<ns>.demos.cdrsandboxes.com/external-auth/gitea/callback`.
3. Write Coder's external auth provider `gitea` (`CODER_EXTERNAL_AUTH_0_*`) to
   `/opt/coder/coder.env` (mode 0600) and start Coder. Browsers authorize on the
   public Gitea host; Coder exchanges and validates tokens at
   `http://gitea:3000` over the compose network. The provider regex matches the
   Gitea host, so Coder's Git credential helper answers for
   `git clone https://gitea--<ns>...` inside workspaces after the user links
   their account once.
4. Generate a runner registration token with the Gitea CLI, write it to
   `/opt/coder/runner.env` (mode 0600), and start `gitea-runner`. A failure
   here logs `RUNNER_FAILED` and leaves Gitea and Coder up; the DemoBuilder
   seed then reports the missing runner.

## Gitea Actions

The runner registers with the label `coder-agent` and runs each job in an
`alpine:3.22` container on the `coder_default` compose network, so jobs reach
Coder at `http://coder:7080` and the Gitea API at `http://gitea:3000/api/v1`.
Jobs never get the Docker socket (`docker_host: "-"`). The runner itself
mounts it, which is the same host access the `coder` container already has.

Gitea runs workflows only from `.gitea/workflows` (`WORKFLOW_DIRS`), where the
seed commits its own. The imported repositories' `.github/workflows` stay
inert: no runner serves their labels, and importing them does not authorize
their CI.

[`seed/gitea-actions.yaml`](seed/gitea-actions.yaml) is what DemoBuilder sets
up on top: for every imported repository it enables Actions and commits
[`coder-agent-on-assign.yaml`](seed/gitea-actions/coder-agent-on-assign.yaml),
and on the Gitea organization it sets an owner Coder token and the Coder URLs
as Actions secrets and variables. When an issue is assigned to an agent
persona (`dev`), the workflow creates a Coder Agents chat owned by that user
(`POST /api/v2/chats` with `owner_id`) and comments the chat link on the
issue. The chat uses the assignee's linked Gitea external auth to push and
open the pull request.

Any workflow in those repositories can read that token, so anyone who can push
a workflow to `.gitea/workflows`, including `dev` and agents acting as `dev`,
can act as a Coder owner on the demo.

Secrets are never traced into `/var/log/demobuilder-bootstrap.log`. The Gitea
administrator password is still visible to anyone who can read the
deployment's build parameters in the manager, its Terraform state, or the
instance user data.

The access URL and the Gitea URL share the namespace token. DemoBuilder derives
the Gitea URL by replacing `coder--` with `gitea--` in the access URL; the
`gitea_url` metadata item and output carry the same value.
