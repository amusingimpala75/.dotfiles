import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("update_pr", Path(__file__).with_name("update-pr.py"))
updater = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)


def lock(rev):
    return {"root": "root", "nodes": {"root": {"inputs": {"nixpkgs": "nixpkgs"}},
                      "nixpkgs": {"locked": {"rev": rev}}}}


@contextlib.contextmanager
def working_directory(path):
    previous = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


class CommandOutput(unittest.TestCase):
    def test_success_returns_structured_stdout_without_logging_it(self):
        diagnostics = io.StringIO()
        with contextlib.redirect_stderr(diagnostics):
            result = updater.run(sys.executable, "-c", 'print(\'{"ok": true}\')')
        self.assertEqual(result, '{"ok": true}')
        self.assertEqual(diagnostics.getvalue(), "")

    def test_failure_logs_captured_stdout_and_preserves_error(self):
        for output in ["child diagnostic\n", "child diagnostic", ""]:
            with self.subTest(output=output):
                diagnostics = io.StringIO()
                with contextlib.redirect_stderr(diagnostics):
                    with self.assertRaises(subprocess.CalledProcessError) as caught:
                        updater.run(sys.executable, "-c",
                                    f"import sys; sys.stdout.write({output!r}); sys.exit(7)")
                self.assertEqual(caught.exception.returncode, 7)
                self.assertEqual(caught.exception.stdout, output)
                self.assertEqual(diagnostics.getvalue(), "child diagnostic\n" if output else "")


