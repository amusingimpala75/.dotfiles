# Automated flake update PRs

## Enable the GitHub App

An App installation token lets bot-created PRs and branch pushes trigger
`pull_request` workflows. The default `GITHUB_TOKEN` suppresses these follow-up
runs, even when the check workflow has PR triggers.

1. In your GitHub account/organization settings, create a GitHub App (for example,
   **Flake Update Bot**). A homepage URL can be this repository's URL.
   Disable **Active** under Webhook: this App does not receive webhooks.
   No callback URL or user authorization is needed.
2. Grant only these **repository permissions**:
   - **Contents: Read and write**
   - **Pull requests: Read and write**
   - Metadata read access is implicit.
   Leave organization/account permissions and event subscriptions unset.
3. Install the App on **only this repository**.
4. Generate and download a private key from the App's settings.
5. In this repository's **Settings → Secrets and variables → Actions**, add:
   - `FLAKE_UPDATE_APP_ID`: the App ID, not its client or installation ID.
   - `FLAKE_UPDATE_APP_PRIVATE_KEY`: the complete downloaded PEM private key.
6. Merge the workflow, then manually run **Flake update**. Check that it opens a PR and that **Flake Check** runs
   automatically. Dispatching from a non-default branch is not supported:
   generation always uses current `master`.

The workflow requests short-lived installation tokens scoped to this repository.
The token action revokes its token at the end of the job. No personal access
token is needed. The App cannot administer the repository, but contents write
access can change repository code: protect its private key accordingly. Rotate
the key in App settings and replace the Actions secret if it is compromised.
No branch-protection bypass is needed or recommended.

Ensure repository/organization policy allows this App and GitHub Actions.
Protect `master` with a branch ruleset requiring pull requests and the **CI passed**
status check (source: GitHub Actions). This gate requires both
flake checks, matrix discovery, and all package builds to succeed; failed,
cancelled, or skipped prerequisites fail the gate. Run CI once if the check is
not yet available in the ruleset picker. Individual matrix checks need not be
required separately. Add any desired review requirements. Permit force
pushes to the unprotected `automation/flake-*/` branches; refreshes replace their
generated commit. Consider dismissing stale approvals when a PR changes.
There is no automatic merge.

## Behavior

One updater runs daily at **04:00 America/New_York** (EST in winter, EDT in
summer) and updates **all flake inputs and opted-in vendored packages**. GitHub schedules are best-effort and
may start late, especially on the hour; this is not a guaranteed execution time.
The timezone is explicit rather than relying on GitHub's default UTC.

Each schedule or manual run can open one PR or update the existing open PR. A push to `master` refreshes existing bot-managed PRs only; it does not create
PRs or reopen closed ones. Every refresh starts from current `master` and reruns
`nix flake update`, followed by `nix-update --flake -u` for each eligible package,
so it can pick up upstream changes between scheduled runs. The same PR includes
`flake.lock` and changes under `packages/`, including generated dependency locks
and package data. Changes elsewhere abort publication.

Package updates opt in through `passthru.updateScript` on exported
`packages/by-name` packages available on each runner. Generation is sequential:

1. **Ubuntu** captures PR ownership and the current `master` revision, updates
   flake inputs, and runs Linux/shared package updaters.
2. **macOS (Apple Silicon)** applies the Linux patch at that same base revision
   and runs remaining Darwin updaters, including `kapitsa` and `rift-lua`.
   Packages already updated on Linux are skipped, so shared updaters run once.
3. **Ubuntu** publishes the combined patch as one PR, using a fresh App token
   and rechecking ownership and the base revision. It does not rerun updaters.

The jobs exchange cumulative binary patches and metadata through artifacts scoped
to the same workflow run, with one-day retention. Generated package files are
staged before export so they survive the handoff and participate in inventory.
Both generation stages must succeed before publication; failure leaves the
existing PR unchanged. User-managed PRs and refresh-only runs with no open PR
skip generation and publication.

The updater discovers policies after updating inputs and uses `nix-update` and
`NIX_PATH` from the updated, pinned nixpkgs input. `-u` preserves branch-update
flags, custom dependency-lock regeneration, and intentional no-op pins such as
`webster-1913-dictd`. Packages without a declared script (including local sources,
inherited versions, and packages requiring manual cache regeneration) and
vendored Emacs packages are left alone. Add a suitable `updateScript` to opt in
another by-name package supported on x86_64 Linux or Apple Silicon macOS.

The PR description lists changed top-level flake inputs using their declared
names from `flake.nix` (resolved through the lockfile's root input mapping,
including `follows` aliases). Transitive-only inputs and internal lock node IDs
such as `nixpkgs_4` are omitted. Git revisions are displayed as seven characters;
comparison still uses the full locked metadata.

Package version changes appear in one table, deduplicated across NixOS, Darwin,
and Home Manager configurations (including embedded users) and vendored flake
`packages` on all supported platforms, whether installed or not. When a package
has multiple versions across hosts, their distinct versions are listed together.
Moving an unchanged package between hosts does not create a change. Vendored
outputs use the same unfree-enabled evaluation as package-build CI and omit
unsupported platforms. The inventory evaluates
`environment.systemPackages`, `home.packages`, and package-typed options under
enabled `programs`/`services`. It does not build systems or enumerate full build
dependency closures. Nested program/service submodules (such as browser profiles and their
extensions) are included. Packages buried in custom scripts or opaque wrappers
are not generally discoverable; only their exposed package options/installed
packages are reported. `custom-emacs` explicitly exposes its configured Emacs
for inventory: the report lists the base editor and bundled Lisp packages
(including their Lisp `packageRequires` dependencies), rather than the wrapper.
Lisp packages use their normal package names so vendored copies also deduplicate.
The generated `default.el` configuration package is omitted. Same-version
rebuilds appear in a separate, sorted bullet list of package names, deduplicated
across hosts and platforms. Derivation paths are compared internally but hashes
are not displayed. Packages with version changes appear only in the version
table; added and removed packages are included there too. The generated section is refreshed while preserving
user text elsewhere in the description. Inventory evaluation failure leaves the
existing proposal unchanged, like any other generation failure.

