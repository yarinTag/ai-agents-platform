"""Private, challenge-bound workflow interruption evidence transport."""
import asyncio
import re
import ssl
import time
from pathlib import Path

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool
from runner.kubernetes_protocol import ClusterConnection, ClusterTransportError, decode_object
from storage.workflow_interruption import _canonical


MONITOR_PATH = '/private/v1/workflow-interruption'
MAX_BODY = 262_144
_SCOPE = ('installation', 'execution', 'organization', 'department', 'snapshot_sha256', 'tasks')
_CLAIMS = ('owner_fenced', 'process_tree_stopped', 'sandbox_removed', 'external_effects_reconciled')


class InterruptionMonitorError(ValueError):
    """Observation absent, unverified or outside its bound scope."""


def _digest(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value)


def _validate_proposal(proposal):
    expected = set(_SCOPE + _CLAIMS + ('protocol', 'issued', 'nonce', 'decision'))
    if (not isinstance(proposal, dict) or set(proposal) != expected
            or proposal['protocol'] != 'workflow-interruption-v2'
            or proposal['decision'] != 'retire_without_replay'
            or not _digest(proposal['nonce']) or not _digest(proposal['snapshot_sha256'])
            or type(proposal['issued']) is not int or not 0 <= time.time() - proposal['issued'] <= 300
            or any(proposal[claim] is not True for claim in _CLAIMS)
            or not all(isinstance(proposal[key], str) and proposal[key] for key in _SCOPE[:4])
            or not isinstance(proposal['tasks'], list)
            or not all(isinstance(task, str) and task for task in proposal['tasks'])
            or proposal['tasks'] != sorted(set(proposal['tasks']))):
        raise InterruptionMonitorError('Invalid recovery proposal.')


class WorkflowInterruptionMonitor:
    """Independent monitor with a deployment-owned verified evidence lookup."""

    def __init__(self, authorize_peer, lookup_observation, signer):
        if (not callable(authorize_peer) or not callable(lookup_observation)
                or not isinstance(signer, Ed25519PrivateKey)):
            raise TypeError('Independent observation source, signer and peer policy required.')
        self.authorize_peer = authorize_peer
        self.lookup_observation = lookup_observation
        self.signer = signer

    def observe(self, peer, proposal):
        _validate_proposal(proposal)
        scope = {key: proposal[key] for key in _SCOPE}
        if self.authorize_peer(peer, scope) is not True:
            raise InterruptionMonitorError('Recovery monitor denied the peer.')
        # The lookup supplies independently acquired evidence. A request's
        # affirmative assertions are never accepted as observations.
        evidence = self.lookup_observation(scope)
        if (not isinstance(evidence, dict)
                or set(evidence) != set(_SCOPE + _CLAIMS + ('observed_at', 'evidence_sha256'))
                or any(evidence[key] != scope[key] for key in _SCOPE)
                or any(evidence[claim] is not True for claim in _CLAIMS)
                or type(evidence['observed_at']) is not int
                or not 0 <= time.time() - evidence['observed_at'] <= 300
                or not _digest(evidence['evidence_sha256'])):
            raise InterruptionMonitorError('Recovery monitor has no reconciled observation.')
        signed = {'statement': proposal, 'evidence_sha256': evidence['evidence_sha256']}
        return {**signed, 'signature': self.signer.sign(_canonical(signed)).hex()}


