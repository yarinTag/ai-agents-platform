"""One concrete cluster create with durable dispatch and result settlement."""
from storage.runner_cluster_receipts import PostgresClusterCreateReceipts
from storage.runner_postgres import RunnerConflict
from .kubernetes_protocol import ClusterTransportError
from .kubernetes_transport import KubernetesTransport


class ClusterCreateReceiptPending(RuntimeError):
    """Private reconciliation evidence for a create whose outcome was not settled."""
    def __init__(self, kind, request_sha256, resource=None):
        super().__init__('CLUSTER_CREATE_RECEIPT_PENDING')
        self.kind, self.request_sha256, self.resource = kind, request_sha256, resource


def submit_cluster_create(authority, connection, token_provider, kind, namespace, *, pending=ClusterCreateReceiptPending):
    receipts = PostgresClusterCreateReceipts(authority)
    committed_request = resource = None

    def authorize(plan_sha256, action, actual_kind, request_sha256, namespace_uid, **binding):
        nonlocal committed_request
        if action != 'create' or actual_kind != kind:
            return False
        permitted = authority(plan_sha256, action, actual_kind, request_sha256, namespace_uid, **binding)
        if permitted is True:
            committed_request = request_sha256
        return permitted

    def settle_failure(error):
        if committed_request is not None:
            try:
                receipts.fail(committed_request, kind, error)
            except Exception:
                raise pending(kind, committed_request, error.resource) from None

    try:
        with KubernetesTransport(authority.plan, connection, token_provider, authorize) as transport:
            resource = transport.create(kind, namespace_receipt=namespace)
    except ClusterTransportError as error:
        settle_failure(error)
        raise
    except BaseException as error:
        failure = ClusterTransportError('CLUSTER_CREATE_INTERRUPTED', 'UNKNOWN', resource=resource)
        settle_failure(failure)
        if not isinstance(error, Exception):
            raise
        raise failure from None

    if committed_request is None:
        raise RunnerConflict('Transport returned without durable dispatch permission.')
    try:
        receipts.acknowledge(committed_request, resource)
    except Exception:
        raise pending(kind, committed_request, resource) from None
    return resource
