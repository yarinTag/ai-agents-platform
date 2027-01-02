"""Azure OpenAI adapter with SSRF/host guards, streaming, and fail-closed billing."""
from __future__ import annotations

from decimal import Decimal
import json
import re
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

from integrations.mcp_ssrf_guard import validate_remote_mcp_url
from runtime.chat_completion_stream import ChatCompletionStreamError, assemble_chat_completion
from runtime.direct_pricing import confirmed_usage
from storage.hosted_budget import reserve, settle

API_VERSION_PATTERN = re.compile(r'^\d{4}-\d{2}-\d{2}(-preview)?$')
DEPLOYMENT_PATTERN = re.compile(r'^[A-Za-z0-9._-]{1,64}$')
_AZURE_HOST_PATTERN = re.compile(
    r'^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:openai\.azure\.com|cognitiveservices\.azure\.com)$'
)
_PRE_EXECUTION_ERROR_CODES = frozenset({400, 401, 403, 404, 422, 429})
_TRUNCATION_FINISH_REASONS = frozenset({'length', 'content_filter'})
_REQUEST_FRAMING_BYTES = 4096
_MAX_RESPONSE_BYTES = 4 * 1024 * 1024

AZURE_OPENAI_MODELS: list[dict[str, Any]] = [
    {
        'id': 'gpt-4.1',
        'name': 'GPT-4.1 (Azure OpenAI)',
        'provider': 'Azure OpenAI',
        'description': 'Azure-hosted GPT-4.1 for coding, tool calling, and long-context reasoning',
        'context_window': 128000,
        'tier': 'executive',
    },
    {
        'id': 'gpt-4o',
        'name': 'GPT-4o (Azure OpenAI)',
        'provider': 'Azure OpenAI',
        'description': 'Azure-hosted GPT-4o for general software development and orchestration',
        'context_window': 128000,
        'tier': 'developer',
    },
    {
        'id': 'gpt-4.1-mini',
        'name': 'GPT-4.1 Mini (Azure OpenAI)',
        'provider': 'Azure OpenAI',
        'description': 'Low-latency Azure-hosted GPT-4.1 Mini for worker tasks',
        'context_window': 128000,
        'tier': 'worker',
    },
    {
        'id': 'gpt-4o-mini',
        'name': 'GPT-4o Mini (Azure OpenAI)',
        'provider': 'Azure OpenAI',
        'description': 'High-throughput Azure-hosted GPT-4o Mini for fast subtasks',
        'context_window': 128000,
        'tier': 'worker',
    },
    {
        'id': 'o3-mini',
        'name': 'o3-mini (Azure OpenAI)',
        'provider': 'Azure OpenAI',
        'description': 'Azure-hosted o3-mini reasoning model for architecture and verification',
        'context_window': 200000,
        'tier': 'architect',
    },
]

AZURE_OPENAI_PRICING: dict[str, dict[str, float]] = {
    'gpt-4.1': {'input': 2.00, 'output': 8.00},
    'gpt-4o': {'input': 2.50, 'output': 10.00},
    'gpt-4.1-mini': {'input': 0.40, 'output': 1.60},
    'gpt-4o-mini': {'input': 0.15, 'output': 0.60},
    'o3-mini': {'input': 1.10, 'output': 4.40},
}


class AzureOpenAIError(ValueError):
    """Raised when Azure OpenAI configuration, validation, or transport fails."""


class AzureOpenAIOutcomeUnknownError(AzureOpenAIError):
    """Raised when a post-dispatch error leaves the reservation in UNKNOWN state."""

    def __init__(self, message: str, *, reservation_id: str | None = None, reason: str = 'unknown'):
        super().__init__(message)
        self.reservation_id = reservation_id
        self.reason = reason


class AzureOpenAIUsageError(AzureOpenAIOutcomeUnknownError):
    """Raised when provider usage is missing, negative, or contradictory."""


def _validate_header_secret(value: str, label: str) -> str:
    if not isinstance(value, str) or not value or any(ch in value for ch in ('\r', '\n', '\x00')):
        raise AzureOpenAIError(f'Invalid {label} value.')
    if value.strip() != value:
        raise AzureOpenAIError(f'{label} must not have leading or trailing whitespace.')
    return value


