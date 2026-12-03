# ci

Reusable GitHub Actions workflows for Barlito projects: Docker release, CI gate, Swarm deploy and rollback, image scan, compose check, PHP CI, Dependabot auto-merge.

The workflows only do the generic plumbing (tag guard, SSH, registry login, image checks, concurrency, environment). Everything project-specific lives in `make` targets of the consumer repository: **make is the contract**, whatever the language.

## Usage

```yaml
jobs:
  deploy:
    uses: barlito/ci/.github/workflows/swarm-deploy.yaml@v1
```

`v1` is a floating major tag moved by `promote.yaml` to every non-prerelease `v1.x.y` release. Pin an exact version (`@v1.2.3`) only temporarily.

| Workflow | Caller trigger | Caller permissions |
|---|---|---|
| `docker-release.yaml` | `release: [published]` | `contents: read`, `packages: write` |
| `require-ci.yaml` | `workflow_call` job, before a release or a deploy | `actions: read` (on that job only) |
| `swarm-deploy.yaml` | `workflow_dispatch`, run with `--ref vX.Y.Z` | `contents: read`, `deployments: write` |
| `swarm-rollback.yaml` | `workflow_dispatch` on the default branch | `contents: read`, `deployments: write` |
| `image-scan.yaml` | any | `contents: read`, `security-events: write` |
| `docker-check.yaml` | `pull_request` | `contents: read` |
| `php-ci.yaml` | `pull_request`, `push` | `contents: read` |
| `dependabot-auto-merge.yaml` | `pull_request` | `contents: write`, `pull-requests: write`, `actions: write`, `checks: read`, `statuses: read` |

A caller must grant at least the permissions of the workflow it calls, even when a step ends up skipped (the SARIF upload of `image-scan` on a private repository, for example).

## Consumer contract

Prerequisites:

- GitHub releases tagged `vX.Y.Z[-suffix]` on the default branch.
- A `Dockerfile` with named targets.
- A `docker-compose-prod.yml` that uses `${TAG}` for images and `<name>_${CONFIG_VERSION}` for Swarm configs. `CONFIG_VERSION` is computed and exported by the consumer `Makefile` (a hash of the config files, for example).

### Make targets

| Target | Required | Called by | Semantics |
|---|---|---|---|
| `deploy.prod` | yes | `swarm-deploy` (`full: true`) | Full `docker stack deploy`, idempotent, creates the stack on first deploy, never `stack rm`, fails if not converged |
| `deploy.update` | yes (may alias `deploy.prod` for a simple stack) | `swarm-deploy` (`full: false`) | Rolling image update: backup, drain, update, migrate, assert, smoke, prune as needed |
| `rollback` | if `swarm-rollback` is used | `swarm-rollback` | `TAG=` required, `RESTORE=` optional |
| `deploy.recover` | no | `swarm-deploy` and `swarm-rollback` when make fails, times out or is cancelled | Restore a sane state (rescale workers...); skipped if missing |
| `deploy.ci`, `docker.undeploy.ci` | PHP | `php-ci` | CI stack |

Environment guaranteed to make (including `deploy.recover`): `DOCKER_HOST=ssh://...`, `TAG`, `RESTORE` (`swarm-rollback` only, possibly empty), the secrets listed in the `env-secrets` input (each must exist) and those listed in `optional-env-secrets` (exported empty when missing, so no sentinel value is needed for a not-yet-configured secret).

Only secrets are exported to make, never variables: a value make needs (a host name for example) must be a secret listed in `env-secrets` or `optional-env-secrets`. The allowlist is an export hygiene guarantee, not isolation: make runs in the same process tree as the job, which received every inherited secret.

`deploy.update` does not reapply environment variables nor networks: use a `full` deploy when they change.

PHP projects using the production rules of `php-make-rules` need castor: set `castor: true` on `swarm-deploy` and `swarm-rollback`.

### Variables and secrets

Set on the `production` environment of the consumer repository (repository level as a fallback):

| Kind | Name | Used by |
|---|---|---|
| variable | `SERVER_HOST` | deploy, rollback |
| secret | `SERVER_USERNAME`, `SERVER_PORT` | deploy, rollback |
| secret | `SERVER_HOST_KEY` (a `known_hosts` line of the server ed25519 key) | deploy, rollback |
| secret | `SSH_PRIVATE_KEY` | deploy, rollback |
| secret | `DOCKER_HUB_USERNAME`, `DOCKER_HUB_READ_ONLY_ACCESS_TOKEN` | deploy, rollback (login required when `images` is set, optional otherwise), php-ci |

