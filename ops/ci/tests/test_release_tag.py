from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "ops/release"))

import tag as release_tag


SHA = "a" * 40
OTHER = "b" * 40
VERSION = "0.2.7"


class FakeGit:
    def __init__(self, *, branch="main", github_main=SHA, gitlab_main=SHA, github_tag=None, gitlab_tag=None, version=VERSION):
        self.branch = branch
        self.version = version
        self.tag_ref = f"refs/tags/v{version}"
        self.local_tag = None
        self.remote = {
            "github": {f"refs/heads/{branch}": github_main, self.tag_ref: github_tag},
            "gitlab": {f"refs/heads/{branch}": gitlab_main, self.tag_ref: gitlab_tag},
        }
        self.pushes = []

    def __call__(self, *args, root=ROOT, check=True):
        if args == ("branch", "--show-current"):
            return self.branch
        if args == ("rev-parse", "HEAD"):
            return SHA
        if args[:2] == ("rev-parse", "--verify"):
            assert args[2] == f"v{self.version}^{{commit}}"
            return self.local_tag or ""
        if args[:4] == ("diff", "--name-only", "HEAD", "--"):
            return ""
        if args[0] == "ls-remote":
            remote, ref = args[1], args[2]
            value = self.remote[remote].get(ref)
            return f"{value}\t{ref}" if value else ""
        if args[0] == "tag":
            assert args == ("tag", f"v{self.version}", SHA)
            self.local_tag = SHA
            return ""
        if args[0] == "push":
            remote = args[1]
            assert args[2] == f"{self.tag_ref}:{self.tag_ref}"
            self.remote[remote][self.tag_ref] = self.local_tag
            self.pushes.append(remote)
            return ""
        raise AssertionError(args)


def prepare(monkeypatch, fake):
    monkeypatch.setattr(release_tag, "git", fake)
    monkeypatch.setattr(release_tag, "check_version", lambda *args: None)
    monkeypatch.setattr(release_tag, "baseline", lambda *args, **kwargs: None)


def test_tag_pushes_github_then_gitlab_and_is_idempotent(monkeypatch):
    fake = FakeGit()
    prepare(monkeypatch, fake)

    assert release_tag.tag(VERSION) == SHA
    assert fake.pushes == ["github", "gitlab"]
    assert release_tag.tag(VERSION) == SHA
    assert fake.pushes == ["github", "gitlab"]


def test_tag_resumes_when_github_already_has_same_tag(monkeypatch):
    fake = FakeGit(github_tag=SHA)
    prepare(monkeypatch, fake)

    release_tag.tag(VERSION)

    assert fake.pushes == ["gitlab"]


def test_tag_refuses_remote_tag_conflict(monkeypatch):
    fake = FakeGit(github_tag=OTHER)
    prepare(monkeypatch, fake)

    with pytest.raises(RuntimeError, match="refusing to move"):
        release_tag.tag(VERSION)
    assert fake.pushes == []


def test_tag_refuses_unsynchronized_main(monkeypatch):
    fake = FakeGit(github_main=OTHER)
    prepare(monkeypatch, fake)

    with pytest.raises(RuntimeError, match="HEAD must match main"):
        release_tag.tag(VERSION)
    assert fake.pushes == []


def test_tag_accepts_the_maintenance_branch_of_its_series(monkeypatch):
    fake = FakeGit(branch="release/0.4", version="0.4.3")
    prepare(monkeypatch, fake)

    assert release_tag.tag("0.4.3") == SHA
    assert fake.pushes == ["github", "gitlab"]


def test_tag_refuses_a_version_from_another_series(monkeypatch):
    fake = FakeGit(branch="release/0.4")
    prepare(monkeypatch, fake)

    with pytest.raises(RuntimeError, match="main or the version's release/X.Y"):
        release_tag.tag("0.5.0")
    assert fake.pushes == []


def test_tag_refuses_unsynchronized_maintenance_branch(monkeypatch):
    fake = FakeGit(branch="release/0.4", version="0.4.3", github_main=OTHER)
    prepare(monkeypatch, fake)

    with pytest.raises(RuntimeError, match="HEAD must match release/0.4"):
        release_tag.tag("0.4.3")
    assert fake.pushes == []
