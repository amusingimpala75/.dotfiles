#!/usr/bin/env python3
"""Regenerate the all-input update PR, preserving user ownership."""

import json
import os
from pathlib import Path
import re
import subprocess
import uuid


# Keep the old full-track identity so existing full PRs remain managed.
TRACK = "full"
TITLE = "flake: update inputs"
SUMMARY = re.compile(r"<!-- flake-update-summary:start -->.*?<!-- flake-update-summary:end -->", re.S)
STATE = re.compile(r"<!-- flake-update-state: (\{[^\n]*\}) -->")


def run(*args, input=None):
    return subprocess.run(
        args, input=input, text=True, check=True, stdout=subprocess.PIPE
    ).stdout.strip()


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


def inventory():
    expression = Path(__file__).with_name("package-inventory.nix").read_text()
    # Include the dirty lockfile but exclude ambient untracked files. Actions
    # checks out shallow clones, so explicitly allow those without fetching history.
    return json.loads(run(
        "nix", "eval", "--json", "--impure", "--expr",
        f"let flake = builtins.getFlake {json.dumps('git+file:' + os.getcwd() + '?shallow=1')}; "
        f"in ({expression}) {{ inherit flake; "
        'packageOutputs = import (flake.outPath + "/.github/workflows/package-builds.nix") { inherit flake; }; }',
    ))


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
    return locked.get("rev") or locked.get("url") or locked.get("narHash") or value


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
    old_versions, new_versions = versions(before), versions(after)
    rows = {name: (old, new) for name, old, new in changes(old_versions, new_versions)}

    def builds(entries, name):
        return {entry["drvPath"] for entry in entries
                if entry["name"] == name and entry.get("drvPath")}

    def build_label(version, paths):
        hashes = sorted(Path(path).name.split("-", 1)[0][:12] for path in paths)
        return f"{version} (build {', '.join(hashes)})"

    for name in old_versions.keys() & new_versions.keys():
        old, new = builds(before, name), builds(after, name)
        if name not in rows and old and new and old != new:
            rows[name] = (build_label(old_versions[name], old), build_label(new_versions[name], new))
    return [(name, *rows[name]) for name in sorted(rows)]


def summary(old_lock, new_lock, before, after):
    inputs = changes(input_versions(old_lock), input_versions(new_lock))
    lines = ["<!-- flake-update-summary:start -->", "## Updated flake inputs", table(
        [(name, input_label(old), input_label(new)) for name, old, new in inputs],
        ["Input", "Before", "After"],
    ), "", "## Package changes",
        "Installed packages, package options of enabled programs/services, and vendored flake packages; no dependency closures.",
        "Same-version rebuilds show derivation hashes. — means added or removed."]
    for name in sorted(before.keys() | after.keys()):
        rows = package_changes(before.get(name, []), after.get(name, []))
        if rows:
            lines += ["", f"### {cell(name)}", table(
                [(package, old or "—", new or "—") for package, old, new in rows],
                ["Package", "Before", "After"],
            )]
    if not any(package_changes(before.get(n, []), after.get(n, []))
               for n in before.keys() | after.keys()):
        lines += ["", "No package changes."]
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


def main():
    track = TRACK
    title = TITLE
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

    # Never check out or execute code from the PR branch, including user edits.
    run("git", "fetch", "origin", "+refs/heads/master:refs/remotes/origin/master")
    run("git", "checkout", "--detach", "origin/master")
    old_lock = json.loads(Path("flake.lock").read_text())
    # Inventory failure, like update failure, leaves the published PR untouched.
    before = inventory()
    run("nix", "flake", "update")
    diff = run("git", "diff", "--name-only", "HEAD")
    if any(path != "flake.lock" for path in diff.splitlines()):
        raise RuntimeError("Update changed files other than flake.lock")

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

    report = summary(old_lock, json.loads(Path("flake.lock").read_text()), before, inventory())
    run("git", "add", "--", "flake.lock")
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
        body = with_summary("Autogenerated input update.\n\n" + marker(track, revision), report)
        created = api(repo, "pulls", "POST", {
            "title": title, "head": branch, "base": "master", "body": body,
        })
        print(f"Created {created['html_url']}.")


if __name__ == "__main__":
    main()
