"""Shared manual and scheduled GitHub reconciliation using current/frozen policy."""
import time

from governance.policy import decide
from integrations.github_impact_reads import read_observations
from integrations.github_prs import GitHubReads
from integrations.github_revert_evidence import discover_revert, verified_revert
from integrations.identity_proofs import InvalidProof
from integrations.tool_scopes import execution_context, require_initiator
from storage.external_identities import connector_settings
from storage.workflow_impact import record_observations
from .impact_tracker import publication_subject


class ImpactScopeDenied(PermissionError):
    pass


class ImpactScopeChanged(ImpactScopeDenied):
    pass


def reconciliation_scope(db, organization, execution_id, evidence_id, user_id, *, check_revert, scheduled=False):
    execution = db.get_workflow_execution(execution_id)
    subject = publication_subject(db, organization, execution_id, evidence_id, int(time.time()))
    context = execution_context(db, execution_id) or {}
    frozen = context.get('governance')
    if not user_id or execution is None or subject is None or not isinstance(frozen, dict):
        raise ImpactScopeDenied('Publication evidence is unavailable.')
    if scheduled:
        if (context.get('initiator_id'), context.get('organization_id'), context.get('department_id')) != (
                user_id, organization, execution.department_id) or context.get('read_context_only') is True:
            raise ImpactScopeDenied('The publication has no current personal execution authority.')
        require_initiator(db, user_id, organization, execution.department_id)

    connector_id = subject['connector_id']
    capabilities = ['github.get_pull_request']
    if check_revert:
        capabilities.append('github.clone_repository')
    for capability in capabilities:
        result = decide(db, organization, execution.department_id, connector_id,
            capability, subject['repository'], user_id=user_id, agent_id=subject['agent_id'],
            workflow_id=execution.workflow_id, purpose='authoring', branch=subject['target_ref'], frozen=frozen)
        if result['decision'] != 'allowed':
            raise ImpactScopeDenied('Publication evidence is unavailable within current policy.')
    try:
        with db._get_connection() as conn:
            _, provider, settings, version = connector_settings(conn, connector_id, organization)
        _, installation, (repositories, proof_repo, proof_pr) = settings
        matches = [identifier for identifier, name in repositories.items() if name == subject['repository']]
        if (provider != 'github' or len(matches) != 1 or (matches[0], str(subject['pull_number'])) == (proof_repo, proof_pr)):
            raise InvalidProof('PROVIDER_UNCONFIGURED')
    except InvalidProof:
        raise ImpactScopeDenied('GitHub impact configuration is unavailable.') from None
    return subject, db.get_mcp_connector(connector_id), (installation, matches[0]), version


def reconcile_publication(db, scoped, *, discover=False, candidate=None, settle=None):
    check_revert = bool(candidate or discover)
    permissions = {'pull_requests': 'read', **({'contents': 'read'} if check_revert else {})}
    subject, _, binding, version = scoped()

    def authorize():
        current, connector, current_binding, current_version = scoped()
        if (current, current_binding, current_version) != (subject, binding, version):
            raise ImpactScopeChanged('Publication or connector authority changed.')
        return connector

    client = GitHubReads(subject['repository'], authorize, permissions)
    observations, partial = read_observations(client, subject, binding, int(time.time()))
    revert = None
    scan_partial = False
    if check_revert and observations[0].state == 'MERGED':
        branch, merge_sha = subject['target_ref'], observations[0].merge_sha
        if discover:
            discovery = discover_revert(client, branch, merge_sha)
            scan_partial = discovery.partial
            if discovery.candidate is not None:
                revert = (branch, discovery.candidate, discovery.observed_tip)
        else:
            tip = verified_revert(client, branch, merge_sha, candidate)
            if tip:
                revert = (branch, candidate, tip)
    stored = record_observations(db, subject['connector_id'], version, observations,
                                 authorize=client.authorize, revert=revert, settle=settle)
    return {'observations_added': stored, 'review_page_partial': partial,
            'revert_verified': bool(revert) if check_revert else None, 'revert_scan_partial': scan_partial}