def validate_azure_endpoint(
    endpoint: str,
    *,
    allowed_internal_hosts: tuple[str, ...] | list[str] = (),
    require_https: bool = True,
    resolver=None,
) -> str:
    cleaned = validate_remote_mcp_url(
        endpoint,
        allowed_internal_hosts=allowed_internal_hosts,
        require_https=require_https,
        resolver=resolver,
    )
    parsed = urlparse(cleaned)
    if parsed.path not in ('', '/') or parsed.query or parsed.fragment or parsed.params:
        raise AzureOpenAIError('Azure OpenAI endpoint must be a clean origin without path or query.')
    host = (parsed.hostname or '').strip().lower()
    allowlist = {h.strip().lower() for h in allowed_internal_hosts if h and h.strip()}
    if host not in allowlist and not _AZURE_HOST_PATTERN.fullmatch(host):
        raise AzureOpenAIError(
            f'Host {host!r} is not an allowed Azure OpenAI domain (*.openai.azure.com or *.cognitiveservices.azure.com).'
        )
    return cleaned.rstrip('/')


def validate_deployment_name(deployment_name: str) -> str:
    if not isinstance(deployment_name, str) or not DEPLOYMENT_PATTERN.fullmatch(deployment_name):
        raise AzureOpenAIError(f'Invalid Azure OpenAI deployment name: {deployment_name!r}.')
    if deployment_name in ('.', '..') or deployment_name.startswith('.') or deployment_name.endswith('.') or '..' in deployment_name:
        raise AzureOpenAIError(f'Deployment name contains disallowed path segments: {deployment_name!r}.')
    return deployment_name


def validate_api_version(api_version: str) -> str:
    if not isinstance(api_version, str) or not API_VERSION_PATTERN.fullmatch(api_version):
        raise AzureOpenAIError(f'Invalid Azure OpenAI api_version: {api_version!r}.')
    return api_version


def estimate_cost_usd(model_id: str, input_tokens: int, output_tokens: int) -> float:
    if model_id not in AZURE_OPENAI_PRICING:
        raise AzureOpenAIError(f'Unsupported or unpriced Azure OpenAI model: {model_id!r}.')
    if type(input_tokens) is not int or input_tokens < 0 or type(output_tokens) is not int or output_tokens < 0:
        raise AzureOpenAIError('Token counts must be non-negative integers.')
    rates = AZURE_OPENAI_PRICING[model_id]
    cost = (
        Decimal(input_tokens) * Decimal(str(rates['input']))
        + Decimal(output_tokens) * Decimal(str(rates['output']))
    ) / Decimal('1000000')
    return float(cost)


