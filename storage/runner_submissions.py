"""Atomic v5 task + DAG admission. Durable queue entries carry no bearer authority."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from uuid import uuid4

from governance.sandbox_profile import SandboxAttempt
from runner.input_payload import canonical, encode_input_payload
from runner.models import RunnerPlan
from workflows.runner_admission import resolve_runner_profile
from workflows.runner_pilot import Barrier, Step, current_policy, fingerprint, parse_workflow
from .postgres_budget_hierarchy import pg_check_ancestor_budgets
from .postgres_identity import load_actor
from .postgres_live_ports import BudgetExceededError
from .runner_postgres import PostgresRunnerJournal, RunnerConflict


def _require(ok):
    if not ok:
        raise RunnerConflict('Current isolated submission authority unavailable.')


def _identity(cursor, org, policy, epoch, oidc_digest):
    cursor.execute("""SELECT 1 FROM installation_cutover_decisions d JOIN oidc_installation o
        USING (organization_id) JOIN sandbox_runner_installations i
        ON i.organization_id=o.organization_id AND i.installation_id=o.installation_id
        WHERE d.organization_id=%s AND d.state='STAGED' AND d.live_epoch=%s AND NOT d.recovery_hold
        AND o.epoch=d.live_epoch AND i.recovery_epoch=d.live_epoch AND o.installation_id=%s
        AND o.digest=%s AND o.expires IS NULL FOR SHARE""", (org, epoch, policy.installation, oidc_digest))
    _require(cursor.fetchone())


def _agent(cursor, org, identifier, policy):
    cursor.execute("""SELECT id,department_id,system_prompt,model,runtime_provider,updated_at
        FROM agents WHERE organization_id=%s AND id=%s FOR SHARE""", (org, identifier))
    row = cursor.fetchone()
    _require(row and row['department_id'] and row['runtime_provider'] == 'sandbox_runner'
             and row['model'] == policy.model)
    return dict(row)


def _workflow(cursor, org, identifier):
    cursor.execute("""SELECT id,department_id,revision,definition_json FROM workflows
        WHERE organization_id=%s AND id=%s AND is_active=1 FOR SHARE""", (org, identifier))
    wf = cursor.fetchone()
    _require(wf and wf['department_id'] and wf['revision'] > 0)
    return wf, parse_workflow(wf['definition_json'])


def _input(plan, policy, agent, task, prompt, kind, artifacts=()):
    extra = {}
    if artifacts:
        extra['artifacts'] = {a['source']['resource_id']:a['snapshot'] for a in artifacts}
    values = [('task', task, prompt.encode()),
              ('configuration', agent['id'], canonical({
                  'system_prompt': agent['system_prompt'], 'model': policy.model, 'tools': [],
                  'max_output_tokens': policy.max_output_tokens, 'kind': kind, **extra}))]
    sources = [dict(source=dict(resource_id=key, version=hashlib.sha256(content).hexdigest(),
                                 classification=category, intended_use='isolated-inference'), content=content)
               for category, key, content in values]
    sources.extend(dict(source=a['source'],content=a['content']) for a in artifacts)
    return encode_input_payload(plan, policy.installation, sources, None)


def _enqueue(cursor, submission, agent, task, prompt, profile, policy, artifacts=()):
    @contextmanager
    def same_transaction():
        yield cursor.connection
    journal = PostgresRunnerJournal(same_transaction)
    now = journal.now(cursor)
    org = submission['organization_id']
    attempt = SandboxAttempt(organization_id=org, attempt_id=uuid4().hex, profile_sha256=profile.fingerprint())
    plan = RunnerPlan(attempt=attempt, profile=profile, agent_id=agent['id'],
        initiator_id=submission['initiator_id'], environment_id='env-' + uuid4().hex,
        domain_id='private-' + uuid4().hex, base_version=0, config_revision=policy.revision,
        input_sha256='0' * 64, requested_at=now, deadline_at=now + profile.deadline_seconds)
    payload = _input(plan, policy, agent, task, prompt, submission['kind'], artifacts)
    plan = plan.model_copy(update={'input_sha256': hashlib.sha256(payload).hexdigest()})
    journal.create(plan, policy.installation, submission['execution_id'])
    cursor.execute("""UPDATE sandbox_runner_attempts SET submission_task_id=%s WHERE organization_id=%s
                      AND attempt_id=%s AND submission_task_id IS NULL""", (task, org, attempt.attempt_id))
    _require(cursor.rowcount == 1)
    cursor.execute("""UPDATE sandbox_runner_queue SET attempt_id=%s
        WHERE organization_id=%s AND task_id=%s AND attempt_id IS NULL""", (attempt.attempt_id, org, task))
    _require(cursor.rowcount == 1)


def submit(store, actor, oidc_digest, *, kind, request_id, identifier, prompt):
    org, user = actor.organization_id, actor.user_id
    _require(user and not actor.service and kind in ('task','workflow','playground'))
    policy, profiles = current_policy(org)
    digest = fingerprint([kind, identifier, prompt])
    with store.transaction(org) as cursor:
        cursor.execute("SELECT id FROM organizations WHERE organization_id=%s AND id=%s FOR UPDATE", (org, org))
        current = load_actor(cursor, org, user, selected_department=actor.selected_department)
        _identity(cursor, org, policy, store.config.recovery_epoch, oidc_digest)
        wf = None
        size = 'small'
        if kind == 'task':
            steps = [Step(key='direct', agent_id=identifier, prompt_template=prompt)]
        else:
            wf, definition = _workflow(cursor, org, identifier)
            steps = definition.steps
            size = definition.settings.machine_size
        barriers = [s for s in steps if isinstance(s, Barrier)]
        if any(isinstance(s,Step) and s.publish_artifact for s in steps):
            _require(kind=='workflow' and policy.artifact_retention_seconds)
        if barriers:
            from .runner_reviews import revision_author
            _require(kind == 'workflow')
            revision_author(cursor, org, wf)
        agents = {s.agent_id: _agent(cursor, org, s.agent_id, policy) for s in steps if isinstance(s,Step)}
        dept = wf['department_id'] if wf else agents[identifier]['department_id']
        current.require(dept, 2)
        _require(all(a['department_id'] == dept for a in agents.values()))
        _, profile = resolve_runner_profile(size, config=profiles)
        cursor.execute("""SELECT * FROM sandbox_runner_submissions
            WHERE organization_id=%s AND initiator_id=%s AND request_id=%s FOR UPDATE""", (org, user, request_id))
        prior = cursor.fetchone()
        if prior:
            _require(prior['request_sha256'] == digest and prior['department_id'] == dept
                     and prior['recovery_epoch'] == store.config.recovery_epoch)
            return _response(cursor, prior)
        now = datetime.now(timezone.utc)
        pg_check_ancestor_budgets(cursor, org, dept, policy.max_request_micros * (len(steps)-len(barriers)),
                                  now.strftime('%Y-%m') + '%', BudgetExceededError)
        created = now.isoformat()
        execution = ('exec_' if wf else 'task_') + uuid4().hex
        cursor.execute("""INSERT INTO sandbox_runner_submissions
            (organization_id,request_id,initiator_id,request_sha256,execution_id,department_id,
             kind,workflow_id,workflow_revision,definition_sha256,policy_sha256,identity_sha256,recovery_epoch,created_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (org,request_id,user,digest,execution,dept,kind,wf and wf['id'],wf and wf['revision'],
             wf and fingerprint(wf['definition_json']),fingerprint(policy.model_dump()),
             oidc_digest,store.config.recovery_epoch,created))
        submission = cursor.fetchone()
        if wf:
            cursor.execute("""INSERT INTO workflow_executions
                (organization_id,id,workflow_id,department_id,trigger_type,status,created_at,trigger_payload)
                VALUES (%s,%s,%s,%s,'MANUAL','QUEUED',%s,%s)""",
                (org,execution,identifier,dept,created,json.dumps({'input':prompt})))
        for step in steps:
            if isinstance(step, Barrier):
                cursor.execute("""INSERT INTO workflow_step_runs
                    (organization_id,id,execution_id,step_key,status) VALUES (%s,%s,%s,%s,'PENDING')""",
                    (org,'step_'+uuid4().hex,execution,step.key))
                continue
            agent = agents[step.agent_id]
            task = 'task_' + uuid4().hex if wf else execution
            body = step.prompt_template.replace('{{input}}', prompt) if wf else prompt
            _require(body.strip() and len(body.encode()) <= 65536)
            budget = 'pgreq_' + uuid4().hex
            cursor.execute("""INSERT INTO task_runs
                (organization_id,run_id,agent_id,prompt,status,created_at,model,dependencies)
                VALUES (%s,%s,%s,%s,'QUEUED',%s,%s,'[]')""", (org,task,agent['id'],body,created,policy.model))
            if wf:
                cursor.execute("""INSERT INTO workflow_step_runs
                    (organization_id,id,execution_id,step_key,agent_id,status,task_run_id)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    (org,'step_' + uuid4().hex,execution,step.key,agent['id'],
                     'PENDING' if step.depends_on else 'QUEUED',task))
            cursor.execute("""INSERT INTO hosted_model_requests
                (id,organization_id,department_id,execution_id,task_id,model,state,pricing_json,created_at,reserved_micros)
                VALUES (%s,%s,%s,%s,%s,%s,'RESERVED',%s,%s,%s)""",
                (budget,org,dept,execution,task,policy.model,json.dumps({'pilot':policy.revision}),
                 created,policy.max_request_micros))
            cursor.execute("""INSERT INTO sandbox_runner_queue
                (organization_id,execution_id,step_key,task_id,agent_id,agent_sha256,depends_json,budget_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                (org,execution,step.key,task,agent['id'],fingerprint(agent),json.dumps(step.depends_on),budget))
            if not step.depends_on:
                _enqueue(cursor, submission, agent, task, body, profile, policy)
        for gate in barriers:
            if not gate.depends_on:
                from .runner_reviews import open_review
                open_review(cursor,submission,gate,policy)
        store._insert_audit(cursor, org, 'runner.submitted', user, 'execution' if wf else 'task', execution,
                            {'kind':kind,'steps':len(steps),'department_id':dept})
        return _response(cursor, submission)


def _response(cursor, submission):
    identifier = submission['execution_id']
    org = submission['organization_id']
    if submission['kind'] == 'task':
        cursor.execute("""SELECT run_id AS id,run_id,agent_id,organization_id,status,created_at,model
            FROM task_runs WHERE organization_id=%s AND run_id=%s""", (org, identifier))
    else:
        cursor.execute("""SELECT id,workflow_id,department_id,status,trigger_type,created_at
            FROM workflow_executions WHERE organization_id=%s AND id=%s""", (org, identifier))
    row = cursor.fetchone()
    _require(row)
    return dict(row)


def current_input(cursor, row):
    """Return exact server input only inside a checked Runner ownership transaction."""
    org = row['organization_id']
    policy, profiles = current_policy(org)
    cursor.execute("""SELECT s.*,q.agent_id,q.agent_sha256,q.task_id,q.step_key,q.depends_json,t.prompt
        FROM sandbox_runner_submissions s JOIN sandbox_runner_queue q USING (organization_id,execution_id)
        JOIN task_runs t ON t.run_id=q.task_id AND t.organization_id=q.organization_id AND t.agent_id=q.agent_id
        JOIN hosted_model_requests b ON b.id=q.budget_id AND b.organization_id=q.organization_id
            AND b.department_id=s.department_id AND b.execution_id=s.execution_id AND b.task_id=t.run_id
        WHERE s.organization_id=%s AND s.execution_id=%s AND q.attempt_id=%s AND t.run_id=%s
          AND t.status IN ('QUEUED','RUNNING') AND b.state='RESERVED' AND b.model=%s
          AND b.reserved_micros=%s AND t.model=b.model FOR SHARE""",
        (org,row['execution_id'],row['attempt_id'],row['submission_task_id'],policy.model,policy.max_request_micros))
    item = cursor.fetchone()
    _require(item and item['policy_sha256'] == fingerprint(policy.model_dump())
             and item['recovery_epoch'] == row['recovery_epoch'] and policy.installation == row['installation_id'])
    _identity(cursor, org, policy, row['recovery_epoch'], item['identity_sha256'])
    load_actor(cursor, org, item['initiator_id']).require(item['department_id'], 2)
    agent = _agent(cursor, org, item['agent_id'], policy)
    _require(fingerprint(agent) == item['agent_sha256'] and agent['department_id'] == item['department_id'])
    size = 'small'
    artifacts = []
    if item['workflow_id']:
        wf, definition = _workflow(cursor, org, item['workflow_id'])
        _require(wf['revision'] == item['workflow_revision'] and wf['department_id'] == item['department_id']
                 and fingerprint(wf['definition_json']) == item['definition_sha256'])
        size = definition.settings.machine_size
        cursor.execute("""SELECT x.trigger_payload FROM workflow_executions x JOIN workflow_step_runs s
            ON s.organization_id=x.organization_id AND s.execution_id=x.id
            WHERE x.organization_id=%s AND x.id=%s AND x.workflow_id=%s AND x.department_id=%s
            AND s.step_key=%s AND s.task_run_id=%s AND s.agent_id=%s
            AND s.status IN ('QUEUED','RUNNING') AND x.status IN ('QUEUED','RUNNING') FOR SHARE""",
            (org,row['execution_id'],wf['id'],item['department_id'],item['step_key'],item['task_id'],agent['id']))
        execution = cursor.fetchone()
        _require(execution)
        original = json.loads(execution['trigger_payload'])['input']
        step = next((s for s in definition.steps if s.key == item['step_key']), None)
        _require(isinstance(step,Step) and step.agent_id == agent['id'] and step.depends_on == json.loads(item['depends_json'])
                 and item['request_sha256'] == fingerprint([item['kind'],wf['id'],original])
                 and item['prompt'] == step.prompt_template.replace('{{input}}',original))
        if step.depends_on:
            from .runner_reviews import require_reviews
            require_reviews(cursor,item,step,definition,policy)
            cursor.execute("""SELECT step_key FROM workflow_step_runs WHERE organization_id=%s
                AND execution_id=%s AND status='COMPLETED' AND step_key=ANY(%s) FOR SHARE""",
                (org,row['execution_id'],step.depends_on))
            _require({s['step_key'] for s in cursor.fetchall()} == set(step.depends_on))
            if step.artifact_inputs:
                from .runner_artifacts import read_sources
                artifacts = read_sources(cursor,item,definition,step,policy)
    else:
        _require(item['request_sha256'] == fingerprint(['task',agent['id'],item['prompt']]))
    plan = RunnerPlan.model_validate_json(row['plan_json'])
    _require(plan.fingerprint() == row['plan_sha256'] and plan.attempt.attempt_id == row['attempt_id']
             and plan.attempt.organization_id == org and plan.initiator_id == item['initiator_id']
             and plan.agent_id == agent['id'] and plan.config_revision == policy.revision
             and plan.profile == resolve_runner_profile(size, config=profiles)[1])
    payload = _input(plan, policy, agent, item['task_id'], item['prompt'], item['kind'], artifacts)
    _require(hashlib.sha256(payload).hexdigest() == plan.input_sha256)
    return payload
