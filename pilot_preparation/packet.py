"""Write a new operator-selected packet. No DB, network, Docker or process calls."""
import json
from pathlib import Path

from runtime.claude_hosted.worker import SDK_VERSION, CLI_VERSION
from .configuration import PilotConfiguration
from .fixture import FIXTURE, FIXED_CALCULATOR, fixture_manifest, sha256
from .workflow import prepare_workflow

SCENARIOS = {
    'happy_path': ['SDK/CLI/image identity', 'broker model and accounted usage', 'editor stop proof',
                   'base SHA/frozen digest/generation', 'verifier exit0', 'independent approval',
                   'Draft PR URL/head/tree matching frozen bytes', 'cleanup or explicit hold'],
    'mixed_backends': ['eligible Direct API step identity', 'same frozen revision', 'tool isolation'],
    'startup_and_version_denial': ['denied image/SDK/CLI identity', 'no inference or publish', 'cleanup or fence'],
    'tool_and_network_denial': ['denied capability/egress boundary', 'no unauthorized outbound effect', 'worker outcome'],
    'provider_timeout': ['request/usage reservation identity', 'unknown charge retained', 'failed or fenced outcome'],
    'failed_check_and_stale_approval': ['denial reason', 'no publish dispatch', 'cleanup or hold'],
    'revocation': ['connector/agent/provider denial boundary', 'no subsequent outbound mutation'],
    'concurrency_and_tenant_isolation': ['one owner per execution', 'independent worktrees', 'no cross-tenant evidence'],
    'cancellation_and_restart': ['exact container/attempt identity', 'stop proof or durable fence', 'recovery outcome'],
    'lost_provider_responses': ['push/PR in-flight receipt', 'read reconciliation', 'no repeated mutation'],
    'legacy_workspace': ['unchanged per-step workflow result and receipts'],
    'builder_and_logs': ['save/reopen', 'English/Hebrew RTL', 'scoped receipt visibility'],
}


def evidence_template(config):
    return {
        'schema_version': 1, 'pilot_id': config.pilot_id, 'live_acceptance_status': 'NOT_RUN',
        'expected_repository': config.repository, 'expected_ref': config.ref,
        'platform_commit': None, 'host_id': None, 'host_os': None, 'docker_version': None,
        'hosted_image_digest': None, 'sandbox_image_digest': None, 'schema_evidence_ref': None,
        'expected_sdk_version': SDK_VERSION, 'expected_cli_version': CLI_VERSION,
        'execution_ids': [], 'evidence_refs': [],
        'scenarios': {name: {'status': 'NOT_RUN', 'required_evidence': values, 'evidence_refs': []}
                      for name, values in SCENARIOS.items()},
    }


def write_packet(configuration, output):
    config = PilotConfiguration.model_validate(configuration)
    definition, yaml, request = prepare_workflow(config)
    root = Path(output).absolute()
    if root.parent.resolve(strict=True) != root.parent:
        raise ValueError('Select an output beneath an existing canonical directory.')
    root.mkdir(mode=0o700, exist_ok=False)
    (root / 'fixture').mkdir(mode=0o700)
    manifest = {'schema_version': 1, 'preparation_status': 'PREPARED', 'live_acceptance_status': 'NOT_RUN',
                'fixture': fixture_manifest(), 'allowed_changed_paths': ['pilot_calculator.py'],
                'expected_calculator_sha256': sha256(FIXED_CALCULATOR)}
    files = {'workflow.json': json.dumps(definition, indent=2), 'workflow.yaml': yaml,
             'create-request.json': json.dumps(request, indent=2),
             'fixture-manifest.json': json.dumps(manifest, indent=2),
             'evidence.json': json.dumps(evidence_template(config), indent=2),
             **{f'fixture/{name}': content for name, content in FIXTURE.items()}}
    for relative, content in files.items():
        with (root / relative).open('x', encoding='utf-8', newline='\n') as stream:
            stream.write(content)
    return {'preparation_status': 'PREPARED', 'live_acceptance_status': 'NOT_RUN', 'files': sorted(files)}