def interruption_monitor_router(service, authenticated_peer):
    """Mount only behind a private ingress that authenticates the mTLS peer."""
    if not isinstance(service, WorkflowInterruptionMonitor) or not callable(authenticated_peer):
        raise TypeError('Explicit monitor service and authenticated peer required.')
    router = APIRouter()

    @router.post(MONITOR_PATH, include_in_schema=False)
    async def observe(request: Request):
        try:
            peer = await run_in_threadpool(authenticated_peer, request)
            if not isinstance(peer, str) or not 0 < len(peer) <= 1024:
                raise ValueError()
        except Exception:
            raise HTTPException(403, 'Recovery observation denied.') from None
        lengths = request.headers.getlist('content-length')
        if (len(lengths) != 1 or not re.fullmatch('[1-9][0-9]{0,5}', lengths[0])
                or int(lengths[0]) > MAX_BODY
                or request.headers.getlist('content-type') != ['application/json']
                or request.headers.getlist('content-encoding') or request.headers.getlist('transfer-encoding')):
            raise HTTPException(400, 'Invalid recovery proposal.')
        size, body = int(lengths[0]), bytearray()
        try:
            async with asyncio.timeout(10):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > size:
                        raise ValueError()
                    body.extend(chunk)
            proposal = decode_object(bytes(body))
            if len(body) != size or _canonical(proposal) != body:
                raise ValueError()
            _validate_proposal(proposal)
        except (ValueError, ClusterTransportError, TimeoutError):
            raise HTTPException(400, 'Invalid recovery proposal.') from None
        try:
            receipt = await run_in_threadpool(service.observe, peer, proposal)
            encoded = _canonical(receipt)
            if len(encoded) > MAX_BODY:
                raise ValueError()
        except Exception:
            raise HTTPException(403, 'Recovery observation denied.') from None
        return Response(encoded, media_type='application/json', headers={'Cache-Control': 'no-store'})

    return router


class InterruptionMonitorClient:
    def __init__(self, connection, installation, cert_file, key_file, public_key):
        self.connection = ClusterConnection.model_validate(connection.model_dump())
        if not isinstance(installation, str) or not installation.strip() or not isinstance(public_key, bytes) or len(public_key) != 32:
            raise InterruptionMonitorError('Explicit installation and monitor public key required.')
        self.installation = installation
        self.public_key = public_key
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.tls.minimum_version = ssl.TLSVersion.TLSv1_2
        self.tls.load_verify_locations(cadata=self.connection.ca_pem)
        self.tls.load_cert_chain(cert_file, key_file)

    def observe(self, proposal):
        _validate_proposal(proposal)
        body = _canonical(proposal)
        if proposal['installation'] != self.installation or len(body) > MAX_BODY:
            raise InterruptionMonitorError('Recovery proposal outside configured monitor scope.')
        deadline = time.monotonic() + self.connection.response_budget_seconds
        try:
            transport = httpx.HTTPTransport(verify=self.tls, trust_env=False, retries=0)
            with httpx.Client(base_url=self.connection.server, transport=transport, trust_env=False,
                              follow_redirects=False, timeout=self.connection.io_timeout_seconds) as client:
                with client.stream('POST', MONITOR_PATH, content=body, headers={
                        'Content-Type': 'application/json', 'Accept': 'application/json',
                        'Accept-Encoding': 'identity'}) as response:
                    if (response.status_code != 200 or response.headers.get_list('content-type') != ['application/json']
                            or response.headers.get_list('content-encoding') not in ([], ['identity'])):
                        raise InterruptionMonitorError('Recovery observation unavailable.')
                    received = bytearray()
                    for chunk in response.iter_raw():
                        if time.monotonic() >= deadline or len(received) + len(chunk) > MAX_BODY:
                            raise InterruptionMonitorError('Recovery observation response limit.')
                        received.extend(chunk)
                    if time.monotonic() >= deadline:
                        raise InterruptionMonitorError('Recovery observation response limit.')
            receipt = decode_object(bytes(received))
            if _canonical(receipt) != received:
                raise InterruptionMonitorError('Noncanonical recovery observation.')
            return receipt
        except InterruptionMonitorError:
            raise
        except (httpx.HTTPError, OSError, ValueError, ClusterTransportError):
            raise InterruptionMonitorError('Recovery observation unverified.') from None


def load_monitor(path):
    """Host-owned configuration, with no tenant or model-controlled endpoints."""
    config = decode_object(Path(path).read_bytes())
    if set(config) != {'installation', 'server', 'ca_file', 'cert_file', 'key_file', 'public_key_file'}:
        raise InterruptionMonitorError('Invalid recovery monitor configuration.')
    connection = ClusterConnection(server=config['server'], ca_pem=Path(config['ca_file']).read_text(encoding='utf-8'))
    return InterruptionMonitorClient(connection, config['installation'], config['cert_file'],
        config['key_file'], Path(config['public_key_file']).read_bytes())
