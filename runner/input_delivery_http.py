"""Fixed private delivery endpoint and explicit mutual-TLS sender."""
import asyncio
import hashlib
import re
import ssl
import time

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from .input_delivery import (BINDING_HEADER, DELIVERY_PATH, MAX_RECEIPT_BYTES, InputDeliveryError,
    InputDeliveryReceipt, decode_binding, encode_binding, verify_readback)
from .input_payload import MAX_INPUT_BYTES, canonical, verify_input_payload
from .kubernetes_protocol import ClusterConnection
from .models import validate_plan
from .readiness import READY_CHALLENGE_HEADER, READY_INPUT_PATH, ReadyInputObservation, verify_input_observation
from .workload_input_identity import (WORKLOAD_INPUT_PATH, WORKLOAD_PROOF_HEADER, WorkloadInputDenied,
    decode_workload_proof, encode_workload_proof)


def input_delivery_router(receiver, authenticated_peer):
    """Mount only behind authenticated private ingress. Headers alone convey no peer authority."""
    if not callable(authenticated_peer):
        raise TypeError('Explicit authenticated transport peer resolver required.')
    router = APIRouter()

    @router.post(DELIVERY_PATH, status_code=201, include_in_schema=False)
    async def deliver(request: Request):
        try:
            peer = await run_in_threadpool(authenticated_peer, request)
            if not isinstance(peer, str) or not peer:
                raise PermissionError()
        except Exception:
            raise HTTPException(403, 'Input delivery denied.') from None
        headers = request.headers.getlist(BINDING_HEADER)
        lengths = request.headers.getlist('content-length')
        if (len(headers) != 1 or len(lengths) != 1
                or request.headers.getlist('content-type') != ['application/octet-stream']
                or request.headers.getlist('content-encoding') or request.headers.getlist('transfer-encoding')):
            raise HTTPException(400, 'Invalid input delivery headers.')
        try:
            binding = decode_binding(headers[0])
        except InputDeliveryError:
            raise HTTPException(400, 'Invalid input delivery binding.') from None
        if lengths[0] != str(binding.size):
            raise HTTPException(400, 'Invalid input delivery length.')
        try:
            await run_in_threadpool(receiver.authorize, peer, binding)
        except Exception:
            raise HTTPException(403, 'Input delivery denied.') from None
        payload = bytearray()
        try:
            async with asyncio.timeout(30):
                async for chunk in request.stream():
                    if len(payload) + len(chunk) > binding.size:
                        raise HTTPException(400, 'Invalid input delivery length.')
                    payload.extend(chunk)
        except TimeoutError:
            raise HTTPException(408, 'Input delivery timed out.') from None
        if len(payload) != binding.size:
            raise HTTPException(400, 'Invalid input delivery length.')
        try:
            receipt = await run_in_threadpool(receiver.receive, peer, binding, bytes(payload))
        except Exception:
            raise HTTPException(409, 'Input delivery could not be verified.') from None
        return Response(canonical(receipt.model_dump()), status_code=201, media_type='application/json',
                        headers={'Cache-Control': 'no-store'})

    return router


def workload_input_router(broker, authenticated_peer):
    """Mount only on authenticated workload ingress; no user or model authorization."""
    if not callable(authenticated_peer):
        raise TypeError('Explicit authenticated transport peer resolver required.')
    router = APIRouter()

    @router.post(WORKLOAD_INPUT_PATH, include_in_schema=False)
    async def consume(request: Request):
        try:
            peer = await run_in_threadpool(authenticated_peer, request)
            if not isinstance(peer, str) or not peer:
                raise PermissionError()
        except Exception:
            raise HTTPException(403, 'Workload input denied.') from None
        proofs = request.headers.getlist(WORKLOAD_PROOF_HEADER)
        if (len(proofs) != 1 or request.headers.getlist('transfer-encoding')
                or request.headers.getlist('content-length') != ['0']):
            raise HTTPException(400, 'Invalid workload input request.')
        try:
            proof = decode_workload_proof(proofs[0])
            body = await run_in_threadpool(broker.read, peer, proof)
        except Exception:
            raise HTTPException(403, 'Workload input denied.') from None
        return Response(body, media_type='application/octet-stream', headers={'Cache-Control': 'no-store'})

    return router


