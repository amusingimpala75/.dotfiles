#!/usr/bin/env python3
"""Regenerate the input and vendored-package update PR, preserving user ownership."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import uuid


# Keep the old full-track identity so existing full PRs remain managed.
TRACK = "full"
TITLE = "flake: update inputs and vendored packages"
SUMMARY = re.compile(r"<!-- flake-update-summary:start -->.*?<!-- flake-update-summary:end -->", re.S)
STATE = re.compile(r"<!-- flake-update-state: (\{[^\n]*\}) -->")


def run(*args, input=None, cwd=None):
    try:
        return subprocess.run(
            args, input=input, cwd=cwd, text=True, check=True, stdout=subprocess.PIPE
        ).stdout.strip()
    except subprocess.CalledProcessError as error:
        # Tracebacks omit captured stdout, where child tools may put diagnostics.
        # Keep successful structured output private to callers, but expose failures.
        if error.stdout:
            print(error.stdout, file=sys.stderr, end="" if error.stdout.endswith("\n") else "\n")
        raise


def api(repo, path, method="GET", payload=None, paginate=False):
    args = ["gh", "api", "--method", method, f"repos/{repo}/{path}"]
    if paginate:
        args += ["--paginate", "--slurp"]
    if payload is not None:
        args += ["--input", "-"]
    result = run(*args, input=json.dumps(payload) if payload is not None else None)
    return json.loads(result) if result else None


def state_of(pr):
    match = STATE.search(pr.get("body") or "")
    if not match:
        return None
    try:
        state = json.loads(match[1])
        return state if isinstance(state, dict) else None
    except ValueError:
        return None


def marker(track, revision, managed=True):
    state = {"track": track, "revision": revision, "managed": managed}
    return f"<!-- flake-update-state: {json.dumps(state, sort_keys=True)} -->"


def is_managed(pr, track):
    state = state_of(pr)
    return bool(
        state
        and state.get("track") == track
        and state.get("managed") is True
        and state.get("revision") == pr["head"]["sha"]
    )


def remote_revision(branch):
    output = run("git", "ls-remote", "--heads", "origin", f"refs/heads/{branch}")
    return output.split()[0] if output else ""


def relinquish(repo, pr, track):
    """Persist takeover so returning to the old SHA does not restore bot ownership."""
    state = state_of(pr)
    if state and state.get("track") == track and state.get("managed") is True:
        body = STATE.sub(
            lambda _: marker(track, state.get("revision"), managed=False),
            pr.get("body") or "",
        )
        api(repo, f"pulls/{pr['number']}", "PATCH", {"body": body})
    print("User-managed PR: leaving its branch and proposal unchanged.")


def current_pr(repo, number, track, expected):
    """Recheck ownership immediately before writing; pushes also use a SHA lease."""
    pr = api(repo, f"pulls/{number}")
    if pr["state"] != "open":
        print("PR was closed while generating; leaving it closed.")
        return None
    if not is_managed(pr, track) or pr["head"]["sha"] != expected:
        relinquish(repo, pr, track)
        return None
    if remote_revision(pr["head"]["ref"]) != expected:
        relinquish(repo, pr, track)
        return None
    return pr


def inventory(directory=None):
    expression = Path(__file__).with_name("package-inventory.nix").read_text()
    # Include the dirty lockfile but exclude ambient untracked files. Actions
    # checks out shallow clones, so explicitly allow those without fetching history.
    return json.loads(run(
        "nix", "eval", "--json", "--impure", "--expr",
        f"let flake = builtins.getFlake {json.dumps('git+file:' + str(directory or os.getcwd()) + '?shallow=1')}; "
        f"in ({expression}) {{ inherit flake; "
        'packageOutputs = import (flake.outPath + "/.github/workflows/package-builds.nix") { inherit flake; }; }',
    ))


def update_packages(directory=None, *, skip=()):
    """Opt in through updateScript, including custom updaters and no-op pins."""
    directory = str(directory or os.getcwd())
    expression = Path(__file__).with_name("package-updates.nix").read_text()
    config = json.loads(run(
        "nix", "eval", "--json", "--impure", "--expr",
        f"let flake = builtins.getFlake {json.dumps('git+file:' + directory + '?shallow=1')}; "
        f"in ({expression}) {{ inherit flake; }}",
    ))
    selected = [package for package in config["packages"] if package not in skip]
    for package in selected:
        print(f"Updating vendored package: {package}", file=sys.stderr)
        run(
            "nix", "shell", "--inputs-from", directory, "nixpkgs#nix-update",
            "--command", "env", f"NIX_PATH=nixpkgs={config['nixpkgs']}",
            "nix-update", "--flake", "-u", package, cwd=directory,
        )
    return selected


def update_paths():
    """Validate before staging; custom updaters may also generate package data."""
    paths = run("git", "diff", "--name-only", "HEAD").splitlines()
    paths += run("git", "ls-files", "--others", "--exclude-standard").splitlines()
    paths = sorted(set(paths))
    if any(path != "flake.lock" and not path.startswith("packages/") for path in paths):
        raise RuntimeError("Update changed files outside flake.lock and packages/")
    return paths


def cell(value):
    return str(value).replace("&", "&amp;").replace("<", "&lt;").replace(
        ">", "&gt;"
    ).replace("|", "&#124;").replace("\n", " ").replace("\r", " ")


def table(rows, headings):
    return "\n".join(
        ["| " + " | ".join(headings) + " |", "| " + " | ".join(["---"] * len(headings)) + " |"]
        + ["| " + " | ".join(cell(v) for v in row) + " |" for row in rows]
    )


def input_versions(lock):
    # Root input names match flake.nix; node IDs are internal and may be renumbered.
    nodes = lock["nodes"]
    root = lock["root"]

    def resolve(reference, following=()):
        if isinstance(reference, str):
            return reference
        # A follows reference is an input path relative to the flake root.
        path = tuple(reference)
        if path in following:
            raise ValueError("Cyclic flake input follows reference")
        node = root
        for name in path:
            node = resolve(nodes[node]["inputs"][name], following + (path,))
        return node

    result = {}
    for name, reference in nodes[root].get("inputs", {}).items():
        node = nodes[resolve(reference)]
        if "locked" in node:
            result[name] = json.dumps(node["locked"], sort_keys=True)
    return result


def input_label(value):
    if value is None:
        return "—"
    locked = json.loads(value)
    if locked.get("rev"):
        return locked["rev"][:7]
    return locked.get("url") or locked.get("narHash") or value


def changes(before, after):
    return [(name, before.get(name), after.get(name))
            for name in sorted(before.keys() | after.keys())
            if before.get(name) != after.get(name)]


def versions(entries):
    result = {}
    for entry in entries:
        result.setdefault(entry["name"], set()).add(entry["version"] or "unknown")
    return {name: ", ".join(sorted(values)) for name, values in result.items()}


def package_changes(before, after):
    return changes(versions(before), versions(after))


def rebuilt_packages(before, after):
    def builds(entries):
        result = {}
        for entry in entries:
            if entry.get("drvPath"):
                result.setdefault(entry["name"], set()).add(entry["drvPath"])
        return result

    old_versions, new_versions = versions(before), versions(after)
    old_builds, new_builds = builds(before), builds(after)
    return sorted(name for name in old_builds.keys() & new_builds.keys()
                  if old_versions[name] == new_versions[name]
                  and old_builds[name] != new_builds[name])


def summary(old_lock, new_lock, before, after):
    inputs = changes(input_versions(old_lock), input_versions(new_lock))
    lines = ["<!-- flake-update-summary:start -->", "## Updated flake inputs", table(
        [(name, input_label(old), input_label(new)) for name, old, new in inputs],
        ["Input", "Before", "After"],
    ), "", "## Package version changes",
        "Deduplicated across all configurations and vendored packages, including base Emacs and bundled Lisp packages.",
        "— means added or removed."]
    old_packages = [entry for entries in before.values() for entry in entries]
    new_packages = [entry for entries in after.values() for entry in entries]
    rows = package_changes(old_packages, new_packages)
    if rows:
        lines += ["", table(
            [(package, old or "—", new or "—") for package, old, new in rows],
            ["Package", "Before", "After"],
        )]
    else:
        lines += ["", "No package version changes."]
    rebuilt = rebuilt_packages(old_packages, new_packages)
    if rebuilt:
        lines += ["", "## Rebuilt packages (version unchanged)", ""]
        lines += [f"- {cell(name)}" for name in rebuilt]
    lines += ["<!-- flake-update-summary:end -->"]
    result = "\n".join(lines)
    # Never silently truncate the promised inventory or exceed GitHub's body limit.
    if len(result.encode("utf-8")) > 60000:
        raise RuntimeError("Update summary exceeds the PR body budget")
    return result


def with_summary(body, report):
    if SUMMARY.search(body):
        return SUMMARY.sub(lambda _: report, body)
    return body.rstrip() + "\n\n" + report


def preview():
    """Generate fresh Markdown in an isolated clone; never call GitHub or publish."""
    source = run("git", "rev-parse", "--show-toplevel")
    with tempfile.TemporaryDirectory(prefix="flake-update-preview-") as directory:
        checkout = Path(directory) / "checkout"
        patch = Path(directory) / "changes.patch"
        run("git", "clone", "--quiet", "--shared", source, str(checkout))
        # Include local tracked edits (also staged additions), but not untracked files.
        run("git", "-C", source, "diff", "--binary", "--no-ext-diff", "--no-textconv",
            f"--output={patch}", "HEAD", "--")
        if patch.stat().st_size:
            run("git", "-C", str(checkout), "apply", "--index", str(patch))
        old_lock = json.loads((checkout / "flake.lock").read_text())
        before = inventory(checkout)
        run("nix", "flake", "update", "--flake", str(checkout))
        update_packages(checkout)
        generated = run("git", "ls-files", "--others", "--exclude-standard",
                        "--", "packages/", cwd=checkout).splitlines()
        if generated:
            run("git", "add", "--", *generated, cwd=checkout)
        new_lock = json.loads((checkout / "flake.lock").read_text())
        report = summary(old_lock, new_lock, before, inventory(checkout))
        print(with_summary("Autogenerated input and vendored-package update.", report))


def proposal():
    """Capture ownership before generation, without checking out the PR branch."""
    track = TRACK
    repo = os.environ["GITHUB_REPOSITORY"]
    refresh_only = os.environ.get("REFRESH_ONLY", "false") == "true"
    prefix = f"automation/flake-{track}/"
    pages = api(repo, "pulls?state=open&base=master&per_page=100", paginate=True)
    prs = [
        pr
        for page in pages
        for pr in page
        if pr["head"]["ref"].startswith(prefix)
        and (pr["head"].get("repo") or {}).get("full_name") == repo
    ]
    if len(prs) > 1:
        raise RuntimeError(f"Multiple open {track} PRs; refusing to choose one")
    pr = prs[0] if prs else None
    if pr and not is_managed(pr, track):
        relinquish(repo, pr, track)
        return
    if not pr and refresh_only:
        print("No open PR; master pushes do not create proposals.")
        return

    expected = pr["head"]["sha"] if pr else ""
    branch = pr["head"]["ref"] if pr else prefix + uuid.uuid4().hex
    if pr and remote_revision(branch) != expected:
        relinquish(repo, pr, track)
        return

    return {"repo": repo, "pr": pr, "expected": expected, "branch": branch}


def stage_paths():
    paths = update_paths()
    if paths:
        run("git", "add", "--", *paths)
    return paths


def save_stage(directory, state, stage):
    """Carry one cumulative binary patch, including generated files, between jobs."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    stage_paths()
    run("git", "diff", "--cached", "--binary", "--no-ext-diff", "--no-textconv",
        f"--output={directory / 'update.patch'}", "HEAD", "--")
    state = dict(state, stage=stage)
    (directory / "state.json").write_text(json.dumps(state))


