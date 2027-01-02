"""Opt-in host-only GitLab write workspaces. One new branch and one draft MR."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import quote

from .gitlab_checkout_profiles import checkout_targets
from .gitlab_read import GitLabProjectTransport
from .gitlab_read_contracts import decode_json, project_projection
from .tool_definitions import ToolAccessError


def enabled():
    return os.environ.get('PLATFORM_GITLAB_DRAFTS')=='1'


def target_for(connector,repository):
    if not enabled() or connector.provider.lower()!='gitlab':
        raise ToolAccessError('GitLab draft publication disabled.')
    target = checkout_targets(connector).get(repository)
    if not target:
        raise ToolAccessError('GitLab project unavailable.')
    return target


def binding(target):
    value = [target.connection.server,target.connection.ca_pem,target.project_id,target.repository]
    return hashlib.sha256(json.dumps(value,separators=(',',':')).encode()).hexdigest()


def _write_token(connector,target):
    try:
        profiles = decode_json(os.environ['PLATFORM_GITLAB_DRAFT_PROFILES'].encode())
        grant = profiles[connector.organization_id][connector.id][str(target.project_id)]
        if (set(grant)=={'binding','token','ci_disabled'} and grant['binding']==binding(target)
                and grant['ci_disabled'] is True and grant['token']!=target.token
                and re.fullmatch(r'[A-Za-z0-9._~-]{1,4096}',grant['token'])):
            return grant['token']
    except (KeyError,ValueError,TypeError,RuntimeError):
        pass
    raise ToolAccessError('A separate scoped GitLab draft credential is required.')


def _request(target,authorize,path='',*,payload=None,params=None,token=None):
    authorize()
    with GitLabProjectTransport(target.connection,target.project_id,lambda:target.token) as transport:
        url = f'/api/v4/projects/{target.project_id}'+path
        deadline = time.monotonic()+target.connection.response_budget_seconds
        with transport.client.stream('POST' if payload else 'GET',url,json=payload,params=params,
                headers={'PRIVATE-TOKEN':token or target.token,'Accept-Encoding':'identity','Cookie':''}) as reply:
            if (reply.status_code!=(201 if payload else 200) or reply.headers.get('x-next-page')
                    or reply.headers.get('content-encoding','identity')!='identity'):
                raise ToolAccessError('GitLab publication could not be verified.')
            data = bytearray()
            for chunk in reply.iter_raw(chunk_size=16384):
                data.extend(chunk)
                if len(data)>524288 or time.monotonic()>=deadline:
                    raise ToolAccessError('GitLab publication response outside limits.')
            value = decode_json(bytes(data),allow_list=params is not None)
    authorize()
    return value


def _project(target,authorize):
    raw = _request(target,authorize)
    if (project_projection(raw,target.project_id)['path_with_namespace']!=target.repository
            or raw.get('builds_access_level')!='disabled' or raw.get('archived') is not False):
        raise ToolAccessError('Expected an active, CI-disabled GitLab publication project.')


def _head(target,authorize,branch):
    value = _request(target,authorize,'/repository/branches/'+quote(branch,safe=''))
    commit = value.get('commit',{}).get('id')
    if value.get('name')!=branch or not isinstance(commit,str) or not re.fullmatch('[0-9a-f]{40}',commit):
        raise ToolAccessError('Unverified GitLab branch.')
    return commit


def _git_remote(workspace,target,token,*args):
    from .repo_workspace import _git_env,_run
    work = Path(workspace['worktree'])
    ca = Path(workspace['root'])/'gitlab-ca.pem'
    if not ca.exists():
        with ca.open('xb') as handle:
            handle.write(target.connection.ca_pem.encode())
    if ca.is_symlink() or ca.read_bytes()!=target.connection.ca_pem.encode():
        raise ToolAccessError('GitLab certificate binding changed.')
    env = _git_env(work)
    url = target.connection.server.rstrip('/')+'/'+target.repository+'.git'
    n = int(env['GIT_CONFIG_COUNT'])
    env.update(GIT_SSL_CAINFO=str(ca),GIT_CONFIG_COUNT=str(n+1))
    env[f'GIT_CONFIG_KEY_{n}'] = 'http.'+url+'.extraHeader'
    env[f'GIT_CONFIG_VALUE_{n}'] = 'Authorization: Basic '+base64.b64encode(('oauth2:'+token).encode()).decode()
    return _run(['git',f"--git-dir={workspace['gitdir']}",f'--work-tree={work}',
                 *(url if arg=='@remote' else arg for arg in args)],env)


def checkout(workspace,connector,config,authorize):
    from .repo_workspace import _git
    target = target_for(connector,config.repository)
    _write_token(connector,target)
    _project(target,authorize)
    commit = _head(target,authorize,config.ref)
    Path(workspace['worktree']).mkdir(mode=0o700)
    _git(workspace,'init','--template=','--initial-branch='+config.ref)
    authorize()
    _git_remote(workspace,target,target.token,'fetch','--no-tags','--depth=1','--no-recurse-submodules',
                '@remote','refs/heads/'+config.ref)
    if _git(workspace,'rev-parse','FETCH_HEAD').strip()!=commit:
        raise ToolAccessError('GitLab base changed during checkout.')
    if any(line.startswith(('160000 ','120000 ')) for line in _git(workspace,'ls-tree','-r',commit).splitlines()):
        raise ToolAccessError('Links and submodules are not supported in write workspaces.')
    _git(workspace,'update-ref','refs/heads/'+config.ref,commit)
    _git(workspace,'read-tree',commit)
    _git(workspace,'checkout-index','--all')
    authorize()
    workspace.update(provider='gitlab',project_id=target.project_id,source_sha256=binding(target),
                     repository_cache={'hit':False})


def pin(value,meta):
    iid = value.get('iid')
    url = value.get('web_url')
    refs = value.get('diff_refs')
    project = meta['project_id']
    if (type(iid) is not int or not 0<iid<2**53 or value.get('draft') is not True
            or not isinstance(url,str) or not url.startswith('https://')
            or not url.endswith(f"/{meta['repository']}/-/merge_requests/{iid}")
            or value.get('state')!='opened' or value.get('sha')!=meta['head']
            or any(type(value.get(k)) is not int or value[k]!=project for k in
                   ('project_id','source_project_id','target_project_id'))
            or value.get('source_branch')!=meta['branch'] or value.get('target_branch')!=meta['base_branch']
            or not isinstance(refs,dict) or refs.get('head_sha')!=meta['head']
            or refs.get('start_sha')!=meta['commit'] or refs.get('base_sha')!=meta['commit']):
        raise ValueError('Unverified GitLab draft identity.')
    return dict(number=iid,draft=True,provider='gitlab',project_id=project,
                url_sha256=hashlib.sha256(url.encode()).hexdigest(),
                head=dict(sha=meta['head'],ref=meta['branch']),base=dict(sha=meta['commit'],ref=meta['base_branch']))


def _draft(target,authorize,meta,iid):
    if type(iid) is not int or not 0<iid<2**53:
        raise ToolAccessError('GitLab draft identity unavailable.')
    value = _request(target,authorize,f'/merge_requests/{iid}')
    url = f"{target.connection.server.rstrip('/')}/{target.repository}/-/merge_requests/{iid}"
    if value.get('iid')!=iid or value.get('web_url')!=url:
        raise ToolAccessError('Unexpected GitLab draft URL.')
    pin(value,meta)
    return value


def publish(db,step,workspace,connector,config,branch,commit,title,patch,count):
    from storage import workspace_effects as effects
    from .repo_workspace import authorize_workspace
    target = target_for(connector,config.repository)
    token = _write_token(connector,target)

    def authorize():
        current,_ = authorize_workspace(db,workspace['execution_id'],step,config)
        if (target_for(current,config.repository)!=target or _write_token(current,target)!=token
                or binding(target)!=workspace['source_sha256'] or workspace['project_id']!=target.project_id):
            raise ToolAccessError('GitLab publication authority changed.')

    _project(target,authorize)
    if _head(target,authorize,config.ref)!=workspace['commit']:
        raise ToolAccessError('GitLab base moved before publication.')
    operation = effects.start_push(db,workspace,step,branch,commit,hashlib.sha256(patch).hexdigest(),patch=patch)
    authorize()
    _git_remote(workspace,target,token,'push','--no-verify',f'--force-with-lease=refs/heads/{branch}:',
                '@remote',f'{commit}:refs/heads/{branch}')
    if _head(target,authorize,branch)!=commit:
        raise ToolAccessError('GitLab push requires reconciliation.')
    effects.confirm_push(db,operation)
    if _head(target,authorize,config.ref)!=workspace['commit']:
        raise ToolAccessError('GitLab base moved after publication.')
    effects.start_draft(db,operation,step)
    created = _request(target,authorize,'/merge_requests',token=token,payload={
        'title':'Draft: '+title,'source_branch':branch,'target_branch':config.ref})
    value = _draft(target,authorize,dict(workspace,branch=branch,head=commit),created.get('iid'))
    receipt = effects.confirm_draft(db,operation,value)
    return dict(changed=True,branch=branch,commit=commit,changed_files=count,pull_request_url=value['web_url'],
                pull_request_number=value['iid'],draft=True,pull_request=receipt,operation_id=operation,provider='gitlab')


def reconcile(db,meta,operation,current_connector,draft):
    from storage import workspace_effects as effects
    target = target_for(current_connector(),meta['repository'])

    def authorize():
        if target_for(current_connector(),meta['repository'])!=target:
            raise ValueError('GitLab reconciliation authority changed.')

    if binding(target)!=meta['source_sha256'] or target.project_id!=meta['project_id']:
        raise ValueError('GitLab project changed.')
    _project(target,authorize)
    if _head(target,authorize,meta['branch'])!=meta['head']:
        raise ValueError('Divergent GitLab source branch.')
    if not draft:
        effects.confirm_push(db,operation)
        return 'PUSH_CONFIRMED'
    rows = _request(target,authorize,'/merge_requests',params=dict(scope='all',state='all',per_page=2,
                    source_branch=meta['branch'],target_branch=meta['base_branch']))
    if not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict):
        raise ValueError('No unique GitLab draft.')
    effects.confirm_draft(db,operation,_draft(target,authorize,meta,rows[0].get('iid')))
    return 'DRAFT_CONFIRMED'
