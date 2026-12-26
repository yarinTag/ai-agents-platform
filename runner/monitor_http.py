"""Opt-in mutual-TLS read channel for independent Runner monitor observations."""
import asyncio
import re
import secrets
import ssl
import time

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from .input_payload import canonical
from .kubernetes_protocol import ClusterConnection
from .monitor_evidence import (MAX_MONITOR_BODY, MONITOR_PATH, MonitorQuery,
    SignedMonitorReply, sign_monitor_reply, verify_monitor_reply)


class MonitorChannelError(ValueError):
    """Fixed diagnostics for the private monitoring channel."""


class EvidenceMonitorService:
    """Read already-attested evidence through a deployment-owned lookup."""
    def __init__(self, authorize_controller, lookup_observation, reply_signer):
        if (not callable(authorize_controller) or not callable(lookup_observation)
                or not isinstance(reply_signer, Ed25519PrivateKey)):
            raise TypeError('Explicit monitor policy, evidence source and reply signer required.')
        self._authorize = authorize_controller
        self._lookup = lookup_observation
        self._sign = reply_signer

    def observe(self, peer, query):
        query = MonitorQuery.model_validate(query.model_dump())
        if not isinstance(peer, str) or not 0 < len(peer) <= 1024 or self._authorize(peer, query.scope) is not True:
            raise PermissionError('MONITOR_CONTROLLER_DENIED')
        return sign_monitor_reply(query, self._lookup(query.scope), self._sign)


def monitor_evidence_router(service, authenticated_peer):
    """The explicitly mounted private ingress supplies the verified mTLS peer."""
    if not isinstance(service, EvidenceMonitorService) or not callable(authenticated_peer):
        raise TypeError('Explicit monitor service and authenticated transport peer required.')
    router = APIRouter()

    @router.post(MONITOR_PATH, include_in_schema=False)
    async def observe(request: Request):
        try:
            peer = await run_in_threadpool(authenticated_peer, request)
            if not isinstance(peer, str) or not 0 < len(peer) <= 1024:
                raise PermissionError()
        except Exception:
            raise HTTPException(403, 'Observation denied.') from None
        lengths = request.headers.getlist('content-length')
        if (len(lengths) != 1 or not re.fullmatch(r'[1-9][0-9]{0,3}', lengths[0])
                or int(lengths[0]) > MAX_MONITOR_BODY
                or request.headers.getlist('content-type') != ['application/json']
                or request.headers.getlist('content-encoding') or request.headers.getlist('transfer-encoding')):
            raise HTTPException(400, 'Invalid observation request.')
        size = int(lengths[0])
        body = bytearray()
        try:
            async with asyncio.timeout(10):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > size:
                        raise HTTPException(400, 'Invalid observation request.')
                    body.extend(chunk)
        except TimeoutError:
            raise HTTPException(408, 'Observation request timed out.') from None
        try:
            query = MonitorQuery.model_validate_json(body)
            if len(body) != size or canonical(query.model_dump()) != body:
                raise ValueError()
        except ValueError:
            raise HTTPException(400, 'Invalid observation request.') from None
        try:
            reply = await run_in_threadpool(service.observe, peer, query)
        except Exception:
            raise HTTPException(403, 'Observation denied.') from None
        return Response(canonical(reply.model_dump()), media_type='application/json',
                        headers={'Cache-Control': 'no-store'})

    return router


class RunnerMonitorClient:
    """Bounded single request to an explicitly pinned private monitor."""
    def __init__(self, connection, cert_file, key_file, reply_key):
        self.connection = ClusterConnection.model_validate(connection.model_dump())
        if (not all(isinstance(path, str) and path for path in (cert_file, key_file))
                or not isinstance(reply_key, Ed25519PublicKey)):
            raise TypeError('Explicit monitor mutual TLS identity and reply key required.')
        self.reply_key = reply_key
        try:
            self._tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            self._tls.minimum_version = ssl.TLSVersion.TLSv1_2
            self._tls.load_verify_locations(cadata=self.connection.ca_pem)
            self._tls.load_cert_chain(cert_file, key_file)
        except (OSError, ValueError):
            raise MonitorChannelError('MONITOR_TLS_CONFIGURATION_INVALID') from None

    def observe(self, scope):
        query = MonitorQuery(scope=scope, challenge=secrets.token_hex(32))
        content = canonical(query.model_dump())
        deadline = time.monotonic() + self.connection.response_budget_seconds
        try:
            transport = httpx.HTTPTransport(verify=self._tls, trust_env=False, retries=0)
            with httpx.Client(base_url=self.connection.server, transport=transport, trust_env=False,
                              follow_redirects=False, timeout=self.connection.io_timeout_seconds) as client:
                with client.stream('POST', MONITOR_PATH, content=content, headers={
                        'Content-Type': 'application/json', 'Accept': 'application/json',
                        'Accept-Encoding': 'identity'}) as response:
                    if (response.status_code != 200 or response.headers.get_list('content-type') != ['application/json']
                            or response.headers.get_list('content-encoding') not in ([], ['identity'])):
                        raise MonitorChannelError('MONITOR_OBSERVATION_UNAVAILABLE')
                    body = bytearray()
                    for chunk in response.iter_raw():
                        if time.monotonic() >= deadline or len(body) + len(chunk) > MAX_MONITOR_BODY:
                            raise MonitorChannelError('MONITOR_RESPONSE_LIMIT')
                        body.extend(chunk)
                    if time.monotonic() >= deadline:
                        raise MonitorChannelError('MONITOR_RESPONSE_LIMIT')
            reply = SignedMonitorReply.model_validate_json(body)
            if canonical(reply.model_dump()) != body:
                raise ValueError()
            return verify_monitor_reply(query, reply, self.reply_key)
        except MonitorChannelError:
            raise
        except (httpx.HTTPError, OSError, ValueError):
            raise MonitorChannelError('MONITOR_OBSERVATION_UNVERIFIED') from None
