"""Common pilot broker transport policy for startup and actual AMQP connections."""
import os
from pathlib import Path
import ssl
from urllib.parse import urlsplit


def broker_tls(raw):
    url = urlsplit(raw)
    expected = os.environ.get('PLATFORM_RABBITMQ_HOST')
    if (not expected or url.scheme != 'amqps' or url.hostname != expected
            or url.port not in (None, 5671) or url.query or url.fragment
            or not url.username or not url.password or url.username == 'guest'
            or any(ord(ch) <= 32 for ch in raw) or '\\' in raw):
        raise ValueError('Private authenticated AMQPS endpoint required.')
    ca = Path(os.environ['PLATFORM_CUSTOM_CA_BUNDLE'])
    if not ca.is_absolute() or not 0 < ca.stat().st_size <= 196608 or b'PRIVATE KEY' in ca.read_bytes():
        raise ValueError('Invalid broker CA bundle.')
    ctx = ssl.create_default_context(cafile=str(ca))
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx
