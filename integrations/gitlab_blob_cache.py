"""Process-private immutable Git blobs. Never cache authorization, refs, trees or failures."""
from collections import OrderedDict
import hmac
import json
import secrets
from threading import Lock
import time

from .gitlab_snapshot_contracts import decode_blob


class BlobCache:
    def __init__(self, *, capacity=32*1024*1024, entries=2048, lifetime=300):
        self._lock = Lock()
        self._secret = secrets.token_bytes(32)
        self._items = OrderedDict()
        self._used = 0
        self._capacity, self._entries, self._lifetime = capacity,entries,lifetime

    def namespace(self, organization, connector, project, origin, ca, token):
        # A credential rotation also partitions the cache. Do not retain the token.
        data = json.dumps([organization,connector,project,origin,ca,token],separators=(',',':')).encode()
        return hmac.digest(self._secret,data,'sha256')

    def lookup(self, namespace, node):
        key = namespace,node.oid
        with self._lock:
            record = self._items.get(key)
            if record is None:
                return None
            expires,content = record
            if time.monotonic()>=expires:
                self._used -= len(content)
                del self._items[key]
                return None
            self._items.move_to_end(key)
        # Paths and modes always come from the freshly authorized tree.
        return decode_blob(content,node)

    def remember(self, namespace, node, content):
        value = decode_blob(content,node)
        if len(content)>self._capacity:
            return value
        key = namespace,node.oid
        with self._lock:
            prior = self._items.pop(key,None)
            if prior:
                self._used -= len(prior[1])
            self._items[key] = (time.monotonic()+self._lifetime,content)
            self._used += len(content)
            while self._used>self._capacity or len(self._items)>self._entries:
                _,(_,removed) = self._items.popitem(last=False)
                self._used -= len(removed)
        return value


cache = BlobCache()