If regeneration produces no difference from `master`, a bot-managed PR is closed
and its branch deleted. Closing a PR yourself leaves it closed; the next scheduled/manual
run may open a new PR on a fresh branch.

Checks live in `flake-check.yml` and run on PRs targeting `master`, pushes to
`master`, and manual dispatch. Update generation does not duplicate those checks.
GitHub's normal PR checkout validates the proposed merge with the base branch.

### Taking over a PR

Push your own commits to its branch to take control. The bot compares the branch
head with the exact revision it last generated, recorded in a hidden PR-body
marker. Any unexpected revision, even a force-push or a GitHub web edit, stops
bot management. When observed, takeover is persisted in the marker, so resetting
the branch to its former bot revision does not restore automation. It cannot
detect a temporary change reverted before any updater run observes it.

The bot makes that one ownership-marker update, then leaves the user-managed PR
alone on all schedules, manual runs, and master pushes. Normal PR checks still
run. It will not close an empty user-managed PR, overwrite its branch, or open a
competing PR. Do not edit/remove the hidden marker; missing or
invalid state conservatively pauses automation.

Close or merge a user-managed PR to free the updater. The next scheduled/manual run
uses a unique new branch and preserves the old branch. Repository-wide settings
such as **Automatically delete head branches** are independent of this bot; turn
that setting off if you want GitHub itself to preserve merged manual branches.

### Failure and concurrency

Runs are serialized. They read current master rather than the event's
potentially stale revision. GitHub concurrency keeps only one pending run,
so newer events can supersede pending ones. If a scheduled creation is
superseded by a refresh-only run with no open PR, manually dispatch the workflow or
wait for its next schedule.

Generation failure leaves the existing branch and PR unchanged. If `master`
advances during the pipeline, publication aborts rather than proposing a stale
base; the queued master-push run can regenerate an existing PR, or manually
dispatch again to create a new one. Ownership is rechecked before publishing;
SHA leases protect branch replacements and
deletions against concurrent pushes. If someone pushes during generation, the
bot pauses or its leased push fails instead of overwriting their work.

The Git push and PR metadata update are separate API operations. If a run fails
after pushing but before recording the new revision, subsequent runs stop
conservatively. Close that PR and manually dispatch the workflow to start fresh.
A failure between initial branch creation and PR creation can leave an orphaned
bot branch; inspect and delete it manually. Do not repair ownership by changing
the marker unless you have verified the branch contents yourself.

## Local body preview

From this checkout, generate the Markdown without creating/updating a PR:

```sh
python3 .github/scripts/update-pr.py --preview > /tmp/update-pr-preview.md
```

This runs a fresh `nix flake update` and the vendored package updaters supported
on the local platform, using the same inventory and report formatter as automation.
This single-machine preview does not run the other platform's updaters and may
therefore differ from the full two-platform CI result. It runs in a temporary clone,
including local tracked edits and staged additions but excluding untracked files.
It does not modify this checkout, fetch `master`, push, or call GitHub. Nix may
fetch inputs and build evaluation-time dependencies, so generation can take time
and requires the same Nix access as normal inventory evaluation. Diagnostics go
to stderr; stdout contains only the body Markdown. The bot's hidden ownership
marker is omitted. Open the output in a Markdown preview to inspect formatting.

## Maintenance

- `workflows/update.yml`: daily/manual/master triggers, job, and App authentication.
- `scripts/update-pr.py`: PR lifecycle, ownership safeguards, and change reports.
- `scripts/package-inventory.nix`: direct package metadata for configurations and vendored outputs.
- `scripts/package-updates.nix`: native-platform discovery of opted-in by-name packages.

### Migration from two tracks

The updater retains the former `full` branch/ownership identity and concurrency
group, so existing full-update PRs are refreshed normally. The unstable-only
workflow is retired. Any existing unstable-only PR is deliberately left untouched;
close it manually after merging this change. Its branch is not deleted by this
migration.

Local validation (no GitHub credentials needed):

```sh
actionlint
python3 -B -m unittest discover -s .github/scripts -p 'test_*.py'
```

The Nix inventory fixture evaluates synthetic configurations without building:

```sh
nix eval --impure --json --expr '
  let flake = builtins.getFlake ("git+file:" + toString ./. + "?shallow=1");
  in import ./.github/scripts/test-package-inventory.nix {
    inherit (flake.inputs.nixpkgs) lib;
  }'
```

These updater regression tests are run locally, not by the flake-check workflow.

The Python tests mock GitHub and upstream update generation. A Git integration
test simulates all three jobs in separate local clones, verifies cumulative
patch transfer (including generated files and binary data), confirms shared
updaters run once, and publishes only to a temporary local repository. Tests also
cover failed/incomplete stages, base/repository mismatches, dirty checkouts,
master advancement, and ownership safeguards. When Nix and Git are available,
a regression test evaluates a tiny input-free flake in a temporary shallow clone,
checking that dirty tracked files are included and untracked files are excluded.
The tests do not modify this checkout's lockfile, contact GitHub, or exercise
live App credentials.
