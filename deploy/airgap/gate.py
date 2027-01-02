"""Evaluate signed pilot observations against the frozen AI-51 thresholds."""
import hashlib
import json
import math

from .release import HEX, read_json, require, trusted
from .model_quality import verify_model
from .network_evidence import verify_flows
from .verify_airgap_bundle import verify_airgap_bundle

JOURNEYS = (
    'clean_install', 'login', 'checkout', 'inference', 'artifact', 'draft_pr', 'cancel',
    'sequential', 'parallel', 'cross_tenant', 'cross_initiator', 'quarantine', 'stale_epoch',
    'revocation', 'duplicate_delivery', 'lost_response', 'offline_update', 'upgrade', 'migration',
    'restore', 'deletion', 'network_capture', 'limitations_review', 'independent_operator',
)
LIMITS = {
    'revocation_s': 5, 'termination_s': 60, 'stuck_visible_s': 60,
    'rpo_s': 900, 'rto_s': 14400, 'unauthorized_effects': 0, 'external_connections': 0,
    'cross_tenant_disclosures': 0, 'hidden_retries': 0,
}


def numeric(value):
    require(type(value) in (int, float) and 0 <= value <= 1e12, 'Invalid numeric observation')
    return value


def p95(samples):
    return sorted(map(numeric, samples))[math.ceil(len(samples) * 0.95) - 1]


def values_hash(values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def evaluate(release, policy, evidence, pem, values):
    reviewer = trusted(pem, policy, 'reviewers')
    require(reviewer != release['publisher'], 'Independent review key required')
    proof = verify_airgap_bundle(evidence, public_key_pem=pem)
    report = read_json(evidence / 'report' / 'observations.json')
    require(report['schema'] == 'pilot.v2' and report['lock'] == release['lock']
            and report['manifest_sha256'] == release['manifest_sha256']
            and report['values_sha256'] == values_hash(values), 'Evidence belongs to a different deployment')
    require(HEX.fullmatch(policy['challenge']) and report['challenge'] == policy['challenge'],
            'Stale acceptance evidence')
    for journey in JOURNEYS:
        require(report['journeys'][journey] is True and
                (evidence / 'proof' / (journey + '.json')).is_file(), f'Missing acceptance: {journey}')
        receipt = read_json(evidence / 'proof' / (journey + '.json'))
        if journey == 'network_capture':
            verify_flows(receipt, values, release['lock'])
        require(receipt['journey'] == journey and receipt['challenge'] == report['challenge']
                and receipt['passed'] is True and isinstance(receipt['observation_id'], str)
                and receipt['observation_id'].strip(), f'Invalid receipt: {journey}')
    for field, maximum in LIMITS.items():
        require(numeric(report[field]) <= maximum, f'Exceeded {field} limit')
    require(numeric(report['availability_pct']) >= 99.5 and report['availability_pct'] <= 100
            and numeric(report['observation_days']) >= 28, 'Monthly availability target not demonstrated')
    require(numeric(report['operator_minutes']) <= numeric(policy['operator_minutes_max']),
            'Operator time target exceeded')
    tasks = report['tasks']
    expected = policy['benchmark_ids']
    require(isinstance(expected, list) and len(expected) == len(set(expected)) == 20
            and all(isinstance(item, str) and item.strip() for item in expected)
            and isinstance(tasks, dict) and set(tasks) == set(expected), 'Expected the frozen 20-task benchmark')
    durations = []
    model_metrics = verify_model(report, policy)
    passed = 0
    for task in tasks.values():
        require(type(task['accepted']) is bool and type(task['interventions']) is int
                and task['interventions'] >= 0, 'Missing human review or intervention count')
        passed += int(task['accepted'])
        durations.append(numeric(task['duration_s']))
    require(passed >= 18 and p95(durations) <= 600 and max(durations) <= 900,
            'Benchmark failed quality or duration gate')
    soak = report['soak']
    require(isinstance(soak, list) and len(soak) >= 100 and
            len({item['attempt_id'] for item in soak}) == len(soak), 'Expected 100 distinct soak attempts')
    for item in soak:
        require(isinstance(item['attempt_id'], str) and item['attempt_id'].strip()
                and item['released'] is True and item['cached'] is True and numeric(item['input_mib']) <= 100,
                'Missing release evidence or invalid cached workload')
    ready = p95([item['ready_s'] for item in soak])
    cleanup = p95([item['cleanup_s'] for item in soak])
    require(ready <= 120 and cleanup <= 120, 'Preparation or cleanup p95 exceeds 120 seconds')
    require(type(report['concurrent_domains']) is int and report['concurrent_domains'] >= 4
            and type(report['max_writers_per_domain']) is int and report['max_writers_per_domain'] == 1,
            'Concurrency or writer isolation failed')
    return {'decision': 'PASS', 'model_metrics': model_metrics, 'manifest_sha256': release['manifest_sha256'],
            'evidence_sha256': proof['manifest_sha256'], 'reviewer': reviewer,
            'accepted_tasks': passed, 'task_p95_s': p95(durations), 'ready_p95_s': ready,
            'cleanup_p95_s': cleanup, 'soak_runs': len(soak)}
