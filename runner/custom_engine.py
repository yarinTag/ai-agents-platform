"""AI-73 offline image enrollment and an opt-in Runner policy intersection."""
from typing import Literal

from pydantic import Field

from deploy.airgap.release import require, trusted, read_json, verify_image
from deploy.airgap.verify_airgap_bundle import verify_airgap_bundle
from governance.sandbox_profile import FrozenContract, SandboxProfile
from .models import validate_plan


class EngineManifest(FrozenContract):
    protocol: Literal['agents.events.v1']
    organization_id: str = Field(min_length=1, max_length=200)
    image: str
    architecture: Literal['amd64', 'arm64']
    entrypoint: Literal['/opt/engine/run']
    input: Literal['none']
    output: Literal['jsonl']
    capabilities: tuple[Literal['progress', 'usage'], ...]
    source_sha256: str = Field(pattern='^[0-9a-f]{64}$')
    builder_id: str = Field(pattern='^[a-zA-Z0-9_.-]{1,128}$')


class Enrollment(FrozenContract):
    manifest: EngineManifest
    publisher: str
    bundle_sha256: str


def enroll(root, public_key, policy):
    """Review a signed, read-only OCI layout against independent installation policy."""
    signer = trusted(public_key, policy, 'publishers')
    verified = verify_airgap_bundle(root, public_key_pem=public_key)
    raw = read_json(root / 'engine' / 'manifest.json')
    require(isinstance(raw['capabilities'], list), 'Expected a capability list')
    raw['capabilities'] = tuple(raw['capabilities'])
    manifest = EngineManifest.model_validate(raw)
    SandboxProfile.pinned_image(manifest.image)
    require(manifest.capabilities == ('progress', 'usage'), 'Unsupported engine capabilities')
    config = verify_image(root / 'image', manifest.image.split('@')[1], manifest.architecture)['config']
    require(config.get('Entrypoint') == [manifest.entrypoint] and not config.get('Cmd')
            and not config.get('Volumes') and not config.get('Healthcheck')
            and not config.get('OnBuild') and not config.get('Env') and not config.get('StopSignal'),
            'Unexpected engine image defaults')
    entry = Enrollment(manifest=manifest, publisher=signer, bundle_sha256=verified['manifest_sha256'])
    require(approved(entry, policy), 'Missing tenant image approval')
    return entry


def approved(entry, policy):
    manifest = entry.manifest
    grant = policy['engines'].get(manifest.organization_id, {}).get(manifest.image)
    return (entry.publisher in policy['publishers'] and entry.publisher not in policy['revoked']
            and manifest.image not in policy['revoked_images']
            and grant == {'bundle_sha256': entry.bundle_sha256, 'publisher': entry.publisher,
                          'builder_id': manifest.builder_id, 'source_sha256': manifest.source_sha256,
                          'architecture': manifest.architecture})


def custom_policy(entry, current_policy, load_trust):
    """Install as current_policy on the isolated custom-engine controller only."""
    def check(cursor, plan):
        plan = validate_plan(plan)
        return (plan.attempt.organization_id == entry.manifest.organization_id
                and plan.profile.image == entry.manifest.image
                and plan.profile.isolation == 'vm-isolated'
                and current_policy(cursor, plan) is True
                and approved(entry, load_trust(cursor)))
    return check
