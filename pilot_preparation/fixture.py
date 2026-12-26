"""Deterministic disposable-repository input and host-declared verification."""
import hashlib
import json

BROKEN_CALCULATOR = 'def add(left, right):\n    return left - right\n'
FIXED_CALCULATOR = 'def add(left, right):\n    return left + right\n'
FIXTURE = {
    'pilot_calculator.py': BROKEN_CALCULATOR,
    'test_pilot.py': (
        'import unittest\nfrom pilot_calculator import add\n\n'
        'class AdditionTest(unittest.TestCase):\n'
        '    def test_addition(self):\n'
        '        for left, right, expected in ((2, 3, 5), (-4, 6, 2), (0, 7, 7)):\n'
        '            with self.subTest(left=left, right=right):\n'
        '                self.assertEqual(add(left, right), expected)\n\n'
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    'AGENTS.md': (
        '# Disposable shared-workspace pilot\n\n'
        'Change only pilot_calculator.py to the exact requested addition implementation.\n'
        'Do not change tests, instructions or README, or add files.\n'
        'The platform runs independent verification and controls publication.\n'
    ),
    'README.md': (
        '# Disposable pilot fixture\n\n'
        'This repository intentionally starts with incorrect addition.\n'
        'Use only for the authorized shared-workspace acceptance pilot.\n'
        'Baseline: python3 -B -m unittest -v test_pilot (expected failure).\n'
    ),
}


def sha256(content):
    return hashlib.sha256(content.encode('utf-8')).hexdigest()


def fixture_manifest():
    return {path: {'sha256': sha256(content), 'bytes': len(content.encode('utf-8')), 'mode': '100644'}
            for path, content in sorted(FIXTURE.items())}


def verification_command():
    """Inline code is bound to the saved workflow, not taken from repository scripts."""
    expected = {path: sha256(FIXED_CALCULATOR if path == 'pilot_calculator.py' else content)
                for path, content in sorted(FIXTURE.items())}
    code = (
        'from pathlib import Path\nimport hashlib,runpy,stat\n'
        f'expected={json.dumps(expected, sort_keys=True)}\n'
        'root=Path(".")\n'
        'paths=list(root.rglob("*"))\n'
        'if any(p.is_symlink() or not (p.is_file() or p.is_dir()) for p in paths):\n'
        '    raise SystemExit("PILOT_FILE_TYPE_MISMATCH")\n'
        'actual={p.as_posix() for p in paths if p.is_file()}\n'
        'if actual != set(expected): raise SystemExit("PILOT_INVENTORY_MISMATCH")\n'
        'for name,digest in expected.items():\n'
        '    if Path(name).stat().st_mode & 0o111: raise SystemExit("PILOT_MODE_MISMATCH")\n'
        '    if hashlib.sha256(Path(name).read_bytes()).hexdigest()!=digest:\n'
        '        raise SystemExit("PILOT_CONTENT_MISMATCH")\n'
        'runpy.run_path("test_pilot.py",run_name="__main__")\n'
    )
    return ['python3', '-B', '-c', code]
