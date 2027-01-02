"""Offline checks of GitLab host authority and real isolated Git operations."""
import json
from types import SimpleNamespace

import pytest

from governance.registry import capability
from integrations.gitlab_drafts import _write_token, binding, target_for
from integrations.repo_workspace import _git, workspace_configuration, publish_workspace
from integrations.tool_definitions import ToolAccessError
from runtime.env_hygiene import strip_secrets


def test_gitlab_writer_is_scoped_and_opt_in(monkeypatch):
    connector = SimpleNamespace(provider='gitlab',id='git',organization_id='org',
                                configuration={'allowed_repos':['team/group/project']})
    read = {'connection':{'server':'https://git.example.invalid','ca_pem':'isolated'},
            'projects':{'17':{'repository':'team/group/project','token':'read-only'}}}
    monkeypatch.setenv('PLATFORM_WORKFLOW_GITLAB_CHECKOUTS','1')
    monkeypatch.setenv('PLATFORM_GITLAB_CHECKOUT_PROFILES',json.dumps({'org':{'git':read}}))
    monkeypatch.delenv('PLATFORM_GITLAB_DRAFTS',raising=False)
    assert capability('gitlab.open_pull_request') is None
    with pytest.raises(ToolAccessError):
        target_for(connector,'team/group/project')
    monkeypatch.setenv('PLATFORM_GITLAB_DRAFTS','1')
    assert capability('gitlab.open_pull_request').server_only
    target = target_for(connector,'team/group/project')
    key = 'PLATFORM_GITLAB_DRAFT_PROFILES'
    monkeypatch.setenv('PLATFORM_AGENT_ENV_PASSTHROUGH',key)
    grant = dict(binding=binding(target),token='write-only',ci_disabled=True)
    for change in ({'token':target.token},{'ci_disabled':False},{'binding':'a'*64},{'extra':1},{}):
        data = json.dumps({'org':{'git':{'17':dict(grant,**change)}}})
        monkeypatch.setenv(key,data)
        assert key not in strip_secrets({key:data})
        if change:
            with pytest.raises(ToolAccessError):
                _write_token(connector,target)
        else:
            assert _write_token(connector,target)=='write-only'


def test_gitlab_workspace_ref_and_ci_rename(tmp_path):
    params = dict(provider='gitlab',connector_id='git',repository='team/group/project',mode='write')
    step = SimpleNamespace(type='agent',params={'workspace':params},mcp_servers=[])
    with pytest.raises(ValueError):
        workspace_configuration(step)
    params['ref']='main'
    assert workspace_configuration(step).provider=='gitlab'
    root = tmp_path/'repo'
    root.mkdir()
    workspace = dict(params,worktree=root,gitdir=tmp_path/'git',base_branch='main')
    _git(workspace,'init','--template=','--initial-branch=main')
    (root/'.gitlab-ci.yml').write_text('build: {}')
    _git(workspace,'add','--all','--','.')
    _git(workspace,'-c','user.name=Fixture','-c','user.email=test@example.invalid','commit','-m','base')
    (root/'.gitlab-ci.yml').rename(root/'other.yml')
    with pytest.raises(ToolAccessError,match='CI workflows'):
        publish_workspace(None,step,workspace,'')
