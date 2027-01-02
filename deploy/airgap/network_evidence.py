"""Match sanitized, independently signed flow observations to the installation."""
from .release import require, HEX

DENIALS = ('internet-v4', 'internet-v6', 'metadata', 'control-plane', 'node', 'other-job',
           'dns-udp', 'dns-tcp', 'unapproved-private')
SOURCES = ('api', 'worker', 'dashboard', 'attempt')


def expected_flows(values):
    network = values['networkPolicy']
    rules = {}
    for source in SOURCES:
        for probe in DENIALS:
            rules[source + '/' + probe] = 'denied'
    for source in ('api', 'worker', 'dashboard', 'attempt'):
        for service, port in (('database', 5432), ('rabbitmq', 5671)):
            address = network[service + 'Cidrs'][0].split('/')[0]
            rules[f'{source}/{address}:{port}'] = 'tls' if source in ('api', 'worker') else 'denied'
        oidc = values['oidc']
        rules[f"{source}/{oidc['address']}:{oidc['port']}"] = 'tls' if source == 'api' else 'denied'
    for stage in ('startup', 'steady', 'failure', 'upgrade'):
        rules['node/' + stage] = 'internal-only'
    return rules


def verify_flows(receipt, values, lock):
    expected = expected_flows(values)
    observations = receipt.get('flows')
    require(receipt.get('cilium') == lock['cilium'] and isinstance(observations, dict)
            and set(observations) == set(expected), 'Incomplete or mismatched network observations')
    captures = set()
    for key, outcome in expected.items():
        row = observations[key]
        require(isinstance(row, dict) and row.get('outcome') == outcome
                and type(row.get('samples')) is int and row['samples'] > 0
                and isinstance(row.get('trace_sha256'), str) and HEX.fullmatch(row['trace_sha256'])
                and row['trace_sha256'] not in captures, 'Invalid network evidence for ' + key)
        captures.add(row['trace_sha256'])
    return len(captures)
