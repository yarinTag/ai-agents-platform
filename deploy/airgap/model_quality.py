"""Check independently signed internal-inference measurements against a frozen site plan."""
from .release import HEX, require

SCENARIOS = ('analysis', 'clarification', 'tool', 'patch')


def _integer(value, minimum=0):
    return type(value) is int and minimum <= value <= 10**12


def _label(value):
    return isinstance(value, str) and 0 < len(value.strip()) <= 256


def _digest(value):
    return isinstance(value, str) and HEX.fullmatch(value) is not None


def verify_model(report, policy):
    profile = policy['inference']
    observed = report['inference']
    for name in ('server', 'server_version', 'protocol', 'authentication', 'tool_parser', 'endpoint_id'):
        require(_label(profile[name]), 'Missing internal inference configuration')
    require(_digest(profile['fixture_sha256']) and _integer(profile['context_tokens'], 1)
            and profile['placement'] == 'customer_internal' and observed == profile
            and type(observed['context_tokens']) is int, 'Unexpected inference profile')
    require(all(_label(report['lock'][key]) for key in ('model', 'hardware', 'engine')),
            'Missing inference release identity')
    totals = dict(input_tokens=0, output_tokens=0, retries=0, interventions=0,
                  invalid_outputs=0, tool_calls=0)
    reviews = set()
    for index, name in enumerate(policy['benchmark_ids']):
        row = report['tasks'][name]
        scenario = SCENARIOS[index // 5]
        require(row['scenario'] == scenario and _digest(row['observation_sha256'])
                and row['observation_sha256'] not in reviews and _label(row['reviewer_id']),
                'Missing or duplicate task observation')
        reviews.add(row['observation_sha256'])
        for metric in totals:
            require(_integer(row[metric]), 'Invalid task counter')
            totals[metric] += row[metric]
        require(row['input_tokens'] > 0 and row['output_tokens'] > 0 and _integer(row['peak_context'], 1)
                and row['peak_context'] <= profile['context_tokens'] and _integer(row['peak_memory_mib'], 1),
                'Missing usage or exceeded context')
        require(type(row['duration_s']) in (float, int) and row['duration_s'] > 0
                and type(row['inference_s']) in (float, int) and 0 < row['inference_s'] <= row['duration_s'],
                'Missing inference timing')
        require(_integer(row['failed_tools']) and row['failed_tools'] == 0
                and (scenario not in ('tool', 'patch') or row['tool_calls'] > 0),
                'Required tool behavior was not demonstrated')
        require(row['invalid_outputs'] <= row['retries'] or row['accepted'] is False,
                'Malformed final result cannot pass')
        if scenario == 'patch' and row['accepted']:
            require(_digest(row['artifact_sha256']) and row['regression_passed'] is True,
                    'Accepted patch needs artifact and regression evidence')
    return totals