def load_stage(directory, stage):
    directory = Path(directory)
    state = json.loads((directory / "state.json").read_text())
    if state["stage"] != stage or state["repo"] != os.environ["GITHUB_REPOSITORY"]:
        raise RuntimeError("Unexpected update artifact stage or repository")
    if run("git", "rev-parse", "HEAD") != state["base"]:
        raise RuntimeError("Update artifact does not match the checked-out base")
    if run("git", "status", "--porcelain"):
        raise RuntimeError("Update artifacts require a clean checkout")
    patch = directory / "update.patch"
    if patch.stat().st_size:
        run("git", "apply", "--index", str(patch))
    update_paths()
    return state


def prepare(directory):
    """Linux: capture the proposal, update inputs, and run Linux/shared updaters."""
    state = proposal()
    if state is None:
        return
    # Never check out or execute code from the PR branch, including user edits.
    run("git", "fetch", "origin", "+refs/heads/master:refs/remotes/origin/master")
    run("git", "checkout", "--detach", "origin/master")
    state["base"] = run("git", "rev-parse", "HEAD")
    state["old_lock"] = json.loads(Path("flake.lock").read_text())
    state["before"] = inventory()
    run("nix", "flake", "update")
    state["updated"] = update_packages()
    save_stage(directory, state, "linux")
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        output.write(f"ready=true\nbase={state['base']}\n")