def ready_input_router(receiver, authenticated_peer, resolve):
    """Private read-back of already settled ciphertext, with no payload response."""
    if not callable(authenticated_peer) or not callable(resolve):
        raise TypeError('Explicit observer transport and current input authority required.')
    router = APIRouter()

    @router.post(READY_INPUT_PATH, include_in_schema=False)
    async def observe(request: Request):
        bindings = request.headers.getlist(BINDING_HEADER)
        challenges = request.headers.getlist(READY_CHALLENGE_HEADER)
        if (len(bindings) != 1 or len(challenges) != 1 or not re.fullmatch('[0-9a-f]{64}', challenges[0])
                or request.headers.getlist('transfer-encoding')
                or request.headers.getlist('content-length') != ['0']):
            raise HTTPException(400, 'Invalid input observation request.')
        try:
            peer = await run_in_threadpool(authenticated_peer, request)
            if not isinstance(peer, str) or not peer:
                raise PermissionError()
            binding = decode_binding(bindings[0])
            proof = await run_in_threadpool(receiver.observe_ready_input, peer, binding, challenges[0], resolve)
        except Exception:
            raise HTTPException(403, 'Input observation denied.') from None
        return Response(canonical(proof.model_dump()), media_type='application/json',
                        headers={'Cache-Control': 'no-store'})

    return router


class _PrivateInputClient:
    """Bounded mutual-TLS transport for fixed private input routes."""

    def __init__(self, connection, receiver_id, cert_file, key_file):
        self.connection = ClusterConnection.model_validate(connection.model_dump())
        if not all(isinstance(value, str) and value for value in (receiver_id, cert_file, key_file)):
            raise TypeError('Explicit receiver and mutual-TLS client certificate required.')
        self.receiver_id = receiver_id
        try:
            self._tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            self._tls.minimum_version = ssl.TLSVersion.TLSv1_2
            self._tls.load_verify_locations(cadata=self.connection.ca_pem)
            self._tls.load_cert_chain(cert_file, key_file)
        except (OSError, ValueError):
            raise InputDeliveryError('INPUT_DELIVERY_TLS_CONFIGURATION_INVALID') from None

    def _post(self, path, headers, payload, *, status, media, maximum):
        if path not in (DELIVERY_PATH, READY_INPUT_PATH, WORKLOAD_INPUT_PATH):
            raise InputDeliveryError('INPUT_ROUTE_OUTSIDE_PRIVATE_CLIENT')
        deadline = time.monotonic() + self.connection.response_budget_seconds
        try:
            transport = httpx.HTTPTransport(verify=self._tls, trust_env=False, retries=0)
            with httpx.Client(base_url=self.connection.server, transport=transport, trust_env=False,
                              follow_redirects=False, timeout=self.connection.io_timeout_seconds) as client:
                with client.stream('POST', path, content=payload, headers={
                    **headers, 'Content-Type': 'application/octet-stream',
                    'Accept': media, 'Accept-Encoding': 'identity',
                }) as response:
                    if (response.status_code != status or response.headers.get('content-type') != media
                            or response.headers.get('content-encoding', 'identity') != 'identity'):
                        raise InputDeliveryError('INPUT_DELIVERY_RESPONSE_UNCONFIRMED')
                    body = bytearray()
                    for chunk in response.iter_raw():
                        if len(body) + len(chunk) > maximum or time.monotonic() >= deadline:
                            raise InputDeliveryError('INPUT_DELIVERY_RESPONSE_UNCONFIRMED')
                        body.extend(chunk)
            if time.monotonic() >= deadline:
                raise InputDeliveryError('INPUT_DELIVERY_RESPONSE_UNCONFIRMED')
            return bytes(body)
        except InputDeliveryError:
            raise
        except Exception:
            raise InputDeliveryError('INPUT_DELIVERY_RESPONSE_UNCONFIRMED') from None