class Inventory(unittest.TestCase):
    @patch.object(updater, "run", return_value='{"host": []}')
    @patch.object(updater.os, "getcwd", return_value="/work/checkout")
    def test_allows_shallow_local_git_flake(self, getcwd, run):
        self.assertEqual(updater.inventory(), {"host": []})
        args = run.call_args.args
        self.assertEqual(args[:5], ("nix", "eval", "--json", "--impure", "--expr"))
        self.assertIn('builtins.getFlake "git+file:/work/checkout?shallow=1"', args[5])
        self.assertIn('packageOutputs = import (flake.outPath + "/.github/workflows/package-builds.nix")', args[5])

    @unittest.skipUnless(shutil.which("nix") and shutil.which("git"), "requires Nix and Git")
    def test_real_shallow_clone_includes_dirty_tracked_files_only(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source"
            clone = Path(directory) / "clone"
            source.mkdir()
            (source / "flake.nix").write_text('''{
              outputs = { self }: {
                value = builtins.readFile ./value;
                ambient = builtins.pathExists ./ambient;
              };
            }''')
            (source / "value").write_text("baseline")

            def git(*args):
                return subprocess.run(["git", *args], check=True, text=True,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.strip()

            git("init", str(source))
            git("-C", str(source), "add", ".")
            git("-C", str(source), "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "commit", "-m", "fixture")
            git("clone", "--depth=1", source.as_uri(), str(clone))
            self.assertEqual(git("-C", str(clone), "rev-parse", "--is-shallow-repository"), "true")
            (clone / "value").write_text("dirty")
            (clone / "ambient").write_text("untracked")
            with patch.object(updater.os, "getcwd", return_value=str(clone)), \
                 patch.object(updater, "Path") as path:
                path.return_value.with_name.return_value.read_text.return_value = (
                    "{ flake, ... }: { inherit (flake) value ambient; }"
                )
                self.assertEqual(updater.inventory(), {"value": "dirty", "ambient": False})


class PackageUpdates(unittest.TestCase):
    def test_runs_declared_updaters_with_pinned_nixpkgs_and_checkout(self):
        config = {"nixpkgs": "/nix/store/pinned-source", "packages": ["example", "pinned"]}
        with patch.object(updater, "run", side_effect=[json.dumps(config), "", ""]) as run:
            self.assertEqual(updater.update_packages("/work/checkout"), ["example", "pinned"])
        self.assertIn('git+file:/work/checkout?shallow=1', run.call_args_list[0].args[5])
        self.assertEqual([call.args[-1] for call in run.call_args_list[1:]], ["example", "pinned"])
        for call in run.call_args_list[1:]:
            self.assertEqual(call.args[:-1], (
                "nix", "shell", "--inputs-from", "/work/checkout", "nixpkgs#nix-update",
                "--command", "env", "NIX_PATH=nixpkgs=/nix/store/pinned-source",
                "nix-update", "--flake", "-u",
            ))
            self.assertEqual(call.kwargs, {"cwd": "/work/checkout"})

    def test_skips_packages_completed_on_linux(self):
        config = {"nixpkgs": "/nix/store/source", "packages": ["darwin-only", "shared"]}
        with patch.object(updater, "run", side_effect=[json.dumps(config), ""]) as run:
            self.assertEqual(updater.update_packages("/work/checkout", skip=["shared"]),
                             ["darwin-only"])
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args.args[-1], "darwin-only")

    def test_failure_stops_before_other_packages(self):
        config = {"nixpkgs": "/nix/store/source", "packages": ["broken", "next"]}
        failure = subprocess.CalledProcessError(1, "nix-update")
        with patch.object(updater, "run", side_effect=[json.dumps(config), failure]) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                updater.update_packages("/work/checkout")
        self.assertEqual(run.call_count, 2)

    def test_generated_package_data_is_included(self):
        with patch.object(updater, "run", side_effect=[
            "flake.lock\npackages/by-name/example/package.nix",
            "packages/by-name/example/generated.json",
        ]):
            self.assertEqual(updater.update_paths(), [
                "flake.lock", "packages/by-name/example/generated.json",
                "packages/by-name/example/package.nix",
            ])

    def test_untracked_files_outside_packages_are_rejected(self):
        with patch.object(updater, "run", side_effect=["flake.lock", "unexpected"]):
            with self.assertRaisesRegex(RuntimeError, "outside flake.lock and packages/"):
                updater.update_paths()


class Preview(unittest.TestCase):
    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_isolated_generation_includes_tracked_edits_without_publishing(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source"
            source.mkdir()
            real_run = updater.run

            def git(*args):
                return real_run("git", "-C", str(source), *args)

            git("init", "--quiet")
            (source / "flake.lock").write_text(json.dumps(lock("old")))
            (source / "tracked").write_text("original")
            git("add", ".")
            git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
                "commit", "--quiet", "-m", "fixture")
            (source / "tracked").write_text("local edit")
            (source / "added").write_text("staged addition")
            git("add", "added")
            (source / "untracked").write_text("excluded")
            status = git("status", "--porcelain")
            checkouts = []

            def inventory(checkout):
                checkouts.append(checkout)
                self.assertNotEqual(checkout, source)
                self.assertEqual((checkout / "tracked").read_text(), "local edit")
                self.assertEqual((checkout / "added").read_text(), "staged addition")
                self.assertFalse((checkout / "untracked").exists())
                return {}

            def run(*args, **kwargs):
                if args == ("git", "rev-parse", "--show-toplevel"):
                    return str(source)
                if args[:3] == ("nix", "flake", "update"):
                    self.assertEqual(args[3], "--flake")
                    (Path(args[4]) / "flake.lock").write_text(json.dumps(lock("new")))
                    return ""
                self.assertNotIn("push", args)
                self.assertNotIn("checkout", args)
                return real_run(*args, **kwargs)

            output = io.StringIO()
            with patch.object(updater, "run", side_effect=run), \
                 patch.object(updater, "inventory", side_effect=inventory), \
                 patch.object(updater, "update_packages") as update_packages, \
                 patch.object(updater, "api") as api, \
                 patch("sys.stdout", output):
                updater.preview()
            api.assert_not_called()
            update_packages.assert_called_once_with(checkouts[0])
            self.assertIn("Autogenerated input and vendored-package update.", output.getvalue())
            self.assertIn("| nixpkgs | old | new |", output.getvalue())
            self.assertEqual(len(checkouts), 2)
            self.assertFalse(checkouts[0].exists())
            self.assertEqual(json.loads((source / "flake.lock").read_text()), lock("old"))
            self.assertEqual(git("status", "--porcelain"), status)


class InputVersions(unittest.TestCase):
    def test_declared_names_only_and_node_renumbering(self):
        def fixture(node_id, transitive_rev):
            return {"root": "project", "nodes": {
                "project": {"inputs": {"nixpkgs-stable": node_id}},
                node_id: {"locked": {"rev": "stable"}, "inputs": {"dep": "dep"}},
                "dep": {"locked": {"rev": transitive_rev}},
            }}
        old = updater.input_versions(fixture("nixpkgs_4", "old"))
        new = updater.input_versions(fixture("nixpkgs_5", "new"))
        self.assertEqual(old, {"nixpkgs-stable": json.dumps({"rev": "stable"})})
        self.assertEqual(updater.changes(old, new), [])

    def test_follows_aliases_nested_paths_and_root(self):
        fixture = {"root": "root", "nodes": {
            "root": {"inputs": {
                "upstream": "upstream", "alias": ["upstream"],
                "nested": ["alias", "dep"], "self": [],
            }},
            "upstream": {"locked": {"rev": "one"}, "inputs": {"dep": "dep_2"}},
            "dep_2": {"locked": {"rev": "two"}},
        }}
        self.assertEqual(updater.input_versions(fixture), {
            "upstream": json.dumps({"rev": "one"}),
            "alias": json.dumps({"rev": "one"}),
            "nested": json.dumps({"rev": "two"}),
        })

    def test_cyclic_follows_fails(self):
        with self.assertRaisesRegex(ValueError, "Cyclic"):
            updater.input_versions({"root": "root", "nodes": {
                "root": {"inputs": {"a": ["b"], "b": ["a"]}},
            }})

    def test_inputs_added_and_removed(self):
        old = lock("old")
        new = {"root": "root", "nodes": {
            "root": {"inputs": {"new-input": "node_2"}},
            "node_2": {"locked": {"rev": "new"}},
        }}
        report = updater.summary(old, new, {}, {})
        self.assertIn("| nixpkgs | old | — |", report)
        self.assertIn("| new-input | — | new |", report)
        self.assertNotIn("node_2", report)


class Reports(unittest.TestCase):
    def test_versions_added_removed_and_unchanged(self):
        before = {"home/alice": [{"name": "git", "version": "1"},
                                  {"name": "removed", "version": "2"},
                                  {"name": "same", "version": "1"}]}
        after = {"home/alice": [{"name": "git", "version": "3"},
                                 {"name": "added", "version": "4"},
                                 {"name": "same", "version": "1"}]}
        report = updater.summary(lock("old"), lock("new"), before, after)
        self.assertIn("| nixpkgs | old | new |", report)
        self.assertIn("| git | 1 | 3 |", report)
        self.assertIn("| added | — | 4 |", report)
        self.assertIn("| removed | 2 | — |", report)
        self.assertNotIn("| same |", report)

    def test_same_version_rebuilds_are_bullets_without_hashes(self):
        old = {"name": "custom-emacs", "version": "30.2",
               "drvPath": "/nix/store/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-custom-emacs.drv"}
        new = dict(old, drvPath="/nix/store/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb-custom-emacs.drv")
        report = updater.summary(lock("a"), lock("b"),
                                 {"packages/aarch64-darwin": [old]},
                                 {"packages/aarch64-darwin": [new]})
        self.assertIn("No package version changes.", report)
        self.assertNotIn("| custom-emacs |", report)
        self.assertIn("## Rebuilt packages (version unchanged)\n\n- custom-emacs\n", report)
        self.assertNotIn("aaaaaaaa", report)
        self.assertNotIn("bbbbbbbb", report)
        self.assertEqual(updater.package_changes([old, old], [old]), [])
        self.assertEqual(updater.package_changes([old], [dict(new, version="31")]),
                         [("custom-emacs", "30.2", "31")])

    def test_rebuild_bullets_are_sorted_deduplicated_and_exclude_version_changes(self):
        old = [
            {"name": name, "version": "1", "drvPath": f"/nix/store/old-{name}.drv"}
            for name in ("zebra", "magit", "updated", "removed", "unchanged")
        ]
        new = [dict(entry, drvPath=entry["drvPath"].replace("old-", "new-"))
               for entry in old if entry["name"] not in ("removed", "unchanged")]
        new += [old[-1], {"name": "added", "version": "1", "drvPath": "/nix/store/new-added.drv"}]
        new = [dict(entry, version="2") if entry["name"] == "updated" else entry for entry in new]
        report = updater.summary(lock("a"), lock("b"),
                                 {"host/a": old, "host/b": old},
                                 {"host/a": new, "packages/linux": new})
        self.assertTrue(report.endswith("- magit\n- zebra\n<!-- flake-update-summary:end -->"))
        self.assertEqual(report.count("- magit\n"), 1)
        self.assertIn("| updated | 1 | 2 |", report)
        for name in ("updated", "removed", "unchanged", "added"):
            self.assertNotIn(f"- {name}\n", report)
        self.assertNotIn("/nix/store/", report)
        self.assertEqual(updater.rebuilt_packages(old, list(reversed(old)) + old), [])
        self.assertEqual(updater.rebuilt_packages(old, [{"name": "magit", "version": "1"}]), [])

    def test_input_revisions_are_short_but_comparison_uses_full_revision(self):
        report = updater.summary(lock("1234567aaaaaaa"), lock("abcdef12345678"), {}, {})
        self.assertIn("| nixpkgs | 1234567 | abcdef1 |", report)
        self.assertNotIn("1234567aaaaaaa", report)
        self.assertEqual(len(updater.changes(updater.input_versions(lock("1234567aaa")),
                                            updater.input_versions(lock("1234567bbb")))), 1)
        url = "https://example.invalid/source.tar.gz"
        self.assertEqual(updater.input_label(json.dumps({"url": url})), url)
        self.assertEqual(updater.input_label(None), "—")

    def test_one_table_deduplicates_hosts_homes_and_vendored_packages(self):
        old = [{"name": "emacs", "version": "30.1"},
               {"name": "magit", "version": "4.2"}]
        new = [{"name": "emacs", "version": "30.2"},
               {"name": "magit", "version": "4.3"}]
        groups = ["host/a", "host/b", "home/alice", "packages/aarch64-darwin"]
        report = updater.summary(lock("old"), lock("new"),
                                 {name: old + old for name in groups},
                                 {name: new for name in groups})
        self.assertEqual(report.count("| emacs | 30.1 | 30.2 |"), 1)
        self.assertEqual(report.count("| magit | 4.2 | 4.3 |"), 1)
        self.assertEqual(report.count("| Package | Before | After |"), 1)
        self.assertNotIn("###", report)
        for group in groups:
            self.assertNotIn(group, report)

    def test_moving_package_between_hosts_is_not_a_change(self):
        package = {"name": "git", "version": "2"}
        report = updater.summary(lock("a"), lock("b"),
                                 {"host/a": [package]}, {"host/b": [package]})
        self.assertIn("No package version changes.", report)

    def test_multiple_host_versions_are_merged(self):
        report = updater.summary(lock("a"), lock("b"),
                                 {"host/a": [{"name": "git", "version": "1"}],
                                  "host/b": [{"name": "git", "version": "2"}]},
                                 {"host/a": [{"name": "git", "version": "2"}],
                                  "host/b": [{"name": "git", "version": "3"}]})
        self.assertIn("| git | 1, 2 | 2, 3 |", report)

    def test_preserve_user_text_and_ownership(self):
        body = "My notes\n\n" + updater.marker("full", "abc")
        updated = updater.with_summary(body, "<!-- flake-update-summary:start -->new<!-- flake-update-summary:end -->")
        replaced = updater.with_summary(updated + "\nMore notes", "<!-- flake-update-summary:start -->next<!-- flake-update-summary:end -->")
        self.assertTrue(replaced.startswith(body))
        self.assertTrue(replaced.endswith("More notes"))
        self.assertNotIn("-->new<!--", replaced)
        self.assertEqual(updater.state_of({"body": replaced})["revision"], "abc")

    def test_multiple_versions_and_duplicates(self):
        self.assertEqual(updater.versions([
            {"name": "p", "version": "2"}, {"name": "p", "version": "1"},
            {"name": "p", "version": "1"},
        ]), {"p": "1, 2"})

    def test_escape_markdown_and_html(self):
        self.assertEqual(updater.cell("<tag>|\n"), "&lt;tag&gt;&#124; ")

    def test_no_version_changes(self):
        report = updater.summary(lock("a"), lock("b"), {}, {})
        self.assertIn("No package version changes.", report)
        self.assertNotIn("## Rebuilt packages", report)

    def test_body_budget(self):
        with self.assertRaises(RuntimeError):
            updater.summary(lock("a"), lock("b"), {}, {
                "host": [{"name": "x" * 60000, "version": "1"}]
            })


class Ownership(unittest.TestCase):
    def pr(self, sha="abc", managed=True):
        return {"number": 1, "state": "open", "body": updater.marker("full", "abc", managed),
                "head": {"sha": sha, "ref": "automation/flake-full/id",
                         "repo": {"full_name": "owner/repo"}}}

    def test_full_identity_compatible(self):
        self.assertTrue(updater.is_managed(self.pr(), updater.TRACK))
        self.assertFalse(updater.is_managed(self.pr("manual"), updater.TRACK))
        self.assertFalse(updater.is_managed(self.pr(managed=False), updater.TRACK))

    @patch.dict("os.environ", {"GITHUB_REPOSITORY": "owner/repo", "REFRESH_ONLY": "true"})
    @patch.object(updater, "run")
    @patch.object(updater, "api", return_value=[[]])
    def test_master_push_does_not_create(self, api, run):
        updater.prepare("/unused-artifact")
        run.assert_not_called()

    @patch.dict("os.environ", {"GITHUB_REPOSITORY": "owner/repo"})
    @patch.object(updater, "run")
    @patch.object(updater, "api")
    def test_takeover_never_runs_update(self, api, run):
        api.side_effect = [[ [self.pr("manual")] ], None]
        updater.prepare("/unused-artifact")
        run.assert_not_called()
        body = api.call_args.args[3]["body"]
        self.assertFalse(updater.state_of({"body": body})["managed"])

    @patch.object(updater, "remote_revision", return_value="manual")
    @patch.object(updater, "api")
    def test_concurrent_push_stops_publication(self, api, remote):
        api.side_effect = [self.pr(), None]
        self.assertIsNone(updater.current_pr("owner/repo", 1, "full", "abc"))

    @patch.object(updater, "api")
    def test_closed_pr_stays_closed(self, api):
        pr = self.pr()
        pr["state"] = "closed"
        api.return_value = pr
        self.assertIsNone(updater.current_pr("owner/repo", 1, "full", "abc"))
        self.assertEqual(api.call_count, 1)


class Stages(unittest.TestCase):
    def test_linux_failure_does_not_export_a_partial_artifact(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "flake.lock").write_text(json.dumps(lock("old")))
            with working_directory(directory), \
                 patch.object(updater, "proposal", return_value={}), \
                 patch.object(updater, "inventory", return_value={}), \
                 patch.object(updater, "run", side_effect=["", "", "base", ""]), \
                 patch.object(updater, "update_packages", side_effect=RuntimeError("failed")), \
                 patch.object(updater, "save_stage") as save:
                with self.assertRaisesRegex(RuntimeError, "failed"):
                    updater.prepare(Path(directory) / "artifact")
            save.assert_not_called()

    def test_empty_patch_can_be_transferred_without_git_apply(self):
        with tempfile.TemporaryDirectory() as directory:
            state = {"stage": "linux", "repo": "owner/repo", "base": "base"}
            (Path(directory) / "state.json").write_text(json.dumps(state))
            (Path(directory) / "update.patch").write_bytes(b"")
            with patch.dict("os.environ", {"GITHUB_REPOSITORY": "owner/repo"}), \
                 patch.object(updater, "run", side_effect=["base", "", "", ""]) as run:
                self.assertEqual(updater.load_stage(directory, "linux"), state)
            self.assertFalse(any(call.args[:2] == ("git", "apply")
                                 for call in run.call_args_list))

    def test_darwin_failure_does_not_export_a_completed_artifact(self):
        state = {"updated": ["linux-only", "shared"]}
        with patch.object(updater, "load_stage", return_value=state), \
             patch.object(updater, "update_packages", side_effect=RuntimeError("failed")) as update, \
             patch.object(updater, "save_stage") as save:
            with self.assertRaisesRegex(RuntimeError, "failed"):
                updater.darwin("/artifact")
        update.assert_called_once_with(skip=["linux-only", "shared"])
        save.assert_not_called()

    def test_stage_repo_base_and_clean_checkout_are_required(self):
        with tempfile.TemporaryDirectory() as directory:
            state = {"stage": "linux", "repo": "owner/repo", "base": "base"}
            (Path(directory) / "state.json").write_text(json.dumps(state))
            (Path(directory) / "update.patch").write_bytes(b"")
            cases = [
                ("darwin", "owner/repo", [], "stage or repository"),
                ("linux", "other/repo", [], "stage or repository"),
                ("linux", "owner/repo", ["different-base"], "checked-out base"),
                ("linux", "owner/repo", ["base", " M dirty"], "clean checkout"),
            ]
            for stage, repo, responses, error in cases:
                with self.subTest(stage=stage, repo=repo, responses=responses), \
                     patch.dict("os.environ", {"GITHUB_REPOSITORY": repo}), \
                     patch.object(updater, "run", side_effect=responses) as run:
                    with self.assertRaisesRegex(RuntimeError, error):
                        updater.load_stage(directory, stage)
                    self.assertFalse(any(call.args[:2] == ("git", "apply")
                                         for call in run.call_args_list))

    def test_master_advance_aborts_before_publication(self):
        state = {"repo": "owner/repo", "pr": None, "base": "old-base",
                 "expected": "", "branch": "automation/flake-full/id"}
        with patch.object(updater, "load_stage", return_value=state), \
             patch.object(updater, "run", side_effect=["", "new-base"]), \
             patch.object(updater, "api") as api:
            with self.assertRaisesRegex(RuntimeError, "master advanced"):
                updater.publish("/artifact")
        api.assert_not_called()

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_three_job_pipeline_carries_combined_patch_and_runs_shared_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, artifact = root / "source", root / "artifact"
            source.mkdir()
            real_run = updater.run
            real_run("git", "init", "--quiet", "--initial-branch=master", str(source))
            (source / "flake.lock").write_text(json.dumps(lock("old")))
            for name in ["linux-only", "shared", "darwin-only"]:
                path = source / "packages" / "by-name" / name
                path.mkdir(parents=True)
                (path / "package.nix").write_text("old\n")
            real_run("git", "add", ".", cwd=source)
            real_run("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                     "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
                     "commit", "--quiet", "-m", "fixture", cwd=source)
            base = real_run("git", "rev-parse", "HEAD", cwd=source)
            checkouts = [root / name for name in ["linux", "darwin", "publish"]]
            for checkout in checkouts:
                real_run("git", "clone", "--quiet", str(source), str(checkout))
            output = root / "output"
            state = {"repo": "owner/repo", "pr": None, "expected": "",
                     "branch": "automation/flake-full/test"}
            updated = []

            def packages(*, skip=()):
                available = ["linux-only", "shared"] if Path.cwd() == checkouts[0].resolve() else ["darwin-only", "shared"]
                selected = [name for name in available if name not in skip]
                updated.extend(selected)
                for name in selected:
                    (Path("packages/by-name") / name / "package.nix").write_text("new\n")
                # Include a previously untracked file and a binary in the patch.
                if "linux-only" in selected:
                    Path("packages/by-name/linux-only/package-lock.json").write_text('{"generated": true}\n')
                    Path("packages/by-name/linux-only/data.bin").write_bytes(b"\x00\xff")
                return selected

            def run(*args, **kwargs):
                if args == ("nix", "flake", "update"):
                    Path("flake.lock").write_text(json.dumps(lock("new")))
                    return ""
                return real_run(*args, **kwargs)

            with patch.dict("os.environ", {"GITHUB_REPOSITORY": "owner/repo", "GITHUB_OUTPUT": str(output)}), \
                 patch.object(updater, "proposal", return_value=state), \
                 patch.object(updater, "inventory", return_value={}), \
                 patch.object(updater, "update_packages", side_effect=packages), \
                 patch.object(updater, "run", side_effect=run), \
                 patch.object(updater, "api", return_value={"html_url": "https://example/pr"}) as api:
                with working_directory(checkouts[0]):
                    updater.prepare(artifact)
                self.assertIn(f"ready=true\nbase={base}\n", output.read_text())
                self.assertEqual(json.loads((artifact / "state.json").read_text())["stage"], "linux")
                api.assert_not_called()
                with working_directory(checkouts[1]):
                    updater.darwin(artifact)
                self.assertEqual(json.loads((artifact / "state.json").read_text())["stage"], "darwin")
                api.assert_not_called()
                with working_directory(checkouts[2]):
                    updater.publish(artifact)
                self.assertEqual(api.call_count, 1)
                self.assertIn("| nixpkgs | old | new |", api.call_args.args[3]["body"])
            self.assertEqual(updated, ["linux-only", "shared", "darwin-only"])
            for name in updated:
                self.assertEqual(real_run("git", "show", f"{state['branch']}:packages/by-name/{name}/package.nix",
                                          cwd=source), "new")
            self.assertEqual(real_run("git", "show", f"{state['branch']}:packages/by-name/linux-only/package-lock.json",
                                      cwd=source), '{"generated": true}')
            self.assertEqual((checkouts[2] / "packages/by-name/linux-only/data.bin").read_bytes(), b"\x00\xff")
            # Generation never advances master or touches the published branch.
            self.assertEqual(real_run("git", "rev-parse", "master", cwd=source), base)


class Publication(unittest.TestCase):
    def generate(self, pr=None, diff="flake.lock", no_tree_change=False):
        calls = []

        def run(*args, **kwargs):
            calls.append(args)
            if args[:3] == ("git", "diff", "--name-only"):
                return diff
            if args == ("git", "write-tree"):
                return "tree"
            if args[:2] == ("git", "rev-parse"):
                return {"HEAD": "new-sha", "FETCH_HEAD": "abc", "abc^{tree}":
                        "tree" if no_tree_change else "old-tree",
                        "abc^": "base", "origin/master": "base"}[args[2]]
            return ""

        live = dict(pr, head=dict(pr["head"], sha="new-sha")) if pr else None
        responses = []
        if pr:
            responses += [pr, pr, live, None] if diff else [pr, pr, None]
        else:
            responses += [{"html_url": "https://example/pr"}] if diff else []
        if no_tree_change:
            responses = [pr, pr, None]
        state = {"repo": "owner/repo", "pr": pr, "base": "base",
                 "expected": "abc" if pr else "",
                 "branch": pr["head"]["ref"] if pr else "automation/flake-full/new",
                 "old_lock": lock("a"), "before": {}}
        with patch.dict("os.environ", {"GITHUB_REPOSITORY": "owner/repo", "REFRESH_ONLY": "false"}), \
             patch.object(updater, "run", side_effect=run), \
             patch.object(updater, "api", side_effect=responses) as api, \
             patch.object(updater, "remote_revision", side_effect=["abc", "abc", "new-sha"]), \
             patch.object(updater, "inventory", return_value={}), \
             patch.object(updater, "load_stage", return_value=state) as load_stage, \
             patch.object(updater, "Path") as path:
            path.return_value.read_text.return_value = json.dumps(lock("b"))
            updater.publish("/artifact")
            load_stage.assert_called_once_with("/artifact", "darwin")
        return calls, api

    def test_creation_publishes_combined_result_without_rerunning_updates(self):
        calls, api = self.generate()
        self.assertNotIn(("nix", "flake", "update"), calls)
        self.assertIn("| nixpkgs | a | b |", api.call_args.args[3]["body"])
        push = next(c for c in calls if c[:2] == ("git", "push"))
        self.assertTrue(push[2].endswith(":"))
        self.assertTrue(updater.state_of({"body": api.call_args.args[3]["body"]})["managed"])

    def test_package_only_update_is_staged_and_published(self):
        calls, api = self.generate(diff="packages/by-name/example/package.nix")
        self.assertIn(("git", "add", "--", "packages/by-name/example/package.nix"), calls)
        self.assertEqual(api.call_args.args[1:3], ("pulls", "POST"))

    def test_unexpected_changes_are_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "outside flake.lock and packages/"):
            self.generate(diff=".github/workflows/update.yml")

    def test_refresh_preserves_notes_and_uses_lease(self):
        pr = Ownership().pr()
        pr["body"] = "User notes\n" + pr["body"]
        calls, api = self.generate(pr)
        self.assertIn(("git", "push", "--force-with-lease=refs/heads/automation/flake-full/id:abc",
                       "origin", "HEAD:refs/heads/automation/flake-full/id"), calls)
        body = api.call_args.args[3]["body"]
        self.assertTrue(body.startswith("User notes"))
        self.assertEqual(updater.state_of({"body": body})["revision"], "new-sha")

    def test_empty_update_closes_only_after_leased_deletion(self):
        calls, api = self.generate(Ownership().pr(), diff="")
        self.assertIn(("git", "push", "--force-with-lease=refs/heads/automation/flake-full/id:abc",
                       "origin", ":refs/heads/automation/flake-full/id"), calls)
        self.assertEqual(api.call_args.args[3], {"state": "closed"})

    def test_unchanged_tree_can_add_report_without_push(self):
        calls, api = self.generate(Ownership().pr(), no_tree_change=True)
        self.assertFalse(any(c[:2] == ("git", "push") for c in calls))
        self.assertIn("## Updated flake inputs", api.call_args.args[3]["body"])


if __name__ == "__main__":
    unittest.main()
