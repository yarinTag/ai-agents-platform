"""SSRF and redirect protection for remote enterprise MCP servers (AI-76)."""
import ipaddress
import socket
from urllib.parse import urlparse

_METADATA_HOSTS = frozenset({
    '169.254.169.254',
    'metadata.google.internal',
    'metadata.goog',
    '100.100.100.200',
    'fd00:ec2::254',
})


class SSRFViolationError(ValueError):
    """Raised when a remote MCP URL or redirect targets a disallowed network destination."""


def _is_restricted_ip(ip_str: str) -> bool:
    addr = ipaddress.ip_address(ip_str)
    return (
        not addr.is_global
        or addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def _check_address(value, explicitly_allowed):
    addr = ipaddress.ip_address(value)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    if (str(addr) in _METADATA_HOSTS or addr.is_link_local or addr.is_unspecified
            or addr.is_multicast or addr.is_reserved):
        raise SSRFViolationError('Blocked MCP metadata or special-use address.')
    if _is_restricted_ip(str(addr)) and not explicitly_allowed:
        raise SSRFViolationError('Unapproved private MCP address.')


def pinned_address(url, *, allow_private_endpoint=False):
    """Validate every DNS answer and connect to one of those exact addresses."""
    host = urlparse(url).hostname
    answers = []

    def resolve(*args, **kwargs):
        records = socket.getaddrinfo(*args, **kwargs)
        answers.extend(item[4][0] for item in records)
        return records

    validate_remote_mcp_url(url, allowed_internal_hosts=(host,) if allow_private_endpoint else (),
                            resolver=resolve)
    return str(ipaddress.ip_address(answers[0] if answers else host))


def validate_remote_mcp_url(
    url: str,
    *,
    allowed_internal_hosts: tuple[str, ...] | list[str] = (),
    require_https: bool = True,
    resolver=None,
) -> str:
    """Validate a remote MCP endpoint against SSRF, cloud metadata, and unapproved private networks."""
    if not isinstance(url, str) or not url.strip() or len(url) > 2048:
        raise SSRFViolationError('MCP endpoint URL must be a non-empty string up to 2048 chars.')
    parsed = urlparse(url.strip())
    allowed_schemes = ('https',) if require_https else ('https', 'http')
    if parsed.scheme not in allowed_schemes:
        raise SSRFViolationError(f'Disallowed MCP URL scheme: {parsed.scheme or "missing"}.')
    if parsed.username or parsed.password:
        raise SSRFViolationError('Embedded credentials in MCP URLs are prohibited.')
    host = (parsed.hostname or '').strip().lower()
    if not host:
        raise SSRFViolationError('MCP URL must include a valid hostname.')
    if host in _METADATA_HOSTS:
        raise SSRFViolationError(f'Cloud metadata endpoint is blocked: {host}.')

    allowlist = {h.strip().lower() for h in allowed_internal_hosts if h and h.strip()}
    explicitly_allowed = host in allowlist

    # Direct IP literal check
    try:
        ipaddress.ip_address(host)
        is_literal_ip = True
    except ValueError:
        is_literal_ip = False

    if is_literal_ip:
        _check_address(host, explicitly_allowed)
        return url.strip()

    resolve_fn = resolver or socket.getaddrinfo
    try:
        infos = resolve_fn(host, parsed.port or (443 if parsed.scheme == 'https' else 80), type=socket.SOCK_STREAM)
    except OSError as exc:
        raise SSRFViolationError(f'Failed to resolve MCP host: {host}.') from exc

    ips = {info[4][0] for info in infos if info and len(info) >= 5 and info[4]}
    if not ips:
        raise SSRFViolationError(f'No IP addresses resolved for MCP host: {host}.')
    for ip_str in ips:
        _check_address(ip_str, explicitly_allowed)
    return url.strip()


def validate_redirect_target(
    original_url: str,
    redirect_url: str,
    *,
    allowed_internal_hosts: tuple[str, ...] | list[str] = (),
    require_https: bool = True,
    resolver=None,
) -> str:
    """Reject cross-origin or restricted redirects on remote MCP HTTP/SSE calls."""
    orig = urlparse(original_url)
    target = urlparse(redirect_url)
    if (orig.scheme, orig.hostname, orig.port) != (target.scheme, target.hostname, target.port):
        raise SSRFViolationError('Cross-origin redirects are prohibited for remote MCP endpoints.')
    return validate_remote_mcp_url(
        redirect_url,
        allowed_internal_hosts=allowed_internal_hosts,
        require_https=require_https,
        resolver=resolver,
    )