class RunnerInputDeliveryClient(_PrivateInputClient):
    """Explicit installation endpoint, caller certificate and destination receipt key."""

    def __init__(self, connection, receiver_id, cert_file, key_file, receipt_key):
        if not isinstance(receipt_key, Ed25519PublicKey):
            raise TypeError('Pinned receiver receipt verification key required.')
        super().__init__(connection, receiver_id, cert_file, key_file)
        self.receipt_key = receipt_key

    def deliver(self, binding, payload, *, not_before):
        if (binding.receiver_id != self.receiver_id or type(payload) is not bytes or len(payload) != binding.size
                or hashlib.sha256(payload).hexdigest() != binding.input_sha256 or int(time.time()) >= binding.deadline_at):
            raise InputDeliveryError('INPUT_DELIVERY_OUTSIDE_CURRENT_BINDING')
        header = encode_binding(binding)
        body = self._post(DELIVERY_PATH, {BINDING_HEADER: header}, payload, status=201,
                          media='application/json', maximum=MAX_RECEIPT_BYTES)
        try:
            receipt = InputDeliveryReceipt.model_validate_json(body)
            if canonical(receipt.model_dump()) != body:
                raise InputDeliveryError('INPUT_DELIVERY_RESPONSE_UNCONFIRMED')
            return verify_readback(binding, receipt, self.receipt_key, now=int(time.time()), not_before=not_before)
        except InputDeliveryError:
            raise
        except Exception:
            raise InputDeliveryError('INPUT_DELIVERY_RESPONSE_UNCONFIRMED') from None

    def observe(self, delivery, challenge, *, started_at):
        binding = delivery.binding
        if binding.receiver_id != self.receiver_id or int(time.time()) >= binding.deadline_at:
            raise InputDeliveryError('READY_INPUT_OBSERVATION_MISMATCH')
        body = self._post(READY_INPUT_PATH, {BINDING_HEADER: encode_binding(binding), READY_CHALLENGE_HEADER: challenge},
                          b'', status=200, media='application/json', maximum=MAX_RECEIPT_BYTES)
        try:
            proof = ReadyInputObservation.model_validate_json(body)
            if canonical(proof.model_dump()) != body:
                raise ValueError()
            return verify_input_observation(delivery, proof, self.receipt_key,
                challenge=challenge, started_at=started_at, now=int(time.time()))
        except ValueError:
            raise InputDeliveryError('READY_INPUT_OBSERVATION_UNCONFIRMED') from None


class RunnerWorkloadInputClient(_PrivateInputClient):
    """VM bootstrap fetcher; validates opaque response bytes against a trusted plan."""

    def fetch(self, plan, installation_id, proof):
        plan = validate_plan(plan)
        claim = proof.claim
        if (claim.receiver_id != self.receiver_id or claim.installation_id != installation_id
                or claim.organization_id != plan.attempt.organization_id or claim.attempt_id != plan.attempt.attempt_id
                or claim.plan_sha256 != plan.fingerprint()
                or not claim.issued_at <= int(time.time()) < min(claim.expires_at, plan.deadline_at)):
            raise WorkloadInputDenied('WORKLOAD_INPUT_OUTSIDE_TRUSTED_PLAN')
        body = self._post(WORKLOAD_INPUT_PATH, {WORKLOAD_PROOF_HEADER: encode_workload_proof(proof)}, b'',
                          status=200, media='application/octet-stream', maximum=MAX_INPUT_BYTES)
        try:
            verify_input_payload(plan, installation_id, body)
        except ValueError:
            raise WorkloadInputDenied('WORKLOAD_INPUT_READBACK_MISMATCH') from None
        if int(time.time()) >= min(claim.expires_at, plan.deadline_at):
            raise WorkloadInputDenied('WORKLOAD_INPUT_EXPIRED')
        return body
