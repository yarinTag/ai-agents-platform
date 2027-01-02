"""AWS Bedrock adapter with strict region/SSRF validation and durable budget holds."""
from __future__ import annotations

from decimal import Decimal
import json
import re
from typing import Any, Callable

from integrations.mcp_ssrf_guard import validate_remote_mcp_url
from storage.hosted_budget import reserve, settle

REGION_PATTERN = re.compile(r'^[a-z]{2}-[a-z]+-\d$')
ALLOWED_BEDROCK_REGIONS: frozenset[str] = frozenset({
    'us-east-1', 'us-east-2', 'us-west-1', 'us-west-2',
    'eu-west-1', 'eu-west-2', 'eu-west-3', 'eu-central-1', 'eu-north-1', 'eu-south-1',
    'ap-northeast-1', 'ap-northeast-2', 'ap-northeast-3', 'ap-southeast-1', 'ap-southeast-2',
    'ap-south-1', 'ca-central-1', 'sa-east-1', 'me-south-1', 'af-south-1',
})

BEDROCK_MODELS: list[dict[str, Any]] = [
    {'id': 'anthropic.claude-3-7-sonnet-20250219-v1:0', 'name': 'Claude 3.7 Sonnet (Bedrock)',
     'provider': 'AWS Bedrock', 'description': 'Anthropic Claude 3.7 Sonnet hosted on AWS Bedrock',
     'context_window': 200000, 'tier': 'executive'},
    {'id': 'anthropic.claude-3-5-haiku-20241022-v1:0', 'name': 'Claude 3.5 Haiku (Bedrock)',
     'provider': 'AWS Bedrock', 'description': 'Low-latency Anthropic Claude 3.5 Haiku hosted on AWS Bedrock',
     'context_window': 200000, 'tier': 'worker'},
    {'id': 'amazon.nova-pro-v1:0', 'name': 'Amazon Nova Pro (Bedrock)',
     'provider': 'AWS Bedrock', 'description': 'Amazon multimodal reasoning and coding model on Bedrock',
     'context_window': 300000, 'tier': 'developer'},
    {'id': 'meta.llama3-3-70b-instruct-v1:0', 'name': 'Llama 3.3 70B Instruct (Bedrock)',
     'provider': 'AWS Bedrock', 'description': 'Meta Llama 3.3 70B Instruct hosted on AWS Bedrock',
     'context_window': 128000, 'tier': 'developer'},
]

BEDROCK_PRICING: dict[str, dict[str, float]] = {
    'anthropic.claude-3-7-sonnet-20250219-v1:0': {'input': 3.00, 'output': 15.00},
    'anthropic.claude-3-5-haiku-20241022-v1:0': {'input': 0.80, 'output': 4.00},
    'amazon.nova-pro-v1:0': {'input': 0.80, 'output': 3.20},
    'meta.llama3-3-70b-instruct-v1:0': {'input': 0.72, 'output': 0.72},
}

_TRUNCATION_STOP_REASONS = frozenset({'max_tokens', 'length', 'model_context_window_exceeded', 'content_filtered'})
_MAX_TOKENS_CAP, _REQUEST_FRAMING_BYTES = 2**53, 4096
_CACHE_CREATE_MULT, _CACHE_READ_MULT = Decimal('1.25'), Decimal('0.10')
_RESERVED_EXTRA_BODY_KEYS: frozenset[str] = frozenset({
    'max_tokens', 'max_new_tokens', 'max_gen_len', 'system', 'messages', 'prompt', 'anthropic_version', 'inferenceconfig',
})


class BedrockAdapterError(ValueError):
    """Raised when Bedrock configuration, input, or response validation fails."""


class BedrockBudgetOutcomeUnknownError(BedrockAdapterError):
    """Raised when post-dispatch failure leaves the durable reservation in UNKNOWN state."""

    def __init__(self, message: str, *, reservation_id: str | None = None, reason: str = 'unknown'):
        super().__init__(message)
        self.reservation_id = reservation_id
        self.reason = reason


def validate_bedrock_region(region: str, *, allowed_regions: frozenset[str] | set[str] | None = None) -> str:
    if not isinstance(region, str):
        raise BedrockAdapterError('AWS Bedrock region must be a string.')
    cleaned = region.strip()
    if not REGION_PATTERN.fullmatch(cleaned):
        raise BedrockAdapterError(f'Invalid AWS Bedrock region format: {cleaned!r}.')
    allowlist = ALLOWED_BEDROCK_REGIONS if allowed_regions is None else allowed_regions
    if cleaned not in allowlist:
        raise BedrockAdapterError(f'AWS Bedrock region is not allowlisted: {cleaned}.')
    return cleaned


