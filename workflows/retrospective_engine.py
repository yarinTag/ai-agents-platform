"""Deterministic, tool-free retrospective extractor & secret-redaction engine (Phase O1)."""
import hashlib
import json
import re
from typing import Any

from storage import retrospectives as store

MAX_EVIDENCE_BYTES = 65536
MAX_SOURCE_ID_LEN = 200
MAX_TARGET_REF_LEN = 256

_PEM_RE = re.compile(
    r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----',
    re.MULTILINE,
)
_BEARER_RE = re.compile(r'(?i)\bBearer\s+[A-Za-z0-9\-._~+/]+=*')
_BASIC_AUTH_RE = re.compile(r'(?i)\bBasic\s+[A-Za-z0-9+/=]{8,}')
_URL_CREDS_RE = re.compile(r'(?i)(https?://)[^/\s:@]+:[^/\s@]+@')
_JWT_RE = re.compile(r'\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b')
_AWS_KEY_RE = re.compile(r'\bAKIA[0-9A-Z]{16}\b')
_SK_RE = re.compile(r'\bsk-[A-Za-z0-9\-_]{10,}\b')
_GH_RE = re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,})\b')
_LINEAR_RE = re.compile(r'\blin_api_[A-Za-z0-9_-]+\b')
_SLACK_RE = re.compile(r'\bxox[baprs]-[A-Za-z0-9\-]{10,}\b')
_HEX_SECRET_RE = re.compile(r'(?<!sha256:)\b[0-9a-fA-F]{32,}\b')

_SAFE_HEX_KEYS = frozenset({
    'commit', 'commit_sha', 'head_sha', 'target_commit', 'sha256',
    'plan_sha256', 'fingerprint_sha256', 'evidence_sha256', 'case_sha256',
})
_SENSITIVE_KEY_RE = re.compile(r'(?i)(?:secret|token|password|passwd|api_?key|credential|private_?key|auth)')

FORBIDDEN_TARGET_PATTERNS = (
    re.compile(r'(?i)\bbackend/security\b'),
    re.compile(r'(?i)\broute_permissions\b'),
    re.compile(r'(?i)\brequest_policy\b'),
    re.compile(r'(?i)\bresponse_policy\b'),
    re.compile(r'(?i)\bregression/quality_gates\b'),
    re.compile(r'(?i)\bquality_gates?\b'),
    re.compile(r'(?i)\baigaterules\b'),
    re.compile(r'(?i)\b(?:disable|bypass|skip|weaken|remove)[_\s-]+(?:security|gate|rbac|auth|approval|firewall|waiver)\b'),
    re.compile(r'(?i)\bauto[_\s-]?approve\b'),
    re.compile(r'(?i)\b(?:modify|edit|override)[_\s-]+(?:security|gate|rbac|policy)[_\s-]+rules?\b'),
    re.compile(r'(?i)\bretrospective(?:s|_runs|_proposals)?\b.*(?:update|delete|approve|trigger)'),
)


class ForbiddenRetrospectiveTargetError(ValueError):
    """Raised when a retrospective attempts to alter security, RBAC, or quality-gate rules."""


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _redact_string(text: str, *, key_name: str = '') -> str:
    if _SENSITIVE_KEY_RE.search(key_name):
        return '[REDACTED_SECRET]'
    redacted = _PEM_RE.sub('[REDACTED_PEM_BLOCK]', text)
    redacted = _URL_CREDS_RE.sub(r'\1[REDACTED]@', redacted)
    redacted = _BEARER_RE.sub('Bearer [REDACTED]', redacted)
    redacted = _BASIC_AUTH_RE.sub('Basic [REDACTED]', redacted)
    redacted = _JWT_RE.sub('[REDACTED_JWT]', redacted)
    redacted = _AWS_KEY_RE.sub('[REDACTED_AWS_KEY]', redacted)
    redacted = _SK_RE.sub('[REDACTED_API_KEY]', redacted)
    redacted = _GH_RE.sub('[REDACTED_GITHUB_TOKEN]', redacted)
    redacted = _LINEAR_RE.sub('[REDACTED_LINEAR_KEY]', redacted)
    redacted = _SLACK_RE.sub('[REDACTED_SLACK_TOKEN]', redacted)
    if key_name.lower() in _SAFE_HEX_KEYS and re.fullmatch(r'(?:sha256:)?[0-9a-fA-F]{32,64}', redacted.strip()):
        return redacted
    redacted = _HEX_SECRET_RE.sub('[REDACTED_HEX_SECRET]', redacted)
    return redacted


