"""Offline pilot release verification and explicit, digest-preserving registry import."""
import argparse
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import subprocess
import sys

from cryptography.hazmat.primitives import serialization

from .verify_airgap_bundle import verify_airgap_bundle, _load_public_key, _sha256_file

COMPONENTS = ('api', 'dashboard', 'worker')
HEX = re.compile('[a-f0-9]{64}')
VERSION = re.compile(r'[0-9]+\.[0-9]+\.[0-9]+')
LOCK_FIELDS = {'release', 'architecture', 'kubernetes', 'postgres', 'cilium', 'kata',
               'storage', 'gitlab', 'model', 'engine', 'hardware', 'chart'}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), 'Duplicate JSON field')
        return result

    require(path.stat().st_size <= 4_194_304, f'Oversized metadata: {path.name}')
    return json.loads(path.read_bytes(), object_pairs_hook=unique,
                      parse_constant=lambda _: require(False, 'Invalid numeric constant'))


def fingerprint(pem):
    raw = _load_public_key(pem).public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return hashlib.sha256(raw).hexdigest()


def trusted(pem, policy, role):
    key = fingerprint(pem)
    for field in ('publishers', 'reviewers', 'revoked'):
        items = policy[field]
        require(isinstance(items, list) and all(isinstance(i, str) and HEX.fullmatch(i) for i in items),
                'Invalid offline trust policy')
    require(key in policy[role] and key not in policy['revoked'], f'Untrusted or revoked {role} key')
    return key


def _blob(layout, descriptor):
    digest = descriptor['digest']
    require(re.fullmatch(r'sha256:[a-f0-9]{64}', digest) and type(descriptor['size']) is int
            and 'urls' not in descriptor and 'data' not in descriptor, 'Expected local OCI blob')
    path = layout / 'blobs' / 'sha256' / digest[7:]
    require(_sha256_file(path) == (digest[7:], descriptor['size']), 'OCI blob digest or size mismatch')
    return path


def verify_image(layout, digest, architecture):
    require(read_json(layout / 'oci-layout')['imageLayoutVersion'] == '1.0.0', 'Unsupported OCI layout')
    index = read_json(layout / 'index.json')
    require(index['schemaVersion'] == 2 and len(index['manifests']) == 1, 'Expected a single OCI image')
    ref = index['manifests'][0]
    require(ref['digest'] == digest and ref['mediaType'] == 'application/vnd.oci.image.manifest.v1+json',
            'Image does not match signed OCI manifest')
    manifest = read_json(_blob(layout, ref))
    require(manifest['schemaVersion'] == 2 and manifest['config']['mediaType'] ==
            'application/vnd.oci.image.config.v1+json', 'Invalid OCI image config')
    config = read_json(_blob(layout, manifest['config']))
    require(config['os'] == 'linux' and config['architecture'] == architecture, 'Image architecture mismatch')
    layers = manifest['layers']
    require(isinstance(layers, list) and 0 < len(layers) <= 256, 'Invalid image layer inventory')
    for layer in layers:
        require(re.fullmatch(r'application/vnd\.oci\.image\.layer\.v1\.tar(\+gzip|\+zstd)?',
                             layer['mediaType']), 'Unsupported or external OCI layer')
        _blob(layout, layer)
    return config


def verify_release(root, pem, policy):
    publisher = trusted(pem, policy, 'publishers')
    verified = verify_airgap_bundle(root, public_key_pem=pem)
    require(verified['manifest_sha256'] == policy['manifest_sha256'], 'Unexpected release manifest')
    lock = read_json(root / 'release' / 'lock.json')
    require(set(lock) == LOCK_FIELDS and all(isinstance(v, str) and 0 < len(v) <= 128 and
            v == v.strip() and v.isprintable() for v in lock.values()), 'Incomplete installation lock')
    require(lock == policy['lock'] and lock['architecture'] in ('amd64', 'arm64')
            and re.fullmatch(r'1\.36\.\d+', lock['kubernetes']) and re.fullmatch(r'18\.\d+', lock['postgres'])
            and VERSION.fullmatch(lock['chart']), 'Incompatible installation lock')
    import yaml
    chart = root / 'helm'
    metadata = yaml.safe_load((chart / 'Chart.yaml').read_bytes())
    require(metadata['name'] == 'ai-agents-platform' and metadata['version'] == lock['chart']
            and metadata['appVersion'] == lock['release'] and not metadata.get('dependencies'),
            'Chart and release are incompatible')
    for path in ('values.yaml', 'values.schema.json', 'templates/services.yaml', 'templates/preflight.yaml',
                 'templates/_preflight.tpl', 'templates/networkpolicy.yaml'):
        require((chart / path).is_file(), f'Missing chart dependency: {path}')
    digests = verified['image_digests']
    require(set(digests) == set(COMPONENTS), 'Missing or unexpected release image')
    registry = policy['registry']
    require(re.fullmatch(r'[a-z0-9][a-z0-9.-]*(:[0-9]{1,5})?(/[a-z0-9][a-z0-9._-]*)+', registry),
            'Invalid operator registry prefix')
    images = {}
    for name in COMPONENTS:
        require((chart / 'templates' / f'{name}-deployment.yaml').is_file(), f'Missing deployment: {name}')
        verify_image(root / 'images' / name, digests[name], lock['architecture'])
        sbom = read_json(root / 'sbom' / f'{name}.json')
        component = sbom['metadata']['component']
        require(sbom['bomFormat'] == 'CycloneDX' and component['name'] == name and
                any(h['alg'] == 'SHA-256' and h['content'] == digests[name][7:] for h in component['hashes']),
                f'SBOM identity mismatch: {name}')
        images[name] = {'image': {'repository': f'{registry}/{name}', 'digest': digests[name]}}
    return dict(manifest_sha256=verified['manifest_sha256'], publisher=publisher, lock=lock, images=images)