def validate_bedrock_model(model_id: str) -> str:
    if not isinstance(model_id, str) or model_id.strip() not in BEDROCK_PRICING:
        raise BedrockAdapterError(f'Unsupported or unpriced AWS Bedrock model: {model_id!r}.')
    return model_id.strip()


def _is_valid_token_count(value: Any) -> bool:
    return type(value) is int and 0 <= value <= _MAX_TOKENS_CAP


def estimate_cost_usd(
    model_id: str, input_tokens: int, output_tokens: int,
    *, cache_creation_input_tokens: int = 0, cache_read_input_tokens: int = 0,
) -> float:
    """Compute exact USD cost from the Bedrock per-1M-token pricing table (with prompt caching rates)."""
    resolved = validate_bedrock_model(model_id)
    if not all(_is_valid_token_count(v) for v in (input_tokens, output_tokens, cache_creation_input_tokens, cache_read_input_tokens)):
        raise BedrockAdapterError('Token counts must be non-negative integers.')
    rates = BEDROCK_PRICING[resolved]
    in_rate = Decimal(str(rates['input']))
    cost = (
        Decimal(input_tokens) * in_rate
        + Decimal(cache_creation_input_tokens) * in_rate * _CACHE_CREATE_MULT
        + Decimal(cache_read_input_tokens) * in_rate * _CACHE_READ_MULT
        + Decimal(output_tokens) * Decimal(str(rates['output']))
    ) / Decimal('1000000')
    return float(cost)


def _extract_strict_usage(api: str, data: dict[str, Any]) -> dict[str, Any] | None:
    if api == 'converse':
        usage = data.get('usage')
        if not isinstance(usage, dict):
            return None
        inp = usage.get('inputTokens')
        out = usage.get('outputTokens')
        if not (_is_valid_token_count(inp) and _is_valid_token_count(out)):
            return None
        if 'totalTokens' in usage:
            tot = usage['totalTokens']
            if not _is_valid_token_count(tot) or tot != inp + out:
                return None
        return {'input_tokens': inp, 'output_tokens': out, 'total_tokens': inp + out}

    usage = data.get('usage')
    if isinstance(usage, dict):
        if 'input_tokens' in usage or 'output_tokens' in usage:
            inp = usage.get('input_tokens')
            out = usage.get('output_tokens')
            cache_create = usage.get('cache_creation_input_tokens', 0)
            cache_read = usage.get('cache_read_input_tokens', 0)
            if not all(_is_valid_token_count(v) for v in (inp, out, cache_create, cache_read)):
                return None
            if 'total_tokens' in usage:
                tot = usage['total_tokens']
                if not _is_valid_token_count(tot) or tot not in (inp + out, inp + cache_create + cache_read + out):
                    return None
            return {
                'input_tokens': inp,
                'output_tokens': out,
                'cache_creation_input_tokens': cache_create,
                'cache_read_input_tokens': cache_read,
                'total_tokens': inp + cache_create + cache_read + out,
            }
        if 'inputTokens' in usage or 'outputTokens' in usage:
            inp = usage.get('inputTokens')
            out = usage.get('outputTokens')
            if not (_is_valid_token_count(inp) and _is_valid_token_count(out)):
                return None
            if 'totalTokens' in usage:
                tot = usage['totalTokens']
                if not _is_valid_token_count(tot) or tot != inp + out:
                    return None
            return {'input_tokens': inp, 'output_tokens': out, 'total_tokens': inp + out}

    if 'prompt_token_count' in data or 'generation_token_count' in data:
        inp = data.get('prompt_token_count')
        out = data.get('generation_token_count')
        if not (_is_valid_token_count(inp) and _is_valid_token_count(out)):
            return None
        return {'input_tokens': inp, 'output_tokens': out, 'total_tokens': inp + out}
    return None


def _effective_max_tokens(api: str, payload: dict[str, Any]) -> int:
    if api == 'converse':
        val = payload.get('inferenceConfig', {}).get('maxTokens')
    else:
        body = json.loads(payload['body'])
        for key in ('max_tokens', 'max_gen_len'):
            if key in body:
                val = body[key]
                break
        else:
            val = body.get('inferenceConfig', {}).get('max_new_tokens')
    if type(val) is not int or val <= 0:
        raise BedrockAdapterError('Finalized Bedrock payload is missing a valid output token limit.')
    return val