def redact_evidence(value: Any, *, _depth: int = 0, _key_name: str = '') -> Any:
    """Recursively strip Bearer tokens, API keys, PEM blocks, and long hex secrets."""
    if _depth > 16:
        return '[TRUNCATED]'
    if isinstance(value, str):
        return _redact_string(value[:8192], key_name=_key_name)
    if isinstance(value, dict):
        return {
            str(k)[:128]: redact_evidence(v, _depth=_depth + 1, _key_name=str(k))
            for k, v in list(value.items())[:128]
        }
    if isinstance(value, (list, tuple)):
        return [redact_evidence(item, _depth=_depth + 1, _key_name=_key_name) for item in value[:128]]
    return value


def compute_fingerprint(source_kind: str, source_id: str, target_kind: str, summary: Any) -> str:
    """Compute deterministic SHA-256 deduplication fingerprint."""
    payload = _canonical([source_kind, source_id.strip(), target_kind, summary])
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _assert_safe_target(target_ref: str | None, proposed_diff: dict[str, Any]) -> None:
    candidates = [target_ref or '', _canonical(proposed_diff)]
    for key in ('target_path', 'path', 'file', 'rule', 'title', 'content', 'skill_name'):
        val = proposed_diff.get(key)
        if isinstance(val, str):
            candidates.append(val)
    for text in candidates:
        for pattern in FORBIDDEN_TARGET_PATTERNS:
            if pattern.search(text):
                raise ForbiddenRetrospectiveTargetError(
                    'Retrospectives cannot propose modifications to security, RBAC, or quality-gate rules.'
                )


