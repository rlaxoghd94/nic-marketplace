"""Acceptance tests: which files are not sent to a model, and which untracked files `plan` names (R14-AC1..AC4).

    python3 -m unittest discover -s scripts -p 'test_health_secrets.py' -v
"""
import unittest

import health_fixture

health_fixture.guard()

SOURCE = "src/app.py"
# The names R14 adds.
ADDED = (".envrc", "prod.tfvars", "prod.tfvars.json", "terraform.tfstate", "terraform.tfstate.backup",
         ".git-credentials", "id_ecdsa", "id_dsa.pub", "kubeconfig", "dev.kubeconfig", "service-account-prod.json",
         "release.keystore", "host.ppk", ".htpasswd", ".dockercfg", "deploy/Prod.TFVARS")
# The same rules in another case and another folder.
ADDED_ELSEWHERE = ("ops/a/.ENVRC", "ops/a/ID_ECDSA_SK", "ops/a/KubeConfig", "ops/a/Service-Account.JSON",
                   "ops/a/STAGE.KUBECONFIG", "ops/a/main.TFSTATE")
CARRIED_OVER = (".env", ".env.local", ".netrc", "id_rsa", "secrets.yaml", "server.pem")
TEXT = "value = 1\n"


class Secrets(health_fixture.HealthCase):
    def repo(self, committed, untracked=()):
        """A scratch repository with SOURCE and `committed` tracked and `untracked` written after the commit.
        Every file holds the same dummy line."""
        repo = self.make_repo("alpha-svc", files={name: TEXT for name in (SOURCE,) + tuple(committed)})
        # A global ignore file of the machine must not decide what the test is about.
        tracked = set(self.git(repo, "ls-files").splitlines())
        missing = [name for name in committed if name not in tracked]
        if missing:
            self.git(repo, "add", "-f", *missing)
            self.git(repo, "commit", "-q", "-m", "forced")
        for name in untracked:
            self.put(repo, name, TEXT)
        return repo

    def plan(self, repo):
        """`HK plan`: (the JSON it printed, the paths of `files` in the map it wrote)."""
        planned = self.ok(self.hk("plan", repo=repo))
        return planned, set(self.read_json(planned["records"], "map.json")["files"])

    def test_r14_ac1_the_added_secret_names_are_not_in_the_map(self):
        _, files = self.plan(self.repo(ADDED))
        self.assertIn(SOURCE, files)
        self.assertEqual(sorted(files & set(ADDED)), [])

    def test_r14_ac1_case_and_folder_do_not_matter(self):
        _, files = self.plan(self.repo(ADDED_ELSEWHERE))
        self.assertIn(SOURCE, files)
        self.assertEqual(sorted(files & set(ADDED_ELSEWHERE)), [])

    def test_r14_ac2_the_carried_over_names_are_still_not_in_the_map(self):
        _, files = self.plan(self.repo(CARRIED_OVER))
        self.assertIn(SOURCE, files)
        self.assertEqual(sorted(files & set(CARRIED_OVER)), [])

    def test_r14_ac3_plan_counts_the_untracked_files_and_names_the_first_ten(self):
        # Written out of order, and spread over folders, so that only sorting by path gives the expected ten.
        new = ["zz/a.py", "src/n09.py", "b.py", "src/n01.py", "aa/z.py", "src/n00.py",
               "src/n05.py", "src/n03.py", "src/n07.py", "a.py", "src/n02.py", "src/n04.py"]
        repo = self.make_repo("alpha-svc", files={SOURCE: TEXT, ".gitignore": "hidden.py\n"})
        for name in new + ["hidden.py"]:
            self.put(repo, name, TEXT)
        planned, files = self.plan(repo)
        self.assertLessEqual(set(new), files)  # untracked files are still reviewed
        self.assertNotIn("hidden.py", files)
        self.assertEqual(planned.get("untracked"), {"count": 12, "names": sorted(new)[:10]})

    def test_r14_ac3_without_untracked_files_the_count_is_zero(self):
        planned, _ = self.plan(self.repo(()))
        self.assertEqual(planned.get("untracked"), {"count": 0, "names": []})

    def test_r14_ac3_a_plan_with_nothing_to_do_still_names_them(self):
        repo = self.repo((), untracked=["new.py"])
        self.complete(repo)
        planned = self.ok(self.hk("plan", repo=repo))
        self.assertEqual(planned["status"], "complete", planned)
        self.assertEqual(planned.get("untracked"), {"count": 1, "names": ["new.py"]})

    def test_r14_ac4_an_untracked_secret_is_left_out_and_not_counted(self):
        planned, files = self.plan(self.repo((), untracked=[".envrc", "new.py"]))
        self.assertNotIn(".envrc", files)
        self.assertEqual(planned.get("untracked"), {"count": 1, "names": ["new.py"]})


if __name__ == "__main__":
    unittest.main()