`php-ci` has no environment: its `DOCKER_HUB_*` secrets must be set at repository level, otherwise the login is skipped.

The `production` environment deployment branch rule must allow the `v*` tags (deploy) and the default branch (rollback).

The release job has no environment: set `DOCKER_HUB_USERNAME` and `DOCKER_HUB_READ_WRITE_DELETE_ACCESS_TOKEN` at repository level for `docker-release`.

No server information is stored in this repository. Variables are printed in clear in the logs of public repositories, hence the server user, port and host key being secrets.

## Workflows

All of them take `secrets: inherit`; only the secrets named above are read.

### docker-release

Builds and pushes one image per target, tagged with the release tag. `latest` moves only for the highest stable tag of the repository, decided again right before it is moved. Runs are serialized per tag, so concurrent releases of different tags are all built.

| Input | Default | |
|---|---|---|
| `images` | required | JSON array of `{"name","target"}`, the first image is the main one |
| `context` | `.` | Build context |
| `dockerfile` | `Dockerfile` | Path relative to the repository root |
| `namespace` | `barlito` | Prepended to image names without a slash |
| `registry` | `docker.io` | |
| `cache` | `ghcr` | `ghcr`, `gha` or `none`. Unless `none`, the gha layer caches of `docker-check` are also read, see below |
| `platforms` | `linux/amd64` | |
| `build-args` | | Multiline `KEY=VALUE`, `APP_VERSION` is always added |
| `sbom`, `provenance` | `true` | |

Outputs: `tag`, and `digests` (JSON object mapping each target to its digest).

```yaml
name: release

on:
  release:
    types: [published]

permissions:
  contents: read
  packages: write

jobs:
  release:
    uses: barlito/ci/.github/workflows/docker-release.yaml@v1
    with:
      images: '[{"name":"my-app","target":"app"},{"name":"my-app-worker","target":"worker"}]'
    secrets: inherit
```

