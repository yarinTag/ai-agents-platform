"""Standalone sandbox wrapper executed inside the repository container."""
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

OUTPUT_BYTES = 24_000


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate JSON field.')
    return result


def invalid_constant(value):
    raise ValueError('Non-finite JSON number.')


def read_output(path):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError('Script output must be a regular file.')
        raw = stream.read(OUTPUT_BYTES + 1)
    if len(raw) > OUTPUT_BYTES:
        raise ValueError('Script output is too large.')
    result = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object, parse_constant=invalid_constant)
    if not isinstance(result, dict):
        raise ValueError('Script output must be a JSON object.')
    return result


def prepare_script_dependencies(config, repository, kind):
    verify_lock(repository, *config['dependency_lock'])
    with ArchivePrefetch(sys.stdin.buffer) as source:
        try:
            hit = restore(source, dependency_directory(kind))
        except (OSError, RuntimeError, ValueError, tarfile.TarError):
            hit = False
    verify_lock(repository, *config['dependency_lock'])
    return hit


def run_script(config):
    repository = config.get('repository', 'repo')
    if not re.fullmatch(r'[a-z][a-z0-9_-]{0,47}', repository):
        raise ValueError('Unknown script repository.')
    attempt = config.get('attempt', 1)
    if type(attempt) is not int or not 1 <= attempt <= 4:
        raise ValueError('Invalid script attempt.')
    dependency_cache = config.get('dependency_cache')
    if dependency_cache:
        kind = dependency_cache['kind']
        hit = prepare_script_dependencies(config, repository, kind)
    root = Path('/workspace') / repository
    path = root / config['path']
    resolved = path.resolve(strict=True)
    if resolved != path or not resolved.is_relative_to(root) or not resolved.is_file():
        raise ValueError('Script must be a regular file without symbolic links in the repository.')
    commands = {'bash': ['bash', '--noprofile', '--norc'], 'python': [sys.executable, '-I', '-B']}
    with tempfile.TemporaryDirectory(prefix='workflow-output-', dir='/tmp') as directory:
        output = Path(directory) / 'result.json'
        env = {'PATH': os.defpath, 'HOME': '/tmp', 'LANG': 'C.UTF-8', 'PLATFORM_OUTPUT_FILE': str(output),
               'PLATFORM_STEP_ATTEMPT': str(attempt)}
        if dependency_cache:
            env['PLATFORM_DEPENDENCIES_DIR'] = str(ROOT / DIRECTORIES[kind])
            env['PLATFORM_DEPENDENCY_CACHE_HIT'] = '1' if hit else '0'
            if kind == 'npm':
                env['NODE_PATH'] = env['PLATFORM_DEPENDENCIES_DIR']
        completed = subprocess.run([*commands[config['interpreter']], str(path), *config['args']],
                                   cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, env=env, check=False)
        result = {'exit_code': completed.returncode, 'data': read_output(output)}
        if dependency_cache:
            print('hit' if hit else 'miss')
        return result


if __name__ == '__main__':
    try:
        print(json.dumps(run_script(json.loads(sys.argv[1])), allow_nan=False, ensure_ascii=True))
    except Exception:
        sys.exit('Script failed to produce a valid bounded JSON result.')
