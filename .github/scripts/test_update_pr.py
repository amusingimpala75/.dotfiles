import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("update_pr", Path(__file__).with_name("update-pr.py"))
updater = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)


def lock(rev):
    return {"root": "root", "nodes": {"root": {"inputs": {"nixpkgs": "nixpkgs"}},
                      "nixpkgs": {"locked": {"rev": rev}}}}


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

    def test_same_version_rebuild_including_vendored_emacs(self):
        old = {"name": "custom-emacs", "version": "30.2",
               "drvPath": "/nix/store/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-custom-emacs.drv"}
        new = dict(old, drvPath="/nix/store/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb-custom-emacs.drv")
        report = updater.summary(lock("a"), lock("b"),
                                 {"packages/aarch64-darwin": [old]},
                                 {"packages/aarch64-darwin": [new]})
        self.assertIn("### packages/aarch64-darwin", report)
        self.assertIn("| custom-emacs | 30.2 (build aaaaaaaaaaaa) | 30.2 (build bbbbbbbbbbbb) |", report)
        self.assertEqual(updater.package_changes([old, old], [old]), [])
        self.assertEqual(updater.package_changes([old], [dict(new, version="31")]),
                         [("custom-emacs", "30.2", "31")])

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
        self.assertIn("No package changes.", updater.summary(lock("a"), lock("b"), {}, {}))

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
        updater.main()
        run.assert_not_called()

    @patch.dict("os.environ", {"GITHUB_REPOSITORY": "owner/repo"})
    @patch.object(updater, "run")
    @patch.object(updater, "api")
    def test_takeover_never_runs_update(self, api, run):
        api.side_effect = [[ [self.pr("manual")] ], None]
        updater.main()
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


class Generation(unittest.TestCase):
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
        responses = [[[pr]] if pr else [[]]]
        if pr:
            responses += [pr, live, None] if diff else [pr, None]
        else:
            responses += [{"html_url": "https://example/pr"}] if diff else []
        if no_tree_change:
            responses = [[[pr]], pr, None]
        with patch.dict("os.environ", {"GITHUB_REPOSITORY": "owner/repo", "REFRESH_ONLY": "false"}), \
             patch.object(updater, "run", side_effect=run), \
             patch.object(updater, "api", side_effect=responses) as api, \
             patch.object(updater, "remote_revision", side_effect=["abc", "abc", "new-sha"]), \
             patch.object(updater, "inventory", side_effect=[{}, {}]), \
             patch.object(updater, "Path") as path:
            path.return_value.read_text.side_effect = [json.dumps(lock("a")), json.dumps(lock("b"))]
            updater.main()
        return calls, api

    def test_creation_updates_every_input_and_reports(self):
        calls, api = self.generate()
        self.assertIn(("nix", "flake", "update"), calls)
        self.assertIn("| nixpkgs | a | b |", api.call_args.args[3]["body"])
        push = next(c for c in calls if c[:2] == ("git", "push"))
        self.assertTrue(push[2].endswith(":"))
        self.assertTrue(updater.state_of({"body": api.call_args.args[3]["body"]})["managed"])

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
