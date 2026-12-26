"""Read-back of the exact capsule for an independently attested Start workload."""
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .input_receiver import RunnerInputReceiver
from .workload_input_identity import WorkloadInputDenied, verify_workload


class RunnerWorkloadInputBroker:
    def __init__(self, receiver, attester_key, resolve_workload, observe_workload):
        if (not isinstance(receiver, RunnerInputReceiver) or not isinstance(attester_key, Ed25519PublicKey)
                or not callable(resolve_workload) or not callable(observe_workload)):
            raise TypeError('A private receiver, trusted attester and current workload observers are required.')
        if attester_key.public_bytes_raw() == receiver._sign.public_key().public_bytes_raw():
            raise ValueError('Workload attestation and receiver read-back must have separate signing keys.')
        self._receiver, self._attester_key = receiver, attester_key
        self._resolve_workload, self._observe_workload = resolve_workload, observe_workload

    def read(self, peer, proof):
        receiver = self._receiver
        claim = verify_workload(proof, self._attester_key, peer, receiver.receiver_id, now=int(time.time()))
        plan, resources, delivery = self._resolve_workload(claim)
        if self._observe_workload(plan, resources, claim) is not True:
            raise WorkloadInputDenied('WORKLOAD_INPUT_CLUSTER_OBSERVATION_DENIED')
        body, inventory = receiver._read_completed(plan, delivery)
        if self._observe_workload(plan, resources, claim) is not True:
            raise WorkloadInputDenied('WORKLOAD_INPUT_CLUSTER_OBSERVATION_DENIED')
        if self._resolve_workload(claim, inventory) != (plan, resources, delivery):
            raise WorkloadInputDenied('WORKLOAD_INPUT_AUTHORITY_CHANGED')
        verify_workload(proof, self._attester_key, peer, receiver.receiver_id, now=int(time.time()))
        return body