The builds also **read** the gha layer caches that `docker-check` writes on the default branch (scope `docker-check-<sha1 of dockerfile and context, 8 chars>-<target>`, the key is computed the same way in both workflows and `tests/gha-scope/run.sh` fails the lint when they diverge), in addition to the `ghcr` buildcache. It never writes them, needs no extra permission (`contents: read`, `packages: write`), and a missing scope is ignored. A release runs on a tag ref, and GitHub only lets a run restore the caches of its own ref and of the default branch ([restrictions for accessing a cache](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching#restrictions-for-accessing-a-cache)). The only writer of these scopes is `docker-check` on the default branch from a non-`pull_request*` run, so no cache that a pull request can write is ever read. Keep it that way: do not call `docker-check` with `cache-write: always` from other refs than the tests of this repository (such a cache is scoped to its own ref anyway, and a tag never reads it). The cache only helps once `docker-check` has run on the default branch with the same `dockerfile`, `context` and targets as the release.

### require-ci

Opt-in gate: waits until the listed workflows have a **successful** run on the exact commit of the tag being released or deployed. It is a separate reusable workflow that the caller puts in its own job and `needs:`, so the existing callers of `docker-release` and `swarm-deploy` are not affected: those two workflows did not change their permissions nor their inputs. A reusable workflow cannot get more permissions than its caller job grants, and reading the runs needs `actions: read` (also on private repositories): that permission is granted to the gate job only, the release and deploy jobs keep exactly `contents: read` + `packages: write` and `contents: read` + `deployments: write`. The gate runs before any build, registry login or SSH connection.

| Input | Default | |
|---|---|---|
| `workflows` | required | Space-separated workflow file names (`ci.yaml`), not paths |
| `sha` | commit of the caller ref | The tag commit for a release or a deploy; override only for tests |
| `timeout-minutes` | `20` | 1 to 50. Runs absent or unfinished after that fail the job |
| `poll-interval-seconds` | `30` | |
| `skip` | `false` | Emergency bypass: checks nothing, logs a `::warning::` and writes the job summary |

Rules: only runs of the `push`, `workflow_dispatch`, `schedule` and `pull_request` events whose `head_sha` is that commit count (a `pull_request` run on another merge sha is ignored). The latest run of each workflow decides (a rerun that fixes a failure turns it green, a rerun in progress is pending). A failed, cancelled, timed out or skipped latest run fails at once, a missing one is waited for. A merge made with `GITHUB_TOKEN` triggers no `push` run: dispatch the workflow on the default branch (`dispatch-after-merge` of `dependabot-auto-merge`, or `gh workflow run`), a `workflow_dispatch` run counts. The check does not verify that the commit belongs to the default branch.

Release, with or without `images` (the gate is the same, `images` only belongs to the release job):

```yaml
name: release

on:
  release:
    types: [published]

permissions: {}

jobs:
  require-ci:
    permissions:
      actions: read
    uses: barlito/ci/.github/workflows/require-ci.yaml@v1
    with:
      workflows: ci.yaml docker-check.yaml

  release:
    needs: require-ci
    permissions:
      contents: read
      packages: write
    uses: barlito/ci/.github/workflows/docker-release.yaml@v1
    with:
      images: '[{"name":"my-app","target":"app"}]'
    secrets: inherit
```

Deploy, with the emergency bypass exposed as an input of the caller (`swarm-rollback` is never gated: do not put a gate in front of it). Stacks without images (`images: ""`, `require-tag: false`) use the same two jobs with their own `with:`.

```yaml
name: deploy

on:
  workflow_dispatch:
    inputs:
      skip-ci-check:
        description: Emergency only, deploy without checking the CI of the tag
        type: boolean
        default: false

permissions: {}

jobs:
  require-ci:
    permissions:
      actions: read
    uses: barlito/ci/.github/workflows/require-ci.yaml@v1
    with:
      workflows: ci.yaml
      skip: ${{ inputs.skip-ci-check }}

  deploy:
    needs: require-ci
    permissions:
      contents: read
      deployments: write
    uses: barlito/ci/.github/workflows/swarm-deploy.yaml@v1
    with:
      images: barlito/my-app
    secrets: inherit
```

### swarm-deploy

Validates the tag and the images, opens an SSH connection to the server and runs `make deploy.update` (or `make deploy.prod` with `full: true`), then `make deploy.recover` in its own step when make fails, times out or is cancelled. `timeout-minutes` bounds the make step, the recovery step has its own 5 minutes.

| Input | Default | |
|---|---|---|
| `full` | `false` | Run `deploy.prod` instead of `deploy.update` |
| `environment` | `production` | GitHub environment of the job |
| `images` | | Space-separated image references without tag, each `<ref>:<TAG>` must exist |
| `env-secrets` | | Space-separated secret names exported to make |
| `optional-env-secrets` | | Space-separated secret names exported to make when they exist, exported empty otherwise (a `::notice::` names the missing ones) |
| `castor` | `false` | Install castor before running make |
| `submodules` | `true` | |
| `working-directory` | `.` | Directory where make runs |
| `target` | | Overrides the make target |
| `require-tag` | `true` | `false` only accepted without images |
| `timeout-minutes` | `20` | Timeout of the make step |

```yaml
name: deploy

on:
  workflow_dispatch:
    inputs:
      re-deploy:
        type: boolean
        default: false

permissions:
  contents: read
  deployments: write

jobs:
  deploy:
    uses: barlito/ci/.github/workflows/swarm-deploy.yaml@v1
    with:
      full: ${{ inputs.re-deploy }}
      images: barlito/my-app barlito/my-app-worker
      env-secrets: DB_PASSWORD APP_SECRET
      castor: true
    secrets: inherit
```

The deploy job declares the `environment`, so GitHub records a Deployment (tag, commit, run, status) for each run. Only the secrets listed in `env-secrets` and `optional-env-secrets` are exported to make.

Stacks without a build (`traefik-base`...) use `swarm-deploy` with `images: ""`, `require-tag: false` and a dedicated `target`, plus `docker-check`.

The Docker Hub login (`DOCKER_HUB_USERNAME` and `DOCKER_HUB_READ_ONLY_ACCESS_TOKEN`) is mandatory when `images` is set. With `images: ""` it is skipped with a `::notice::` when either secret is missing (pulls are then anonymous, subject to Docker Hub rate limits); when both are set it is done as usual. The same applies to `swarm-rollback`.

### swarm-rollback

Runs `make rollback TAG=<tag> [RESTORE=<restore>]`, only from the default branch. It shares its concurrency group with `swarm-deploy`.

Inputs: `tag` (required), `restore`, and the same `environment`, `images`, `env-secrets`, `optional-env-secrets`, `castor`, `submodules`, `working-directory`, `target` and `timeout-minutes` as `swarm-deploy`.

```yaml
name: rollback

on:
  workflow_dispatch:
    inputs:
      tag:
        type: string
        required: true
      restore-database:
        type: boolean
        default: false

permissions:
  contents: read
  deployments: write

jobs:
  rollback:
    uses: barlito/ci/.github/workflows/swarm-rollback.yaml@v1
    with:
      tag: ${{ inputs.tag }}
      restore: ${{ inputs.restore-database && '1' || '' }}
      images: barlito/my-app barlito/my-app-worker
      env-secrets: DB_PASSWORD APP_SECRET
      castor: true
    secrets: inherit
```

### image-scan

Builds an image and scans it with Trivy. Findings go to code scanning (SARIF) on public repositories, and to the job summary and log.

| Input | Default | |
|---|---|---|
| `dockerfile` | `Dockerfile` | Path relative to the repository root |
| `target` | | Build target, empty builds the last stage |
| `context` | `.` | |
| `severity` | `CRITICAL,HIGH` | |
| `ignore-unfixed` | `true` | |
| `trivyignore` | `.trivyignore` | Ignore file relative to the repository root, honored when it exists (the path with `.yaml` appended is also tried) |
| `fail-on-findings` | `false` | |

### docker-check

Builds the given targets without pushing and validates each compose file on its own: override files that only make sense merged need `docker stack config -c a -c b` in the caller.

| Input | Default | |
|---|---|---|
| `dockerfile` | `Dockerfile` | Path relative to the repository root |
| `targets` | | Space-separated build targets, empty skips the build |
| `context` | `.` | |
| `compose-files` | `docker-compose-prod.yml` | Space-separated |
| `compose-env` | | Multiline `KEY=VALUE` dummy values for interpolation |
| `cache-write` | `default-branch` | `default-branch`, `always` or `never`, see below |
| `cache-from` | `php-dev` | Space-separated extra gha cache scopes, read only |

The builds use a buildx gha layer cache (no extra permission, `contents: read` is enough). One scope per Dockerfile and target (`docker-check-<hash>-<target>`), `mode=max`, `ignore-error=true`. The cache is **read everywhere and written only on the default branch**, from a run that is not a `pull_request*` event: the caller must therefore also trigger `docker-check` on `push` to the default branch (or on a schedule) for the cache to ever be filled. Pull requests, forks included, can only read the cache of the default branch and of their own ref: GitHub scopes caches by ref, so a pull request cannot write into the default branch cache. `cache-from` lets the check reuse the base layers (system packages, PHP extensions) that `php-ci` writes under the `php-dev` scope when the Dockerfile base is shared; a missing scope is ignored. `cache-write: always` is reserved for the tests of this repository.

### php-ci

Starts the CI stack (`make deploy.ci`), runs every check then every test target, reports all failures, and always runs `make docker.undeploy.ci`.

| Input | Default | |
|---|---|---|
| `checks` | `cs_fixer.dry_run phpcs phpstan` | Space-separated make targets |
| `tests` | `phpunit` | Space-separated make targets |
| `castor` | `true` | |
| `cache-paths` | | Extra paths to cache, one per line |

### dependabot-auto-merge

Merges a Dependabot pull request once every other check of its head commit is green. It does **not** rely on native auto-merge or on required checks (neither exists on a free private repository): the job itself waits for the checks, then merges.

```yaml
name: dependabot-auto-merge

on: pull_request

permissions: {}

jobs:
  auto-merge:
    permissions:
      contents: write
      pull-requests: write
      actions: write
      checks: read
      statuses: read
    uses: barlito/ci/.github/workflows/dependabot-auto-merge.yaml@v1
    with:
      required-workflows: ci.yaml
      dispatch-after-merge: ci.yaml
```

| Input | Default | |
|---|---|---|
| `required-workflows` | required | Space-separated workflow files that must have a successful run on the head commit. A pull request without CI is never merged |
| `update-types` | `version-update:semver-patch` | Comma-separated. Add `version-update:semver-minor` to also merge minors (off by default) |
| `transitive-update-types` | | Comma-separated update types **also** allowed for transitive lock file changes. Empty means no exception: they follow `update-types` |
| `dispatch-after-merge` | | Space-separated workflow files dispatched on the default branch after the merge |
| `wait-timeout-minutes` | `30` | At most 50. On timeout nothing is merged and the job fails |
| `poll-interval-seconds` | `30` | |

How it decides:

- The job runs only when `github.actor` and the pull request author are both `dependabot[bot]`. The caller triggers on `pull_request`, never `pull_request_target`, and nothing from the pull request is checked out.
- `dependabot/fetch-metadata` reports the update type. Both the highest type and the type of **every** updated dependency must be in `update-types`, so a group with one minor is not merged by default, and neither is an update with no type (docker digest, git submodule).
- That metadata is only a first filter: Dependabot's commit YAML can be stale (patches announced while the lock file took a minor). The job then reads the changed files through the API, at the merge base and at the head SHA, and computes the update types itself. See [below](#what-the-diff-verification-accepts).
- On the exact head SHA it then polls check runs, commit statuses and workflow runs (the runs of the `push` event on the Dependabot branch count too), ignoring its own run. Anything pending or queued keeps it waiting, `success`, `skipped` and `neutral` are accepted, any other conclusion (failure, cancelled, timed out, a failed Trivy scan job) means no merge and a notice. Every workflow of `required-workflows` must also have at least one successful run. Two consecutive green looks are needed.
- The merge is `gh pr merge --squash --match-head-commit <sha>`: if Dependabot pushed again meanwhile, the merge is refused. The job has one concurrency group per pull request with `cancel-in-progress`.
- A merge made with `GITHUB_TOKEN` triggers no `push` workflow. `dispatch-after-merge` therefore runs `gh workflow run <file> --ref <default branch>` for each listed workflow, which requires `workflow_dispatch` in them and `actions: write`.

#### What the diff verification accepts

The head must be a single verified Dependabot commit that only modifies files of one ecosystem. Versions must be plain `X.Y.Z` (optional `v`) and go up. A `0.x` minor is a minor, not a patch. Anything else, including any error or any disagreement between the metadata, the commit text and the diff, is not merged and leaves a notice.

| Ecosystem | Files | What is compared |
|---|---|---|
| composer, npm | `composer.lock` / `package-lock.json` (v2, v3), with or without its manifest | Every package of the lock file (`packages` and `packages-dev`, or `packages`). The manifest may only change the version of dependencies that Dependabot names |
| github-actions | `.github/workflows/*.yaml`, `action.yaml` | `uses:` lines with a full `X.Y.Z` tag, or a commit SHA with a `# vX.Y.Z` comment (both tags are resolved through the API and must be these commits) |
| docker, docker-compose | Dockerfiles, compose files | `FROM` and `image:` lines whose tag is exactly `X.Y.Z`, without suffix or digest |
| others (git submodules, yarn, pnpm, pip...) | | Never merged |

Policy for lock files:

- Dependencies named by Dependabot and direct dependencies must be within `update-types`.
- Transitive changes must be too, by default. So a patch that drags a transitive minor (`symfony/polyfill-*`, `*-contracts`) is **not** merged. `transitive-update-types: version-update:semver-minor` relaxes this for transitive packages only. A major is never merged.
- An added or removed package, a moved origin (repository or registry host), or content that changes under the same version is not merged.

What it does not cover: only the workflows that exist on the commit are seen. List in `required-workflows` every workflow that matters (CI, lint, quality, scan), because one that is not listed and not yet started when the job looks is not waited for. An image scan with `fail-on-findings: false` never fails, so it does not block. The merge method must allow squash. The diff verification reads what the lock file declares, not the content of the packages. A tag is trusted to be what it says, and the files are compared with the merge base: a default branch that moved since is left to Git conflict detection.

### Dependabot runs

Runs of a `pull_request` triggered by Dependabot get a read-only `GITHUB_TOKEN` and only the Dependabot secrets, unless the workflow raises `permissions:`, which the caller above does. No secret is used here.

## Development

```bash
make lint   # actionlint + shellcheck, zizmor, SHA pinning check, auto-merge decision tests (needs jq and python3; set GH_TOKEN for zizmor online audits)
```

- Third-party actions are pinned by full commit SHA with a version comment; Dependabot groups their updates weekly. The lint images are pinned by digest in the `Makefile`.
- Each workflow has a `test-<name>.yaml` that calls it locally (`uses: ./.github/workflows/<name>.yaml`) against a fixture in `tests/fixtures/`.
- `dependabot-auto-merge.yaml` is tested offline by `tests/dependabot-auto-merge/run.sh`, which extracts the gate and decision functions from the workflow and feeds them fake check runs, statuses and workflow runs (pending, failure, missing required workflow, own-check exclusion). The diff verification is extracted the same way and tested by `verify_test.py` (stale metadata, transitive changes, every refusal). This repository also uses the workflow for its own Dependabot pull requests (`dependabot-merge.yaml`).
- `require-ci.yaml` is tested offline by `tests/require-ci/run.sh` (same extraction technique: failed, rerun, other sha, pull request head, pending), and end to end by `test-require-ci.yaml` (a real gate, the bypass, and failure cases dispatched from `test-require-ci-failures.yaml`). `test-docker-release.yaml` and `test-swarm-deploy.yaml` put a gate job in front of the release and deploy jobs, which keep their former permissions.
- `tests/fixtures/app` is a minimal app implementing the whole make contract. Each target records its call in `$TRACE_FILE` and fails when listed in `FAIL_TARGETS`.
