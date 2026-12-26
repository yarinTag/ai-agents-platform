"""Inactive plan-bound HTTPS transport. No credentials/config/startup discovery.

The trusted host owns admission/ownership callbacks and journaling. This module
does not prove cluster policy, atomically fence namespace ABA, or wire a Runner.
"""
import hashlib
import json
import re
import ssl
import time
from types import MappingProxyType

import httpx
from pydantic import TypeAdapter

from governance.sandbox_manifests import build_sandbox_bundle
from .models import OwnedResource, validate_plan
from .readiness import connection_sha256
from .workload_input_identity import PodName
from .kubernetes_protocol import (
    ClusterConnection, ClusterTransportError, DeleteAcknowledgement, MAX_REQUEST_BYTES,
    MAX_RESPONSE_BYTES, bind_manifest, decode_object, delete_acknowledgement, mutation_failure_outcome,
    not_found, resource_receipt,
)


class KubernetesTransport:
    def __init__(self, plan, connection, token_provider, authorize):
        self.plan = validate_plan(plan)
        self._plan_sha256 = self.plan.fingerprint()
        connection = ClusterConnection.model_validate(connection.model_dump())
        if not callable(token_provider) or not callable(authorize):
            raise TypeError('Explicit host credential and current mutation authorizers required.')
        self.connection, self.token_provider, self.authorize = connection, token_provider, authorize
        self.manifests = {item['kind']: item for item in build_sandbox_bundle(self.plan.profile, self.plan.attempt)}
        self.namespace = self.manifests['Namespace']['metadata']['name']
        self.collections = MappingProxyType({
            'Namespace': '/api/v1/namespaces',
            'ServiceAccount': f'/api/v1/namespaces/{self.namespace}/serviceaccounts',
            'ResourceQuota': f'/api/v1/namespaces/{self.namespace}/resourcequotas',
            'NetworkPolicy': f'/apis/networking.k8s.io/v1/namespaces/{self.namespace}/networkpolicies',
            'Job': f'/apis/batch/v1/namespaces/{self.namespace}/jobs',
        })
        self.paths = MappingProxyType({kind: path + '/' + self.manifests[kind]['metadata']['name']
                                      for kind, path in self.collections.items()})
        self.runtime_class_path = '/apis/node.k8s.io/v1/runtimeclasses/' + self.plan.profile.runtime_class
        self.pods_path = f'/api/v1/namespaces/{self.namespace}/pods'
        self._read_paths = frozenset((*self.paths.values(), self.runtime_class_path, self.collections['NetworkPolicy']))
        self._create_paths = frozenset(self.collections.values())
        try:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname = True
            context.verify_mode = ssl.CERT_REQUIRED
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_verify_locations(cadata=connection.ca_pem)
        except (ssl.SSLError, ValueError):
            raise ClusterTransportError('INVALID_CLUSTER_CA', 'NOT_DISPATCHED') from None
        transport = httpx.HTTPTransport(verify=context, trust_env=False, retries=0,
            limits=httpx.Limits(max_connections=2, max_keepalive_connections=1))
        self.client = httpx.Client(base_url=connection.server, transport=transport,
            trust_env=False, follow_redirects=False, timeout=connection.io_timeout_seconds)

    def close(self):
        self.client.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _remaining_create_seconds(self):
        now = time.time()
        if not self.plan.requested_at <= now < self.plan.deadline_at:
            raise ClusterTransportError('ATTEMPT_LIFETIME_EXPIRED', 'NOT_DISPATCHED')
        return int(self.plan.deadline_at - now)

    def _check_create_lifetime(self, kind, payload):
        remaining = self._remaining_create_seconds()
        if kind == 'Job' and payload['spec']['activeDeadlineSeconds'] > remaining:
            raise ClusterTransportError('JOB_LIFETIME_REQUIRES_REPLAN', 'NOT_DISPATCHED')

    def _request(self, method, path, *, payload=None, kind=None, namespace_uid=None, pod_name=None, job_uid=None):
        try:
            if validate_plan(self.plan).fingerprint() != self._plan_sha256:
                raise ValueError()
        except (ValueError, AttributeError):
            raise ClusterTransportError('IMMUTABLE_PLAN_CHANGED', 'NOT_DISPATCHED') from None
        allowed_paths = {'GET': self._read_paths, 'POST': self._create_paths, 'DELETE': self.paths.values()}
        named_pod = (method == 'GET' and pod_name is not None and
                     path == self._pod_path(pod_name))
        owned_pods = (method == 'GET' and path == self.pods_path and isinstance(job_uid, str)
                      and re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9_.-]{0,61}[A-Za-z0-9])?', job_uid))
        if not named_pod and not owned_pods and path not in allowed_paths.get(method, ()):
            raise ClusterTransportError('PATH_OUTSIDE_PLAN', 'NOT_DISPATCHED')
        mutation = method != 'GET'
        body = None
        if payload is not None:
            body = json.dumps(payload, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
            if len(body) > MAX_REQUEST_BYTES:
                raise ClusterTransportError('REQUEST_TOO_LARGE', 'NOT_DISPATCHED')
        try:
            token = self.token_provider()
        except Exception:
            raise ClusterTransportError('CLUSTER_CREDENTIAL_UNAVAILABLE', 'NOT_DISPATCHED') from None
        if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9._~+/-]+={0,2}', token) or len(token) > 16384:
            raise ClusterTransportError('CLUSTER_CREDENTIAL_UNAVAILABLE', 'NOT_DISPATCHED')
        if mutation:
            if method == 'POST':
                self._check_create_lifetime(kind, payload)
            action = 'create' if method == 'POST' else 'delete'
            try:
                binding = ({'cluster_connection_sha256': connection_sha256(self.connection)}
                           if action == 'create' and kind == 'Job' else {})
                permitted = self.authorize(self.plan.fingerprint(), action, kind,
                    hashlib.sha256(body).hexdigest(), namespace_uid, **binding)
            except Exception:
                permitted = False
            if permitted is not True:
                raise ClusterTransportError('CURRENT_MUTATION_AUTHORITY_DENIED', 'NOT_DISPATCHED')
            if method == 'POST':
                self._check_create_lifetime(kind, payload)
        deadline = time.monotonic() + self.connection.response_budget_seconds
        try:
            params = {'labelSelector': f'batch.kubernetes.io/controller-uid={job_uid}', 'limit': '2'} if owned_pods else None
            with self.client.stream(method, path, content=body, params=params, headers={
                    'Authorization': 'Bearer ' + token, 'Accept': 'application/json',
                    'Accept-Encoding': 'identity', 'Content-Type': 'application/json'}) as response:
                if response.headers.get('content-encoding', 'identity').lower() != 'identity':
                    raise ClusterTransportError('COMPRESSED_CLUSTER_RESPONSE', 'UNKNOWN')
                length = response.headers.get('content-length')
                if length is not None and (not length.isdecimal() or int(length) > MAX_RESPONSE_BYTES):
                    raise ClusterTransportError('CLUSTER_RESPONSE_TOO_LARGE', 'UNKNOWN')
                chunks, size = [], 0
                for chunk in response.iter_raw():
                    size += len(chunk)
                    if size > MAX_RESPONSE_BYTES or time.monotonic() >= deadline:
                        raise ClusterTransportError('CLUSTER_RESPONSE_BOUND', 'UNKNOWN')
                    chunks.append(chunk)
                if time.monotonic() >= deadline:
                    raise ClusterTransportError('CLUSTER_RESPONSE_BOUND', 'UNKNOWN')
                return response.status_code, decode_object(b''.join(chunks))
        except ClusterTransportError:
            raise
        except Exception:
            raise ClusterTransportError('CLUSTER_REQUEST_FAILED', 'UNKNOWN' if mutation else 'READ_FAILED') from None

    def get(self, path):
        if path not in self.paths.values():
            raise ClusterTransportError('PATH_OUTSIDE_PLAN', 'NOT_DISPATCHED')
        status, body = self._request('GET', path)
        if not_found(body, status):
            return None
        if status != 200:
            raise ClusterTransportError('CLUSTER_READ_REJECTED', 'READ_FAILED')
        kind = next(kind for kind, expected in self.paths.items() if expected == path)
        expected = self.manifests[kind]
        identity = {'name': expected['metadata']['name']}
        if kind != 'Namespace':
            identity['namespace'] = self.namespace
        resource_receipt(body, {'kind': kind, 'apiVersion': expected['apiVersion'], 'metadata': identity})
        return body

    def runtime_class(self):
        status, body = self._request('GET', self.runtime_class_path)
        if not_found(body, status):
            return None
        if status != 200:
            raise ClusterTransportError('RUNTIME_CLASS_READ_REJECTED', 'READ_FAILED')
        return body

    def network_policies(self):
        status, body = self._request('GET', self.collections['NetworkPolicy'])
        if status != 200:
            raise ClusterTransportError('NETWORK_POLICY_LIST_REJECTED', 'READ_FAILED')
        return body

    def _pod_path(self, name):
        try:
            name = TypeAdapter(PodName).validate_python(name, strict=True)
        except ValueError:
            raise ClusterTransportError('POD_OUTSIDE_PLAN', 'NOT_DISPATCHED') from None
        return f'/api/v1/namespaces/{self.namespace}/pods/{name}'

    def workload_pod(self, name):
        status, body = self._request('GET', self._pod_path(name), pod_name=name)
        if not_found(body, status):
            return None
        if status != 200:
            raise ClusterTransportError('POD_READ_REJECTED', 'READ_FAILED')
        return body

    def job_pods(self, job_uid):
        status, body = self._request('GET', self.pods_path, job_uid=job_uid)
        if status != 200:
            raise ClusterTransportError('POD_LIST_REJECTED', 'READ_FAILED')
        return body

    def _namespace(self, receipt, *, for_create=False):
        try:
            receipt = OwnedResource.model_validate(receipt.model_dump())
            if receipt.kind != 'Namespace' or receipt.name != self.namespace:
                raise ValueError()
        except (AttributeError, ValueError):
            raise ClusterTransportError('NAMESPACE_RECEIPT_REQUIRED', 'NOT_DISPATCHED') from None
        body = self.get(self.paths['Namespace'])
        if body is None:
            return None
        if body.get('metadata', {}).get('uid') != receipt.uid:
            raise ClusterTransportError('NAMESPACE_UID_CHANGED', 'UNKNOWN')
        annotations = body['metadata'].get('annotations', {})
        if for_create and (not isinstance(annotations, dict) or
                annotations.get('platform.ai/plan-sha256') != self._plan_sha256):
            raise ClusterTransportError('NAMESPACE_PLAN_CHANGED', 'UNKNOWN')
        return receipt.uid

    def create(self, kind, *, namespace_receipt=None):
        if not isinstance(kind, str) or kind not in self.manifests:
            raise ClusterTransportError('RESOURCE_OUTSIDE_PLAN', 'NOT_DISPATCHED')
        self._remaining_create_seconds()
        namespace_uid = None
        if kind != 'Namespace':
            namespace_uid = self._namespace(namespace_receipt, for_create=True)
            if namespace_uid is None:
                raise ClusterTransportError('NAMESPACE_ABSENT', 'NOT_DISPATCHED')
        # Re-render; no mutable manifest returned elsewhere can extend this request.
        manifest = next(item for item in build_sandbox_bundle(self.plan.profile, self.plan.attempt)
                        if item['kind'] == kind)
        bind_manifest(manifest, self.plan, namespace_uid)
        if kind == 'Job':
            remaining = self._remaining_create_seconds()
            if remaining < 1:
                raise ClusterTransportError('JOB_LIFETIME_REQUIRES_REPLAN', 'NOT_DISPATCHED')
            # Leave room for a second of authorization latency without changing the authorized request.
            manifest['spec']['activeDeadlineSeconds'] = max(1, remaining - 1)
        status, body = self._request('POST', self.collections[kind], payload=manifest,
                                     kind=kind, namespace_uid=namespace_uid)
        if status != 201:
            outcome = mutation_failure_outcome(body, status)
            raise ClusterTransportError('CREATE_NOT_ACKNOWLEDGED', outcome)
        return resource_receipt(body, manifest)

    def delete(self, resource, *, namespace_receipt=None):
        try:
            resource = OwnedResource.model_validate(resource.model_dump())
        except (ValueError, AttributeError):
            raise ClusterTransportError('RESOURCE_RECEIPT_REQUIRED', 'NOT_DISPATCHED') from None
        if resource.name != self.manifests[resource.kind]['metadata']['name']:
            raise ClusterTransportError('RESOURCE_OUTSIDE_PLAN', 'NOT_DISPATCHED')
        namespace_uid = resource.uid if resource.kind == 'Namespace' else self._namespace(namespace_receipt)
        if namespace_uid is None:
            return DeleteAcknowledgement(resource=resource, status='ABSENT')
        options = {'apiVersion': 'v1', 'kind': 'DeleteOptions', 'propagationPolicy': 'Foreground',
                   'preconditions': {'uid': resource.uid}}
        status, body = self._request('DELETE', self.paths[resource.kind], payload=options,
                                     kind=resource.kind, namespace_uid=namespace_uid)
        if not_found(body, status):
            return DeleteAcknowledgement(resource=resource, status='ABSENT')
        if status not in (200, 202):
            outcome = mutation_failure_outcome(body, status)
            raise ClusterTransportError('DELETE_NOT_ACKNOWLEDGED', outcome)
        return delete_acknowledgement(body, resource, self.manifests[resource.kind])
