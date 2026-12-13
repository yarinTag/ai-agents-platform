"""Render installation-owned Kubernetes admission for approved Runner profiles."""
import json

from governance.sandbox_manifests import sandbox_resource_limits
from .models import RunnerMachineProfiles

_API_VERSION = 'admissionregistration.k8s.io/v1'
_NAME = 'ai-runner-approved-profiles'
_PROFILE_ANNOTATION = 'platform.ai/profile-sha256'


def build_profile_admission(profiles: RunnerMachineProfiles) -> tuple[dict, dict]:
    """Create a closed policy and Deny binding for one installation, without IO."""
    profiles = RunnerMachineProfiles.model_validate(profiles.model_dump(by_alias=True))
    approved = {
        profile.fingerprint(): {
            'image': profile.image, 'runtime': profile.runtime_class,
            'uid': str(profile.uid), 'gid': str(profile.gid), 'scratch': f'{profile.scratch_mib}Mi',
            **sandbox_resource_limits(profile),
        }
        for profile in (profiles.standard, profiles.large, profiles.x_large)
    }
    policy = {
        'apiVersion': _API_VERSION, 'kind': 'ValidatingAdmissionPolicy', 'metadata': {'name': _NAME},
        'spec': {
            'failurePolicy': 'Fail',
            'matchConstraints': {'resourceRules': [
                {'apiGroups': [group], 'apiVersions': ['v1'], 'resources': resources,
                 'scope': 'Namespaced', 'operations': ['CREATE', 'UPDATE']}
                for group, resources in (('', ['pods', 'pods/resize']), ('batch', ['jobs']))
            ]},
            'matchConditions': [{'name': 'runner-attempt-namespace',
                'expression': "request.namespace.matches('^sbx-[0-9a-f]{24}-[0-9a-f]{32}$')"}],
            'variables': [
                {'name': 'approved', 'expression': json.dumps(approved, sort_keys=True, separators=(',', ':'))},
                {'name': 'digest', 'expression': f"namespaceObject.metadata.annotations['{_PROFILE_ANNOTATION}']"},
                {'name': 'profile', 'expression': 'variables.approved[variables.digest]'},
                {'name': 'pod', 'expression':
                    "request.resource.resource == 'jobs' ? object.spec.template.spec : object.spec"},
                {'name': 'agent', 'expression': 'variables.pod.containers[0]'},
                {'name': 'resourceKeys', 'expression': "['cpu', 'memory', 'ephemeral-storage']"},
            ],
            'validations': [{
                'expression': f"""
                    namespaceObject != null && has(namespaceObject.metadata.annotations) &&
                    '{_PROFILE_ANNOTATION}' in namespaceObject.metadata.annotations &&
                    has(object.metadata.annotations) &&
                    '{_PROFILE_ANNOTATION}' in object.metadata.annotations &&
                    object.metadata.annotations['{_PROFILE_ANNOTATION}'] == variables.digest &&
                    variables.digest in variables.approved &&
                    size(variables.pod.containers) == 1 &&
                    variables.pod.runtimeClassName == variables.profile['runtime'] &&
                    variables.agent.image == variables.profile['image'] &&
                    variables.agent.securityContext.runAsUser == int(variables.profile['uid']) &&
                    variables.agent.securityContext.runAsGroup == int(variables.profile['gid']) &&
                    size(variables.pod.volumes) == 1 && variables.pod.volumes[0].name == 'scratch' &&
                    has(variables.pod.volumes[0].emptyDir) &&
                    quantity(variables.pod.volumes[0].emptyDir.sizeLimit)
                        .compareTo(quantity(variables.profile['scratch'])) == 0 &&
                    size(variables.agent.resources.requests) == size(variables.resourceKeys) &&
                    size(variables.agent.resources.limits) == size(variables.resourceKeys) &&
                    variables.resourceKeys.all(key,
                        key in variables.agent.resources.requests && key in variables.agent.resources.limits &&
                        quantity(variables.agent.resources.requests[key])
                            .compareTo(quantity(variables.profile[key])) == 0 &&
                        quantity(variables.agent.resources.limits[key])
                            .compareTo(quantity(variables.profile[key])) == 0)
                """.strip(),
                'message': 'Runner workload must match the installation-approved profile for its namespace.',
                'reason': 'Forbidden',
            }],
        },
    }
    binding = {
        'apiVersion': _API_VERSION, 'kind': 'ValidatingAdmissionPolicyBinding', 'metadata': {'name': _NAME},
        'spec': {'policyName': _NAME, 'validationActions': ['Deny']},
    }
    return policy, binding
