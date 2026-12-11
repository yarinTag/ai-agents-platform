"""Verify exact inverse Git changes against objects in a real local repository."""
import os
import subprocess

from integrations.github_revert_evidence import discover_revert, verified_revert


class LocalGitObjects:
    """Expose a local Git repository through the verifier's read-only object interface."""
    def __init__(self, directory):
        self.directory = directory
        self.environment = dict(os.environ, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                                GIT_TERMINAL_PROMPT='0', LC_ALL='C')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.directory), *args],
                                       env=self.environment, stderr=subprocess.PIPE).decode().rstrip('\n')

    def get(self, suffix, params=None):
        if suffix.startswith('git/ref/'):
            ref = 'refs/' + suffix.removeprefix('git/ref/')
            return {'ref': ref, 'object': {'type': 'commit', 'sha': self.git('rev-parse', ref)}}
        if suffix.startswith('git/commits/'):
            oid = suffix.rsplit('/', 1)[1]
            commit, *parents = self.git('rev-list', '--parents', '-n', '1', oid).split()
            return {'sha': commit, 'tree': {'sha': self.git('show', '-s', '--format=%T', oid)},
                    'parents': [{'sha': parent} for parent in parents]}
        if suffix.startswith('compare/'):
            first, second = suffix.removeprefix('compare/').split('...')
            base = self.git('merge-base', first, second)
            left, right = map(int, self.git('rev-list', '--left-right', '--count', first + '...' + second).split())
            return {'base_commit': {'sha': first}, 'merge_base_commit': {'sha': base}, 'behind_by': left,
                    'status': 'ahead' if not left and right else 'diverged'}
        assert suffix.startswith('git/trees/')
        oid = suffix.rsplit('/', 1)[1]
        entries = []
        for line in self.git('ls-tree', '-z', oid).split('\x00'):
            if line:
                facts, name = line.split('\t', 1)
                mode, kind, sha = facts.split()
                entries.append({'mode': mode, 'type': kind, 'sha': sha, 'path': name})
        return {'sha': oid, 'truncated': False, 'tree': entries}

    def pages(self, suffix, maximum, params):
        assert suffix == 'commits' and maximum == 1
        commits = self.git('rev-list', '--max-count=101', params['sha']).splitlines()
        return [
            {'sha': oid, 'commit': {'message': self.git('show', '-s', '--format=%B', oid)}}
            for oid in commits[:100]
        ], len(commits) >= 100


def test_only_an_exact_inverse_on_the_target_branch_is_verified(tmp_path):
    repo = LocalGitObjects(tmp_path)
    repo.git('init', '-b', 'main')
    repo.git('config', 'user.name', 'Detached test')
    repo.git('config', 'user.email', 'test@example.invalid')
    (tmp_path / 'changed').write_text('original', encoding='utf-8')
    repo.git('add', '.')
    repo.git('commit', '-m', 'Initial')
    repo.git('checkout', '-b', 'original-pr')
    (tmp_path / 'folder').mkdir()
    (tmp_path / 'folder' / 'added').write_text('new', encoding='utf-8')
    (tmp_path / 'changed').write_text('modified', encoding='utf-8')
    repo.git('add', '.')
    repo.git('commit', '-m', 'PR files')
    repo.git('checkout', 'main')
    repo.git('merge', '--no-ff', 'original-pr', '-m', 'Merge PR')
    merged = repo.git('rev-parse', 'HEAD')
    (tmp_path / 'folder' / 'extra').write_text('unrelated', encoding='utf-8')
    repo.git('add', '.')
    repo.git('commit', '-m', 'Revert message only', '-m', f'This reverts commit {merged}.')
    wrong = repo.git('rev-parse', 'HEAD')
    repo.git('checkout', '-b', 'revert-pr')
    repo.git('revert', '--no-edit', '-m', '1', merged)
    unmerged = repo.git('rev-parse', 'HEAD')
    assert verified_revert(repo, 'main', merged, wrong) is None
    assert verified_revert(repo, 'main', merged, unmerged) is None
    assert discover_revert(repo, 'main', merged).candidate is None
    repo.git('checkout', 'main')
    repo.git('merge', '--no-ff', 'revert-pr', '-m', 'Merge undo')
    candidate = repo.git('rev-parse', 'HEAD')
    assert verified_revert(repo, 'main', merged, candidate) == candidate
    discovered = discover_revert(repo, 'main', merged)
    assert discovered.candidate in {unmerged, candidate}
    assert discovered.observed_tip == candidate
    repo.git('checkout', '-b', 'custom-undo', wrong)
    repo.git('revert', '--no-edit', '-m', '1', merged)
    repo.git('commit', '--amend', '-m', 'Undo rollout after review')
    custom = repo.git('rev-parse', 'HEAD')
    assert discover_revert(repo, 'custom-undo', merged).candidate == custom