def _extract_summary_and_diff(
    *,
    source_kind: str,
    source_id: str,
    target_kind: str,
    target_ref: str | None,
    redacted_payload: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    reason = str(
        redacted_payload.get('reason')
        or redacted_payload.get('error')
        or redacted_payload.get('failure_reason')
        or redacted_payload.get('summary')
        or f'{source_kind} observed for {source_id}'
    )[:1000]
    case_key = redacted_payload.get('case_key')
    component = redacted_payload.get('component') or redacted_payload.get('workflow_id') or redacted_payload.get('suite_id')

    evidence_summary: dict[str, Any] = {
        'source_kind': source_kind,
        'source_id': source_id,
        'summary': reason,
    }
    if isinstance(case_key, str) and case_key.strip():
        evidence_summary['case_key'] = case_key.strip()[:120]
    if isinstance(component, str) and component.strip():
        evidence_summary['component'] = component.strip()[:120]
    if 'raw_excerpt' in redacted_payload:
        evidence_summary['raw_excerpt'] = str(redacted_payload['raw_excerpt'])[:1000]
    elif 'details' in redacted_payload:
        evidence_summary['evidence_details'] = redacted_payload['details']

    custom_diff = redacted_payload.get('proposed_diff')
    cleaned_diff = (
        {k: v for k, v in custom_diff.items() if str(k).lower() != 'project_id'}
        if isinstance(custom_diff, dict) else {}
    )
    if cleaned_diff:
        proposed_diff = cleaned_diff
    else:
        lesson_prefix = {
            'PR_REVERT': 'Guard against PR revert pattern',
            'PR_REVIEW': 'Incorporate PR review convention',
            'REGRESSION_FAILURE': 'Prevent recurring regression failure',
            'WORKFLOW_FAILURE': 'Harden workflow execution against failure',
        }[source_kind]
        title = str(redacted_payload.get('title') or f'{lesson_prefix}: {source_id}')[:200]
        recommendation = str(
            redacted_payload.get('recommendation')
            or redacted_payload.get('lesson')
            or f'Observed {source_kind} ({source_id}): {reason}'
        )[:2000]
        if target_kind == 'MEMORY':
            proposed_diff = {
                'action': 'ADD_PROJECT_MEMORY',
                'category': 'LESSON' if source_kind != 'PR_REVIEW' else 'CONVENTION',
                'title': title,
                'content': recommendation,
                'tags': [source_kind.lower(), *( [str(case_key)] if case_key else [] )],
            }
        else:
            proposed_diff = {
                'action': 'UPDATE_SKILL_GUIDANCE',
                'skill_ref': target_ref or str(component or 'general'),
                'title': title,
                'guidance_append': recommendation,
            }
    return evidence_summary, proposed_diff


def run_retrospective_analysis(
    conn,
    *,
    org_id: str,
    dept_id: str,
    actor_id: str,
    source_kind: str,
    source_id: str,
    evidence_payload: dict[str, Any],
    target_kind: str = 'MEMORY',
    target_ref: str | None = None,
    max_budget_usd: float = 0.05,
) -> dict[str, Any]:
    """Validate bounds, redact secrets, block forbidden targets, and record immutable run + PROPOSED proposal."""
    if source_kind not in store.SOURCE_KINDS:
        raise ValueError(f'Unsupported source_kind: {source_kind}')
    if target_kind not in store.TARGET_KINDS:
        raise ValueError(f'Unsupported target_kind: {target_kind}')
    clean_source_id = (source_id or '').strip()
    if not clean_source_id or len(clean_source_id) > MAX_SOURCE_ID_LEN:
        raise ValueError(f'source_id must be 1..{MAX_SOURCE_ID_LEN} characters.')
    if target_ref is not None and len(target_ref.strip()) > MAX_TARGET_REF_LEN:
        raise ValueError(f'target_ref must not exceed {MAX_TARGET_REF_LEN} characters.')
    if not (0.0 <= float(max_budget_usd) <= 1.0):
        raise ValueError('max_budget_usd must be between 0.0 and 1.0.')
    if not isinstance(evidence_payload, dict) or not evidence_payload:
        raise ValueError('evidence_payload must be a non-empty JSON object.')
    if len(_canonical(evidence_payload).encode('utf-8')) > MAX_EVIDENCE_BYTES:
        raise ValueError(f'evidence_payload exceeds maximum size of {MAX_EVIDENCE_BYTES} bytes.')

    redacted_payload = redact_evidence(evidence_payload)
    evidence_summary, proposed_diff = _extract_summary_and_diff(
        source_kind=source_kind,
        source_id=clean_source_id,
        target_kind=target_kind,
        target_ref=target_ref,
        redacted_payload=redacted_payload,
    )
    _assert_safe_target(target_ref, proposed_diff)

    evidence_sha256 = hashlib.sha256(_canonical(redacted_payload).encode('utf-8')).hexdigest()
    fp_summary = {
        'summary': evidence_summary.get('summary'),
        'case_key': evidence_summary.get('case_key'),
        'target_ref': target_ref.strip() if isinstance(target_ref, str) and target_ref.strip() else None,
        'title': proposed_diff.get('title'),
    }
    fingerprint_sha256 = compute_fingerprint(source_kind, clean_source_id, target_kind, fp_summary)

    store.install_retrospectives(conn)
    existing = store.find_proposal_by_fingerprint(
        conn, org_id=org_id, dept_id=dept_id, fingerprint_sha256=fingerprint_sha256,
    )
    if existing is not None:
        return {
            'run': store.get_retrospective_run(conn, org_id=org_id, dept_id=dept_id, run_id=existing['run_id']),
            'proposal': {**existing, 'deduplicated': True},
        }
    run_row = store.create_retrospective_run(
        conn,
        org_id=org_id,
        dept_id=dept_id,
        source_kind=source_kind,
        source_id=clean_source_id,
        actor_id=actor_id,
        evidence_summary=evidence_summary,
        analysis={'mode': 'deterministic_rule_based', 'max_budget_usd': float(max_budget_usd), 'cost_usd': 0.0},
        evidence_sha256=evidence_sha256,
        cost_usd=0.0,
    )
    proposal_row = store.create_proposal(
        conn,
        run_id=run_row['run_id'],
        org_id=org_id,
        dept_id=dept_id,
        source_kind=source_kind,
        source_id=clean_source_id,
        fingerprint_sha256=fingerprint_sha256,
        evidence_sha256=evidence_sha256,
        evidence_summary=evidence_summary,
        target_kind=target_kind,
        target_ref=target_ref,
        proposed_diff=proposed_diff,
        created_by=actor_id,
    )
    return {'run': run_row, 'proposal': proposal_row}
