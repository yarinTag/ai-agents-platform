"""Disposable Kata bootstrap and one-connection relay. Never used by a deployed Runner."""
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from threading import Thread
import time
from urllib.parse import urlsplit

from runner.input_delivery_http import RunnerWorkloadInputClient
from runner.kubernetes_protocol import ClusterConnection
from runner.models import RunnerPlan
from runner.workload_input_identity import WorkloadInputProof


INPUT = Path('/tmp/runner-fixture-input')


def engine():
    while not INPUT.exists():
        time.sleep(0.1)
    payload = INPUT.read_bytes()
    memory = next(line.split()[1] for line in Path('/proc/meminfo').read_text().splitlines()
                  if line.startswith('MemTotal:'))
    print(json.dumps({'input_sha256': hashlib.sha256(payload).hexdigest(),
                      'boot': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                      'uid': os.getuid(), 'started_at': int(time.time()), 'guest_cpus': os.cpu_count(),
                      'guest_memory_kib': int(memory)}), flush=True)
    while True:
        time.sleep(1)


def forward_to_socket(source, destination):
    try:
        while chunk := os.read(source.fileno(), 65536):
            destination.sendall(chunk)
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    finally:
        try:
            destination.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def bootstrap():
    config = json.loads(sys.stdin.buffer.readline(131072))
    plan = RunnerPlan.model_validate(config['plan'])
    proof = WorkloadInputProof.model_validate(config['proof'])
    with tempfile.TemporaryDirectory(dir='/tmp') as directory, socket.socket() as listener:
        cert = Path(directory) / 'client.pem'
        key = Path(directory) / 'key.pem'
        cert.write_text(config['certificate'], encoding='ascii')
        key.write_text(config['key'], encoding='ascii')
        key.chmod(0o600)
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        port = listener.getsockname()[1]

        def tunnel():
            with listener.accept()[0] as downstream:
                Thread(target=forward_to_socket, args=(sys.stdin.buffer, downstream), daemon=True).start()
                while chunk := downstream.recv(65536):
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.buffer.flush()

        relay = Thread(target=tunnel, daemon=True)
        relay.start()
        client = RunnerWorkloadInputClient(
            ClusterConnection(server=f'https://127.0.0.1:{port}', ca_pem=config['ca_pem'],
                              io_timeout_seconds=10, response_budget_seconds=30),
            proof.claim.receiver_id, str(cert), str(key))
        payload = client.fetch(plan, proof.claim.installation_id, proof)
        # PID 1 is the fixture engine. It consumes the actual validated bytes
        # through the workload's private, memory-backed scratch directory.
        staging = INPUT.with_suffix('.staging')
        with staging.open('xb') as stream:
            os.chmod(staging, 0o600)
            stream.write(payload)
        staging.replace(INPUT)


def fetch_inside_guest(context, namespace, pod, plan, proof, connection, certificate):
    """Bridge TLS records over the disposable cluster's existing exec channel."""
    authority = urlsplit(connection.server)
    assert authority.hostname == '127.0.0.1' and authority.port is not None
    config = {
        'plan': plan.model_dump(), 'proof': proof.model_dump(), 'ca_pem': connection.ca_pem,
        'certificate': Path(certificate[0]).read_text(encoding='ascii'),
        'key': Path(certificate[1]).read_text(encoding='ascii'),
    }
    process = subprocess.Popen(
        ['kubectl', '--context', context, '-n', namespace, 'exec', '-i', pod, '-c', 'agent',
         '--', 'python', '-B', '/app/kata_workload_client.py', 'bootstrap'],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        with socket.create_connection((authority.hostname, authority.port), timeout=35) as upstream:
            process.stdin.write(json.dumps(config).encode() + b'\n')
            process.stdin.flush()
            sender = Thread(target=forward_to_socket, args=(process.stdout, upstream), daemon=True)
            sender.start()
            while chunk := upstream.recv(65536):
                try:
                    process.stdin.write(chunk)
                    process.stdin.flush()
                except BrokenPipeError:
                    break
            process.stdin.close()
            assert process.wait(timeout=15) == 0, process.stderr.read().decode(errors='replace')[-1500:]
            sender.join(3)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        for stream in (process.stdin, process.stdout, process.stderr):
            stream.close()


if __name__ == '__main__':
    if sys.argv[1:] == ['engine']:
        engine()
    elif sys.argv[1:] == ['bootstrap']:
        bootstrap()
    else:
        raise SystemExit('Invalid fixture operation.')