def _normalize_converse_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized = []
    for msg in messages:
        role = msg.get('role')
        if role not in ('user', 'assistant'):
            raise BedrockAdapterError(f'Unsupported Bedrock Converse message role: {role!r}.')
        content = msg.get('content', '')
        if isinstance(content, str):
            blocks = [{'text': content}]
        elif isinstance(content, list):
            blocks = content
        else:
            raise BedrockAdapterError('Bedrock message content must be a string or block list.')
        normalized.append({'role': role, 'content': blocks})
    return normalized


class BedrockAdapter:
    """AWS Bedrock Converse / InvokeModel client with SSRF and budget protections."""

    provider_id = 'direct_bedrock'

    def __init__(
        self,
        *,
        region: str,
        endpoint_url: str | None = None,
        allowed_internal_hosts: tuple[str, ...] | list[str] = (),
        allowed_regions: frozenset[str] | set[str] | None = None,
        require_https: bool = True,
        resolver=None,
        transport: Callable[[str, dict[str, Any], str, str], Any] | None = None,
        timeout_seconds: float = 120.0,
    ):
        self.region = validate_bedrock_region(region, allowed_regions=allowed_regions)
        self.timeout_seconds = float(timeout_seconds)
        if endpoint_url is not None:
            self.endpoint_url = validate_remote_mcp_url(
                endpoint_url,
                allowed_internal_hosts=allowed_internal_hosts,
                require_https=require_https,
                resolver=resolver,
            ).rstrip('/')
        else:
            self.endpoint_url = f'https://bedrock-runtime.{self.region}.amazonaws.com'
        self._custom_endpoint = endpoint_url is not None
        self._transport = transport
        self._boto_client = None

    @staticmethod
    def estimate_cost_usd(
        model_id: str, input_tokens: int, output_tokens: int,
        *, cache_creation_input_tokens: int = 0, cache_read_input_tokens: int = 0,
    ) -> float:
        return estimate_cost_usd(model_id, input_tokens, output_tokens, cache_creation_input_tokens=cache_creation_input_tokens, cache_read_input_tokens=cache_read_input_tokens)

    def _get_boto_client(self):
        if self._boto_client is not None:
            return self._boto_client
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:
            raise BedrockAdapterError(
                'boto3 is not installed; install boto3 or provide a signed transport callable.'
            ) from exc
        kwargs: dict[str, Any] = {
            'region_name': self.region,
            'config': Config(
                retries={'max_attempts': 0, 'mode': 'standard'},
                read_timeout=self.timeout_seconds,
                connect_timeout=min(15.0, self.timeout_seconds),
            ),
        }
        if self._custom_endpoint:
            kwargs['endpoint_url'] = self.endpoint_url
        self._boto_client = boto3.client('bedrock-runtime', **kwargs)
        return self._boto_client

    def build_converse_request(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        system: str = '',
        max_tokens: int = 1024,
        temperature: float | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        resolved = validate_bedrock_model(model_id)
        if type(max_tokens) is not int or max_tokens <= 0:
            raise BedrockAdapterError('max_tokens must be a positive integer.')
        payload: dict[str, Any] = {
            'modelId': resolved,
            'messages': _normalize_converse_messages(messages),
            'inferenceConfig': {'maxTokens': max_tokens},
        }
        if temperature is not None:
            payload['inferenceConfig']['temperature'] = float(temperature)
        if system:
            payload['system'] = [{'text': system}]
        if tools:
            payload['toolConfig'] = {'tools': tools}
        return payload

    def build_invoke_model_request(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        system: str = '',
        max_tokens: int = 1024,
        temperature: float | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        resolved = validate_bedrock_model(model_id)
        if type(max_tokens) is not int or max_tokens <= 0:
            raise BedrockAdapterError('max_tokens must be a positive integer.')
        if resolved.startswith('anthropic.'):
            body: dict[str, Any] = {
                'anthropic_version': 'bedrock-2023-05-31',
                'max_tokens': max_tokens,
                'messages': messages,
            }
            if system:
                body['system'] = system
            if temperature is not None:
                body['temperature'] = float(temperature)
        elif resolved.startswith('amazon.nova'):
            body = {
                'messages': _normalize_converse_messages(messages),
                'inferenceConfig': {'max_new_tokens': max_tokens},
            }
            if system:
                body['system'] = [{'text': system}]
            if temperature is not None:
                body['inferenceConfig']['temperature'] = float(temperature)
        else:
            prompt_parts = [f'{m.get("role", "user")}: {m.get("content", "")}' for m in messages]
            if system:
                prompt_parts.insert(0, f'system: {system}')
            body = {'prompt': '\n'.join(prompt_parts), 'max_gen_len': max_tokens}
            if temperature is not None:
                body['temperature'] = float(temperature)
        if extra_body is not None:
            if not isinstance(extra_body, dict):
                raise BedrockAdapterError('extra_body must be a JSON object mapping.')
            conflicts = sorted(str(k) for k in extra_body if str(k).lower() in _RESERVED_EXTRA_BODY_KEYS)
            if conflicts:
                raise BedrockAdapterError(f'Reserved keys are forbidden in extra_body: {", ".join(conflicts)}.')
            body.update(extra_body)
        return {
            'modelId': resolved,
            'contentType': 'application/json',
            'accept': 'application/json',
            'body': json.dumps(body, ensure_ascii=False),
        }

    def _dispatch(self, api: str, payload: dict[str, Any]) -> dict[str, Any]:
        if self._transport is not None:
            raw = self._transport(api, payload, self.endpoint_url, self.region)
        else:
            client = self._get_boto_client()
            if api == 'converse':
                raw = client.converse(**payload)
            else:
                raw = client.invoke_model(**payload)
        if isinstance(raw, (bytes, str)):
            raw = json.loads(raw)
        if not isinstance(raw, dict):
            raise BedrockAdapterError('Bedrock response must be a JSON object.')
        if api == 'invoke_model' and 'body' in raw:
            stream_body = raw['body']
            if hasattr(stream_body, 'read'):
                stream_body = stream_body.read()
            if isinstance(stream_body, (bytes, str)):
                parsed = json.loads(stream_body)
                if not isinstance(parsed, dict):
                    raise BedrockAdapterError('Bedrock InvokeModel body must be a JSON object.')
                return parsed
            if isinstance(stream_body, dict):
                return stream_body
            raise BedrockAdapterError('Bedrock InvokeModel body is malformed.')
        return raw

    def parse_response(self, api: str, model_id: str, data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise BedrockAdapterError('Malformed Bedrock response payload.')
        if api == 'converse':
            output = data.get('output')
            message = output.get('message') if isinstance(output, dict) else None
            blocks = message.get('content') if isinstance(message, dict) else None
            if not isinstance(blocks, list):
                raise BedrockAdapterError('Malformed Bedrock Converse response: missing output.message.content.')
            text = '\n'.join(b['text'] for b in blocks if isinstance(b, dict) and isinstance(b.get('text'), str))
            calls = [b['toolUse'] for b in blocks if isinstance(b, dict) and isinstance(b.get('toolUse'), dict)]
            stop_reason = data.get('stopReason')
        else:
            content = data.get('content')
            if isinstance(content, list):
                text = '\n'.join(b['text'] for b in content if isinstance(b, dict) and isinstance(b.get('text'), str))
                calls = [b for b in content if isinstance(b, dict) and b.get('type') == 'tool_use']
            elif isinstance(data.get('output'), dict) and isinstance(data['output'].get('message'), dict):
                blocks = data['output']['message'].get('content')
                if not isinstance(blocks, list):
                    raise BedrockAdapterError('Malformed Bedrock InvokeModel Nova response.')
                text = '\n'.join(b['text'] for b in blocks if isinstance(b, dict) and isinstance(b.get('text'), str))
                calls = [b['toolUse'] for b in blocks if isinstance(b, dict) and isinstance(b.get('toolUse'), dict)]
            elif isinstance(data.get('generation'), str):
                text = data['generation']
                calls = []
            else:
                raise BedrockAdapterError('Malformed Bedrock InvokeModel response: unrecognized content shape.')
            stop_reason = data.get('stop_reason') or data.get('stopReason')

        truncated = stop_reason in _TRUNCATION_STOP_REASONS
        usage = _extract_strict_usage(api, data)
        return {
            'provider': self.provider_id,
            'model': model_id,
            'api': api,
            'text': text,
            'calls': calls,
            'stop_reason': stop_reason,
            'truncated': truncated,
            'usage': usage,
            'usage_confirmed': usage is not None,
        }

    def invoke_with_budget(
        self,
        db: Any,
        context: Any,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        system: str = '',
        max_tokens: int = 1024,
        temperature: float | None = None,
        api: str = 'converse',
        tools: list[dict[str, Any]] | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Reserve budget before dispatch, settle actual usage, or retain UNKNOWN on failure."""
        from runtime.engine_boundary import enforce_engine
        enforce_engine('direct_api')
        if api not in ('converse', 'invoke_model'):
            raise BedrockAdapterError(f'Unsupported Bedrock API mode: {api!r}.')
        resolved = validate_bedrock_model(model_id)
        if api == 'converse':
            payload = self.build_converse_request(
                model_id=resolved, messages=messages, system=system,
                max_tokens=max_tokens, temperature=temperature, tools=tools,
            )
        else:
            payload = self.build_invoke_model_request(
                model_id=resolved, messages=messages, system=system,
                max_tokens=max_tokens, temperature=temperature, extra_body=extra_body,
            )
        if self._transport is None:
            self._get_boto_client()  # Fail before creating a reservation if boto3 is absent.

        effective_max = _effective_max_tokens(api, payload)
        raw_payload = json.dumps(payload, ensure_ascii=False)
        input_upper = len(raw_payload.encode('utf-8')) + _REQUEST_FRAMING_BYTES
        has_cacheable = bool(system) or 'cache_control' in raw_payload or 'cachePoint' in raw_payload
        reserved_usd = estimate_cost_usd(
            resolved, 0 if has_cacheable else input_upper, effective_max,
            cache_creation_input_tokens=input_upper if has_cacheable else 0,
        )
        pricing_meta = {
            'provider': self.provider_id, 'model': resolved, 'region': self.region, 'api': api,
            'rates_per_million': BEDROCK_PRICING[resolved], 'source': 'BEDROCK_CATALOG',
            'cache_multipliers': {'creation': 1.25, 'read': 0.10},
        }
        reservation_id = reserve(db, context, reserved_usd, pricing_meta)

        try:
            raw = self._dispatch(api, payload)
        except Exception as exc:
            settle(db, reservation_id, actual_usd=None, usage={'reason': 'dispatch_error', 'error_type': type(exc).__name__})
            raise BedrockBudgetOutcomeUnknownError(
                'Bedrock request failed after dispatch; budget reservation retained as UNKNOWN.',
                reservation_id=reservation_id,
                reason='dispatch_error',
            ) from exc

        try:
            result = self.parse_response(api, resolved, raw)
        except Exception as exc:
            settle(db, reservation_id, actual_usd=None, usage={'reason': 'malformed_response'})
            raise BedrockBudgetOutcomeUnknownError(
                'Bedrock response was malformed; budget reservation retained as UNKNOWN.',
                reservation_id=reservation_id,
                reason='malformed_response',
            ) from exc

        if result['truncated']:
            settle(db, reservation_id, actual_usd=None, usage={'reason': 'truncated_response', 'stop_reason': result['stop_reason']})
            raise BedrockBudgetOutcomeUnknownError(
                'Bedrock response was truncated; budget reservation retained as UNKNOWN.',
                reservation_id=reservation_id,
                reason='truncated_response',
            )

        usage = result['usage']
        if usage is None:
            settle(db, reservation_id, actual_usd=None, usage={'reason': 'invalid_or_missing_usage'})
            raise BedrockBudgetOutcomeUnknownError(
                'Bedrock usage metadata is missing or invalid; budget reservation retained as UNKNOWN.',
                reservation_id=reservation_id,
                reason='invalid_or_missing_usage',
            )

        cache_create = usage.get('cache_creation_input_tokens', 0)
        cache_read = usage.get('cache_read_input_tokens', 0)
        billable_input = usage['input_tokens'] + cache_create + cache_read
        actual_usd = estimate_cost_usd(
            resolved, usage['input_tokens'], usage['output_tokens'],
            cache_creation_input_tokens=cache_create, cache_read_input_tokens=cache_read,
        )
        settle(db, reservation_id, actual_usd=actual_usd, usage=usage)
        result.update({
            'reservation_id': reservation_id, 'reservation_state': 'SETTLED', 'reserved_usd': reserved_usd,
            'cost_usd': actual_usd, 'input_tokens': billable_input, 'output_tokens': usage['output_tokens'],
        })
        return result
