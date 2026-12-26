"""Render installation-owned Kubernetes admission for approved Runner profiles."""
import json

from governance.sandbox_manifests import sandbox_resource_limits
from .models import RunnerMachineProfiles

_API_VERSION = 'admissionregistration.k8s.io/v1'
_PROFILE_ANNOTATION = 'platform.ai/profile-sha256'


def _deny_binding(name):
    return {
        'apiVersion': _API_VERSION, 'kind': 'ValidatingAdmissionPolicyBinding', 'metadata': {'name': name},
        'spec': {'policyName': name, 'validationActions': ['Deny']},
    }


def build_profile_admission(profiles: RunnerMachineProfiles) -> tuple[dict, dict]:
    """Create a closed policy and Deny binding for one installation, without IO."""
    profiles = RunnerMachineProfiles.model_validate(profiles.model_dump(by_alias=True))
    approved = {
        profile.fingerprint(): {
            'image': profile.image, 'runtime': profile.runtime_class,
            'uid': str(profile.uid), 'gid': str(profile.gid), 'scratch': f'{profile.scratch_mib}Mi',
            'deadline': str(profile.deadline_seconds),
            **sandbox_resource_limits(profile),
        }
        for profile in (profiles.standard, profiles.large, profiles.x_large)
    }
    name = 'ai-runner-approved-profiles'
    policy = {
        'apiVersion': _API_VERSION, 'kind': 'ValidatingAdmissionPolicy', 'metadata': {'name': name},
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
                    has(variables.pod.activeDeadlineSeconds) &&
                    variables.pod.activeDeadlineSeconds == int(variables.profile['deadline']) &&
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
    return policy, _deny_binding(name)


def build_runtimeclass_protection(profiles: RunnerMachineProfiles) -> tuple[dict, dict]:
    """Prevent replacement or semantic edits of the selected installed RuntimeClasses."""
    profiles = RunnerMachineProfiles.model_validate(profiles.model_dump(by_alias=True))
    classes = sorted({profile.runtime_class for profile in (profiles.standard, profiles.large, profiles.x_large)})
    name = 'ai-runner-protected-runtimeclasses'
    policy = {
        'apiVersion': _API_VERSION, 'kind': 'ValidatingAdmissionPolicy', 'metadata': {'name': name},
        'spec': {
            'failurePolicy': 'Fail',
            'matchConstraints': {'resourceRules': [{
                'apiGroups': ['node.k8s.io'], 'apiVersions': ['v1'], 'resources': ['runtimeclasses'],
                'scope': 'Cluster', 'operations': ['CREATE', 'UPDATE', 'DELETE'],
            }]},
            'matchConditions': [{'name': 'approved-runtimeclass', 'expression':
                "(request.operation == 'CREATE' ? object.metadata.name : oldObject.metadata.name) in "
                + json.dumps(classes, separators=(',', ':'))}],
            'validations': [{
                'expression': """
                    request.operation == 'UPDATE' &&
                    object.handler == oldObject.handler &&
                    has(object.scheduling) == has(oldObject.scheduling) &&
                    (!has(object.scheduling) || object.scheduling == oldObject.scheduling) &&
                    has(object.overhead) == has(oldObject.overhead) &&
                    (!has(object.overhead) || object.overhead == oldObject.overhead)
                """.strip(),
                'message': 'Installed Runner RuntimeClasses cannot be replaced or change their isolation configuration.',
                'reason': 'Forbidden',
            }],
        },
    }
    return policy, _deny_binding(name)