class AzureOpenAIAdapter:
    """Azure OpenAI Chat Completions client supporting API key and Entra ID bearer auth."""

    provider_id = 'direct_azure_openai'

    def __init__(
        self,
        *,
        endpoint: str,
        deployment_name: str,
        api_version: str,
        api_key: str | None = None,
        entra_bearer_token: str | None = None,
        allowed_internal_hosts: tuple[str, ...] | list[str] = (),
        require_https: bool = True,
        resolver=None,
        timeout_seconds: float = 120.0,
        http_transport: httpx.BaseTransport | None = None,
    ):
        self.endpoint = validate_azure_endpoint(
            endpoint,
            allowed_internal_hosts=allowed_internal_hosts,
            require_https=require_https,
            resolver=resolver,
        )
        self.deployment_name = validate_deployment_name(deployment_name)
        self.api_version = validate_api_version(api_version)
        if bool(api_key) == bool(entra_bearer_token):
            raise AzureOpenAIError('Provide exactly one of api_key or entra_bearer_token.')
        self._api_key = _validate_header_secret(api_key, 'api_key') if api_key else None
        self._bearer_token = (
            _validate_header_secret(entra_bearer_token, 'entra_bearer_token') if entra_bearer_token else None
        )
        self.timeout_seconds = float(timeout_seconds)
        self._http_transport = http_transport

    @staticmethod
    def estimate_cost_usd(model_id: str, input_tokens: int, output_tokens: int) -> float:
        return estimate_cost_usd(model_id, input_tokens, output_tokens)

    @property
    def request_url(self) -> str:
        return (
            f'{self.endpoint}/openai/deployments/{self.deployment_name}'
            f'/chat/completions?api-version={self.api_version}'
        )

    def _auth_headers(self) -> dict[str, str]:
        if self._api_key is not None:
            return {'api-key': self._api_key, 'Content-Type': 'application/json'}
        return {'Authorization': f'Bearer {self._bearer_token}', 'Content-Type': 'application/json'}

    def _mark_unknown(self, db: Any, reservation_id: str | None, reason: str) -> None:
        if db is not None and reservation_id is not None:
            settle(db, reservation_id, actual_usd=None, usage={'reason': reason})

    def chat_completion(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        max_tokens: int = 1024,
        temperature: float | None = None,
        tools: list[dict[str, Any]] | None = None,
        stream: bool = False,
        on_text: Callable[[str], None] | None = None,
        db: Any = None,
        budget_context: Any = None,
    ) -> dict[str, Any]:
        from runtime.engine_boundary import enforce_engine
        enforce_engine('direct_api')
        if model_id not in AZURE_OPENAI_PRICING:
            raise AzureOpenAIError(f'Unsupported or unpriced Azure OpenAI model: {model_id!r}.')
        if type(max_tokens) is not int or max_tokens <= 0:
            raise AzureOpenAIError('max_tokens must be a positive integer.')
        if (db is None) != (budget_context is None):
            raise AzureOpenAIError('Provide both db and budget_context together, or neither.')

        body: dict[str, Any] = {
            'messages': messages,
            'max_completion_tokens': max_tokens,
            'stream': bool(stream),
        }
        if temperature is not None:
            body['temperature'] = float(temperature)
        if tools:
            body['tools'] = tools
        if stream:
            body['stream_options'] = {'include_usage': True}

        reservation_id: str | None = None
        reserved_usd: float | None = None
        if db is not None and budget_context is not None:
            input_upper = len(json.dumps(body, ensure_ascii=False).encode('utf-8')) + _REQUEST_FRAMING_BYTES
            reserved_usd = estimate_cost_usd(model_id, input_upper, max_tokens)
            pricing_meta = {
                'provider': self.provider_id,
                'model': model_id,
                'deployment': self.deployment_name,
                'api_version': self.api_version,
                'rates_per_million': AZURE_OPENAI_PRICING[model_id],
                'source': 'AZURE_OPENAI_CATALOG',
            }
            reservation_id = reserve(db, budget_context, reserved_usd, pricing_meta)

        headers = self._auth_headers()
        timeout = httpx.Timeout(self.timeout_seconds, connect=min(15.0, self.timeout_seconds))
        try:
            with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False, transport=self._http_transport) as client:
                if stream:
                    headers['Accept-Encoding'] = 'identity'
                    with client.stream('POST', self.request_url, headers=headers, json=body) as response:
                        status_code = response.status_code
                        if status_code >= 300:
                            return self._handle_http_error(db, reservation_id, status_code)
                        ctype = response.headers.get('Content-Type', '').split(';', 1)[0].strip().lower()
                        encoding = response.headers.get('Content-Encoding', 'identity').strip().lower()
                        if ctype != 'text/event-stream' or encoding != 'identity':
                            self._mark_unknown(db, reservation_id, 'unexpected_stream_format')
                            raise AzureOpenAIOutcomeUnknownError(
                                'Azure OpenAI returned an unexpected stream format.',
                                reservation_id=reservation_id,
                                reason='unexpected_stream_format',
                            )
                        data = assemble_chat_completion(response.iter_raw(), on_text=on_text)
                else:
                    with client.stream('POST', self.request_url, headers=headers, json=body) as response:
                        status_code = response.status_code
                        if status_code >= 300:
                            return self._handle_http_error(db, reservation_id, status_code)
                        content_length = response.headers.get('Content-Length')
                        if content_length is not None:
                            try:
                                declared = int(content_length)
                            except ValueError:
                                declared = -1
                            if declared > _MAX_RESPONSE_BYTES:
                                self._mark_unknown(db, reservation_id, 'response_too_large')
                                raise AzureOpenAIOutcomeUnknownError(
                                    'Azure OpenAI response exceeded maximum allowed size.',
                                    reservation_id=reservation_id,
                                    reason='response_too_large',
                                )
                        chunks: list[bytes] = []
                        total = 0
                        for chunk in response.iter_bytes():
                            total += len(chunk)
                            if total > _MAX_RESPONSE_BYTES:
                                self._mark_unknown(db, reservation_id, 'response_too_large')
                                raise AzureOpenAIOutcomeUnknownError(
                                    'Azure OpenAI response exceeded maximum allowed size.',
                                    reservation_id=reservation_id,
                                    reason='response_too_large',
                                )
                            chunks.append(chunk)
                        data = json.loads(b''.join(chunks))
        except AzureOpenAIError:
            raise
        except (ChatCompletionStreamError, httpx.HTTPError, ValueError) as exc:
            self._mark_unknown(db, reservation_id, 'transport_or_parse_error')
            raise AzureOpenAIOutcomeUnknownError(
                'Azure OpenAI request failed after dispatch; reservation retained as UNKNOWN.',
                reservation_id=reservation_id,
                reason='transport_or_parse_error',
            ) from exc

        return self._finalize_response(
            db=db,
            reservation_id=reservation_id,
            reserved_usd=reserved_usd,
            model_id=model_id,
            data=data,
            streamed=bool(stream),
        )

    def _handle_http_error(self, db: Any, reservation_id: str | None, status_code: int) -> dict[str, Any]:
        if status_code in _PRE_EXECUTION_ERROR_CODES:
            if db is not None and reservation_id is not None:
                settle(db, reservation_id, actual_usd=0, usage={'http_status': status_code})
            raise AzureOpenAIError(f'Azure OpenAI rejected request with HTTP {status_code}.')
        self._mark_unknown(db, reservation_id, f'http_{status_code}')
        raise AzureOpenAIOutcomeUnknownError(
            f'Azure OpenAI returned ambiguous HTTP {status_code}; reservation retained as UNKNOWN.',
            reservation_id=reservation_id,
            reason=f'http_{status_code}',
        )

    def _finalize_response(
        self,
        *,
        db: Any,
        reservation_id: str | None,
        reserved_usd: float | None,
        model_id: str,
        data: Any,
        streamed: bool,
    ) -> dict[str, Any]:
        if not isinstance(data, dict) or not isinstance(data.get('choices'), list) or not data['choices']:
            self._mark_unknown(db, reservation_id, 'malformed_response')
            raise AzureOpenAIOutcomeUnknownError(
                'Azure OpenAI response is malformed; reservation retained as UNKNOWN.',
                reservation_id=reservation_id,
                reason='malformed_response',
            )
        choice = data['choices'][0]
        message = choice.get('message') if isinstance(choice, dict) else None
        if not isinstance(message, dict):
            self._mark_unknown(db, reservation_id, 'malformed_choice')
            raise AzureOpenAIOutcomeUnknownError(
                'Azure OpenAI response choice is malformed; reservation retained as UNKNOWN.',
                reservation_id=reservation_id,
                reason='malformed_choice',
            )
        finish_reason = choice.get('finish_reason')
        truncated = finish_reason in _TRUNCATION_FINISH_REASONS
        if truncated:
            self._mark_unknown(db, reservation_id, 'truncated_response')
            raise AzureOpenAIOutcomeUnknownError(
                'Azure OpenAI response was truncated; reservation retained as UNKNOWN.',
                reservation_id=reservation_id,
                reason='truncated_response',
            )

        usage = confirmed_usage(data.get('usage'))
        if not usage['usage_confirmed']:
            self._mark_unknown(db, reservation_id, 'invalid_or_contradictory_usage')
            raise AzureOpenAIUsageError(
                'Azure OpenAI usage is missing, negative, or contradictory; reservation retained as UNKNOWN.',
                reservation_id=reservation_id,
                reason='invalid_or_contradictory_usage',
            )

        actual_usd = estimate_cost_usd(model_id, usage['input_tokens'], usage['output_tokens'])
        if db is not None and reservation_id is not None:
            settle(db, reservation_id, actual_usd=actual_usd, usage=usage)

        return {
            'provider': self.provider_id,
            'model': model_id,
            'deployment': self.deployment_name,
            'response_id': data.get('id'),
            'text': message.get('content') or '',
            'calls': message.get('tool_calls') or [],
            'finish_reason': finish_reason,
            'truncated': False,
            'streamed': streamed,
            'input_tokens': usage['input_tokens'],
            'output_tokens': usage['output_tokens'],
            'usage_confirmed': True,
            'cost_usd': actual_usd,
            'reserved_usd': reserved_usd,
            'reservation_id': reservation_id,
            'reservation_state': 'SETTLED' if reservation_id is not None else None,
        }

    def invoke_with_budget(
        self,
        db: Any,
        context: Any,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        max_tokens: int = 1024,
        temperature: float | None = None,
        tools: list[dict[str, Any]] | None = None,
        stream: bool = False,
        on_text: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        return self.chat_completion(
            model_id=model_id,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            tools=tools,
            stream=stream,
            on_text=on_text,
            db=db,
            budget_context=context,
        )
