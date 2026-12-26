"""Opt-in Sandbox Runner admission and operator-pinned machine profile resolution."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import stat
from typing import Optional, Tuple

from pydantic import ValidationError

from governance.sandbox_profile import SandboxProfile
from runner.models import MachineSize, RunnerMachineProfiles

RUNNER_PROFILES_ENV = 'PLATFORM_RUNNER_PROFILES_CONFIG'
_MAX_CONFIG_BYTES = 65536

_WORKFLOW_SIZE_TO_RUNNER: dict[str, MachineSize] = {
    'small': 'Standard',
    'medium': 'Large',
    'large': 'X-Large',
    'Standard': 'Standard',
    'Large': 'Large',
    'X-Large': 'X-Large',
}


class RunnerAdmissionUnavailable(ValueError):
    """Runner backend is not configured or cannot admit the requested profile; never fall back to host."""


@dataclass(frozen=True)
class RunnerAdmissionConfig:
    installation: str
    profiles: RunnerMachineProfiles
    cluster_config_file: Optional[Path] = None


def _strict_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key in Sandbox Runner configuration.')
        result[key] = value
    return result


def _reject_constant(token):
    raise ValueError(f'Non-standard JSON constant {token!r} is not allowed.')


def _read_regular_file(path: Path, *, max_bytes: int = _MAX_CONFIG_BYTES) -> str:
    if not path.is_absolute():
        raise RunnerAdmissionUnavailable('Sandbox Runner configuration path must be absolute.')
    try:
        info = os.lstat(path)
    except OSError as error:
        raise RunnerAdmissionUnavailable('Sandbox Runner configuration file cannot be accessed.') from error
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise RunnerAdmissionUnavailable('Sandbox Runner configuration must be a regular non-symlink file.')
    if info.st_size > max_bytes:
        raise RunnerAdmissionUnavailable('Sandbox Runner configuration exceeds maximum allowed size.')
    try:
        return path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as error:
        raise RunnerAdmissionUnavailable('Sandbox Runner configuration cannot be read.') from error


def configured_runner_profiles() -> RunnerAdmissionConfig:
    """Load operator-owned Runner machine profiles from host-managed config; fail closed if absent."""
    raw_path = os.environ.get(RUNNER_PROFILES_ENV, '').strip()
    if not raw_path:
        raise RunnerAdmissionUnavailable(
            'Sandbox Runner is not configured (PLATFORM_RUNNER_PROFILES_CONFIG is unset).'
        )
    text = _read_regular_file(Path(raw_path))
    try:
        payload = json.loads(text, object_pairs_hook=_strict_pairs, parse_constant=_reject_constant)
    except ValueError as error:
        raise RunnerAdmissionUnavailable('Sandbox Runner profile configuration is not valid strict JSON.') from error
    if not isinstance(payload, dict):
        raise RunnerAdmissionUnavailable('Sandbox Runner profile configuration must be a JSON object.')
    allowed = {'installation', 'profiles', 'cluster_config_file'}
    if not {'installation', 'profiles'}.issubset(payload) or set(payload) - allowed:
        raise RunnerAdmissionUnavailable('Sandbox Runner profile configuration has missing or unexpected fields.')
    installation = payload['installation']
    if (not isinstance(installation, str) or not installation.strip()
            or installation != installation.strip() or len(installation) > 128
            or any(ord(ch) < 32 for ch in installation)):
        raise RunnerAdmissionUnavailable('Explicit installation identifier is required for Sandbox Runner.')
    cluster_file = None
    if 'cluster_config_file' in payload and payload['cluster_config_file'] is not None:
        raw_cluster = payload['cluster_config_file']
        if (not isinstance(raw_cluster, str) or not raw_cluster.strip()
                or any(ord(ch) < 32 for ch in raw_cluster) or not Path(raw_cluster).is_absolute()):
            raise RunnerAdmissionUnavailable('cluster_config_file must be an absolute path.')
        cluster_file = Path(raw_cluster)
    try:
        profiles = RunnerMachineProfiles.model_validate(payload['profiles'])
    except ValidationError as error:
        raise RunnerAdmissionUnavailable('Operator-pinned Sandbox Runner profiles are invalid.') from error
    return RunnerAdmissionConfig(
        installation=installation,
        profiles=profiles,
        cluster_config_file=cluster_file,
    )


def resolve_runner_profile(
    machine_size: Optional[str] = None,
    *,
    config: Optional[RunnerAdmissionConfig] = None,
) -> Tuple[MachineSize, SandboxProfile]:
    """Map workflow machine size to an operator-pinned Runner SandboxProfile without host fallback."""
    cfg = config or configured_runner_profiles()
    requested = 'small' if machine_size is None else machine_size
    if not isinstance(requested, str):
        raise RunnerAdmissionUnavailable('Workflow machine_size for Sandbox Runner must be a string.')
    size = _WORKFLOW_SIZE_TO_RUNNER.get(requested)
    if size is None:
        raise RunnerAdmissionUnavailable(
            f'Unknown machine_size for Sandbox Runner: {requested!r}.'
        )
    return size, cfg.profiles.for_size(size)


def preflight_runner_step(definition, step, settings) -> Tuple[MachineSize, SandboxProfile]:
    """Validate that a workflow step targeting sandbox_runner has an approved pinned profile."""
    if definition.shared_workspace is not None:
        raise RunnerAdmissionUnavailable(
            'Sandbox Runner cannot be combined with legacy shared_workspace steps.'
        )
    override_size = step.params.get('machine_size') if isinstance(step.params, dict) else None
    size_label = override_size if override_size is not None else settings.machine_size
    return resolve_runner_profile(size_label)