def preflight(release, site, inventory):
    """Evaluate operator observations without making network requests or starting agents."""
    require(inventory['lock'] == release['lock'], 'Observed platform versions differ from the lock')
    require(inventory['registry'] == site['registry'] and inventory['registry_tls'] is True,
            'Check the internal registry address and CA chain')
    for check, fix in {
        'rbac': 'Check namespace access and service account permissions',
        'cni_enforced': 'Verify Cilium deny policies on workload nodes',
        'postgres_authority': 'Verify PostgreSQL authority and migration decision',
        'rabbitmq_tls': 'Check RabbitMQ connectivity and TLS',
        'ca_valid': 'Install a valid certificate chain for internal endpoints',
        'storage_rwx': 'Bind an encrypted ReadWriteMany tenant volume',
        'secrets_ready': 'Check the JWT, broker and PostgreSQL secret keys',
        'idp_tls': 'Confirm IdP TLS and discovery metadata',
    }.items():
        require(inventory[check] is True, fix)
    values = site['values']
    require(set(values) == {'env', 'oidc', 'tenantStorageClaim', 'customCaBundleConfigMap', 'storageBackendConfigMap',
                            'postgresDsnSecret', 'networkPolicy'}, 'Unexpected or missing site values')
    require(set(values['env']) == {'existingSecret', 'corsOrigins'}, 'Specify secret reference and CORS origin')
    require(re.fullmatch(r'https://[a-zA-Z0-9.-]+(:[0-9]+)?', values['env']['corsOrigins']), 'Expected HTTPS origin')
    network = values['networkPolicy']
    oidc = values['oidc']
    require(set(oidc) == {'installationId', 'profileSecret', 'profileSha256', 'address', 'port'}
            and oidc == inventory['oidc'] and re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', oidc['installationId'])
            and re.fullmatch('[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?', oidc['profileSecret'])
            and HEX.fullmatch(oidc['profileSha256']) and type(oidc['port']) is int and 1 <= oidc['port'] <= 65535
            and any(ipaddress.IPv4Address(oidc['address']) in ipaddress.ip_network(block)
                    for block in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')),
            'Check the OIDC profile, installation and private token endpoint')
    require(set(network) == {'databaseCidrs', 'rabbitmqCidrs', 'databaseHost', 'rabbitmqHost'}
            and network['databaseHost'] != network['rabbitmqHost'], 'Pin independent database and RabbitMQ hosts')
    require(oidc['port'] not in (5432, 5671), 'IdP must use an independent TLS port')
    for service in ('database', 'rabbitmq'):
        host = network[service + 'Host']
        require(isinstance(host, str) and len(host) <= 253 and re.fullmatch(
            r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?[.])+[a-z]{2,63}', host),
            'Invalid internal service name')
        key = service + 'Cidrs'
        ranges = network[key]
        require(isinstance(ranges, list) and len(ranges) == 1, f'Pin one host for {key}')
        for value in ranges:
            net = ipaddress.ip_network(value, strict=True)
            require(net.version == 4 and net.prefixlen == 32 and value.endswith('/32'), 'Expected a single IPv4 host')
            require(any(net.version == block.version and net.subnet_of(block) for block in
                        map(ipaddress.ip_network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', 'fc00::/7'))),
                    f'Expected private subnet for {key}')
    for name in ('tenantStorageClaim', 'customCaBundleConfigMap', 'storageBackendConfigMap',
                 'postgresDsnSecret', 'existingSecret'):
        expected = values['env'][name] if name == 'existingSecret' else values[name]
        require(re.fullmatch('[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?', expected)
                and inventory['resources'][name] == expected, f'Check resource binding for {name}')
    return {**values, **release['images']}


def import_images(root, release):
    # Verify all assets before the first registry write. Skopeo uses its local auth file.
    for name, component in release['images'].items():
        image = component['image']
        target = 'docker://' + image['repository']
        subprocess.run(['skopeo', 'copy', '--preserve-digests', '--dest-tls-verify=true',
                        'oci:' + str(root.resolve() / 'images' / name),
                        target + ':sha256-' + image['digest'][7:]], check=True)
        raw = subprocess.check_output(['skopeo', 'inspect', '--tls-verify=true', '--raw',
                                       target + '@' + image['digest']])
        require(hashlib.sha256(raw).hexdigest() == image['digest'][7:], 'Registry read-back mismatch')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['verify', 'import', 'preflight', 'gate'])
    for name in ('bundle', 'public-key', 'policy'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--inventory', type=Path)
    parser.add_argument('--evidence', type=Path)
    parser.add_argument('--review-key', type=Path)
    args = parser.parse_args(argv)
    try:
        policy = read_json(args.policy)
        release = verify_release(args.bundle, args.public_key.read_bytes(), policy)
        result = release
        if args.action == 'import':
            import_images(args.bundle, release)
        if args.action in ('preflight', 'gate'):
            require(args.inventory, 'Supply --inventory')
            result = preflight(release, policy, read_json(args.inventory))
        if args.action == 'gate':
            from .gate import evaluate
            require(args.evidence and args.review_key, 'Supply --evidence and --review-key')
            result = evaluate(release, policy, args.evidence, args.review_key.read_bytes(), result)
        print(json.dumps(result, sort_keys=True, allow_nan=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError, IndexError, subprocess.CalledProcessError) as error:
        print(f'BLOCKED: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
