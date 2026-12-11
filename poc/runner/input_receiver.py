"""Private destination-side opaque delivery. No route is registered by default."""
import os
import stat
import time
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESSIV

from storage.artifact_blobs import LocalArtifactBlobs
from .input_delivery import CompletedInputDelivery, InputDeliveryBinding, InputDeliveryError, check_delivery, sign_readback, verify_readback
from .input_payload import MAX_INPUT_BYTES, canonical
from .models import validate_plan
from .readiness import sign_input_observation

CAPSULE_OVERHEAD = 16


class InputCapsuleBlobs(LocalArtifactBlobs):
    """Dedicated receiver store; object names are derived from encrypted bytes."""

    MAX_BYTES = MAX_INPUT_BYTES + CAPSULE_OVERHEAD

    def __init__(self, root):
        root = Path(root)
        if not root.is_absolute() or root.resolve(strict=True) != root or not root.is_dir():
            raise InputDeliveryError('INPUT_DELIVERY_STORAGE_ROOT_DENIED')
        info = root.stat()
        if os.name == 'posix' and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077):
            raise InputDeliveryError('INPUT_DELIVERY_STORAGE_ROOT_DENIED')
        super().__init__(root)


class RunnerInputReceiver:
    """The resolver validates the peer and exact current durable delivery claim."""

    def __init__(self, receiver_id, blobs, encryption_key, signing_key, resolve_plan):
        if (not isinstance(blobs, InputCapsuleBlobs) or type(encryption_key) is not bytes
                or len(encryption_key) != 64 or not isinstance(signing_key, Ed25519PrivateKey)
                or not callable(resolve_plan)):
            raise TypeError('Explicit destination storage, keys and current peer authority required.')
        self.receiver_id = receiver_id
        self._blobs, self._cipher, self._sign = blobs, AESSIV(encryption_key), signing_key
        self._resolve_plan = resolve_plan

    def authorize(self, peer, binding, inventory=None):
        binding = InputDeliveryBinding.model_validate(binding.model_dump())
        if binding.receiver_id != self.receiver_id or int(time.time()) >= binding.deadline_at:
            raise InputDeliveryError('INPUT_DELIVERY_DESTINATION_DENIED')
        plan = validate_plan(self._resolve_plan(peer, binding, inventory))
        if (binding.plan_sha256 != plan.fingerprint() or binding.input_sha256 != plan.input_sha256
                or binding.organization_id != plan.attempt.organization_id or binding.attempt_id != plan.attempt.attempt_id
                or binding.deadline_at != plan.deadline_at):
            raise InputDeliveryError('INPUT_DELIVERY_PLAN_MISMATCH')
        return plan

    def receive(self, peer, binding, payload):
        binding = InputDeliveryBinding.model_validate(binding.model_dump())
        plan = self.authorize(peer, binding)
        inventory = check_delivery(binding, plan, payload)
        self.authorize(peer, binding, inventory)
        aad = [b'platform-runner-input-capsule/v1', canonical(binding.model_dump())]
        encrypted = self._cipher.encrypt(payload, aad)
        try:
            locator = self._blobs.put(binding.organization_id, encrypted)
        except (InvalidTag, ValueError, OSError, AttributeError):
            raise InputDeliveryError('INPUT_DELIVERY_STORAGE_UNCONFIRMED') from None
        restored = self._read_capsule(binding, locator, aad)
        inventory = check_delivery(binding, plan, restored)
        self.authorize(peer, binding, inventory)
        now = int(time.time())
        if now >= binding.deadline_at:
            raise InputDeliveryError('INPUT_DELIVERY_DESTINATION_DENIED')
        return sign_readback(binding, locator, now, self._sign)

    def _read_capsule(self, binding, locator, aad):
        try:
            readback = self._blobs.read(binding.organization_id, locator, binding.size + CAPSULE_OVERHEAD)
            return self._cipher.decrypt(readback, aad)
        except (InvalidTag, ValueError, OSError, AttributeError):
            raise InputDeliveryError('INPUT_DELIVERY_STORAGE_UNCONFIRMED') from None

    def _read_completed(self, plan, delivery):
        """Internal capsule access after the broker verifies the current workload."""
        delivery = CompletedInputDelivery.model_validate(delivery.model_dump())
        binding = delivery.binding
        if binding.receiver_id != self.receiver_id:
            raise InputDeliveryError('INPUT_DELIVERY_DESTINATION_DENIED')
        verify_readback(binding, delivery.readback, self._sign.public_key(),
                        now=int(time.time()), not_before=delivery.dispatched_at)
        aad = [b'platform-runner-input-capsule/v1', canonical(binding.model_dump())]
        body = self._read_capsule(binding, delivery.readback.capsule_sha256, aad)
        return body, check_delivery(binding, plan, body)

    def observe_ready_input(self, peer, binding, challenge, resolve):
        """Read a settled capsule for a Preparing observer and return signed metadata."""
        plan, delivery = resolve(peer, binding)
        if delivery.binding != binding:
            raise InputDeliveryError('READY_INPUT_OBSERVATION_MISMATCH')
        _, inventory = self._read_completed(plan, delivery)
        if resolve(peer, binding, inventory) != (plan, delivery):
            raise InputDeliveryError('READY_INPUT_OBSERVATION_MISMATCH')
        now = int(time.time())
        if now >= binding.deadline_at:
            raise InputDeliveryError('INPUT_DELIVERY_DESTINATION_DENIED')
        return sign_input_observation(delivery, challenge, now, self._sign)