def darwin(directory):
    """macOS: extend the Linux patch, skipping every updater already run there."""
    state = load_stage(directory, "linux")
    state["updated"] += update_packages(skip=state["updated"])
    save_stage(directory, state, "darwin")


def publish(directory):
    """Publish only the completed two-platform result, using a fresh App token."""
    state = load_stage(directory, "darwin")
    track, title = TRACK, TITLE
    repo, pr = state["repo"], state["pr"]
    expected, branch = state["expected"], state["branch"]
    # A later master push queues a new run; never publish a stale-base proposal.
    run("git", "fetch", "origin", "+refs/heads/master:refs/remotes/origin/master")
    if run("git", "rev-parse", "origin/master") != state["base"]:
        raise RuntimeError("master advanced during generation; rerun the updater")
    if pr:
        pr = current_pr(repo, pr["number"], track, expected)
        if pr is None:
            return
    diff = update_paths()

    if not diff:
        if pr:
            live = current_pr(repo, pr["number"], track, expected)
            if live:
                # Delete with a lease FIRST: a concurrent manual push must prevent
                # both deletion and our explicit close. Failure leaves work intact.
                run("git", "push", f"--force-with-lease=refs/heads/{branch}:{expected}",
                    "origin", f":refs/heads/{branch}")
                api(repo, f"pulls/{pr['number']}", "PATCH", {"state": "closed"})
                print("Closed empty bot-managed PR and deleted its branch.")
        else:
            print("No changes; nothing to propose.")
        return

    # Include generated package files in Git-backed flake evaluation as well.
    run("git", "add", "--", *diff)
    report = summary(state["old_lock"], json.loads(Path("flake.lock").read_text()),
                     state["before"], inventory())
    tree = run("git", "write-tree")
    if pr:
        run("git", "fetch", "origin", f"refs/heads/{branch}")
        # FETCH_HEAD may have advanced since discovery. Detect takeover, don't
        # compare against (or later overwrite) a newly pushed user revision.
        if run("git", "rev-parse", "FETCH_HEAD") != expected:
            relinquish(repo, api(repo, f"pulls/{pr['number']}"), track)
            return
        if (
            tree == run("git", "rev-parse", f"{expected}^{{tree}}")
            and run("git", "rev-parse", f"{expected}^")
            == run("git", "rev-parse", "origin/master")
        ):
            live = current_pr(repo, pr["number"], track, expected)
            if live:
                body = with_summary(live.get("body") or "", report)
                if body != live.get("body"):
                    api(repo, f"pulls/{pr['number']}", "PATCH", {"body": body})
            print("Existing proposal already has the regenerated contents and base.")
            return

    run("git", "-c", "user.name=Flake Bot", "-c", "user.email=actions@github.com",
        "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
        "commit", "--signoff", "-m", title)
    revision = run("git", "rev-parse", "HEAD")
    if pr:
        pr = current_pr(repo, pr["number"], track, expected)
        if not pr:
            return
    # An empty expected revision also protects creation from branch collisions.
    run("git", "push", f"--force-with-lease=refs/heads/{branch}:{expected}",
        "origin", f"HEAD:refs/heads/{branch}")
    if pr:
        # Preserve the latest PR text, and don't reclaim a branch edited just
        # after our push. A failure before recording the new SHA pauses future
        # automation conservatively rather than risking user work.
        live = api(repo, f"pulls/{pr['number']}")
        state = state_of(live)
        if live["state"] != "open":
            return
        if (
            not state
            or state.get("track") != track
            or state.get("managed") is not True
            or state.get("revision") != expected
            or live["head"]["sha"] != revision
            or remote_revision(branch) != revision
        ):
            relinquish(repo, live, track)
            return
        body = with_summary(STATE.sub(lambda _: marker(track, revision), live.get("body") or ""), report)
        api(repo, f"pulls/{pr['number']}", "PATCH", {"body": body})
        print(f"Refreshed PR #{pr['number']}.")
    else:
        body = with_summary("Autogenerated input and vendored-package update.\n\n" + marker(track, revision), report)
        created = api(repo, "pulls", "POST", {
            "title": title, "head": branch, "base": "master", "body": body,
        })
        print(f"Created {created['html_url']}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview", action="store_true",
                      help="print a native-platform PR body without publishing or changing this checkout")
    mode.add_argument("--prepare", metavar="DIRECTORY", help="generate the Linux stage artifact")
    mode.add_argument("--darwin", metavar="DIRECTORY", help="extend the artifact on macOS")
    mode.add_argument("--publish", metavar="DIRECTORY", help="publish the completed artifact")
    args = parser.parse_args()
    if args.preview:
        preview()
    elif args.prepare:
        prepare(args.prepare)
    elif args.darwin:
        darwin(args.darwin)
    else:
        publish(args.publish)
