"""Exercise actual pytest XML and the bounded regression evidence readers."""
import os
import subprocess
import sys
import pytest

from regression.definitions import Case, Gate, Suite
from regression.results import normalize, MAX_BYTES
from regression.quality_gates import evaluate, Performance

CASE = Case(key='test', adapter='json', assertions=['ok'], tags=['security'])
PASS = b'{"assertions":{"ok":true}}'
FAIL = b'{"assertions":{"ok":false}}'


def read(raw, code=0, clean=True):
    return normalize(CASE, raw, exit_code=code, cleanup_confirmed=clean)


@pytest.mark.parametrize('raw', [b'', b'{}', b'\xff', pytest.param(b' ' * (MAX_BYTES + 1), id='oversized'),
    b'{"assertions":{"ok":1}}', b'{"assertions":{"ok":false,"ok":true}}',
    b'{"assertions":{"other":true}}', b'{"assertions":{"ok":true,"extra":true}}'])
def test_invalid_reports(raw):
    assert read(raw).verdict == 'ERROR'


@pytest.mark.parametrize('raw', [
    b'<!DOCTYPE testsuite><testsuite/>', b'<testsuite>', b'<testsuite tests="2"><testcase name="ok"/></testsuite>',
    b'<testsuite><testcase name="ok"><unexpected/></testcase></testsuite>',
    b'<testsuites failures="1"><testsuite><testcase name="ok"/></testsuite></testsuites>',
    b'<testsuite><testcase name="ok" status="failed"/></testsuite>',
    b'<testsuite><testcase name="ok"/><testcase name="ok"/></testsuite>'])
def test_invalid_xml(raw):
    case = Case(key='test', adapter='junit', assertions=['ok'])
    assert normalize(case, raw, exit_code=0, cleanup_confirmed=True).verdict == 'ERROR'


@pytest.mark.parametrize('statement,expected,code', [
    ('assert True', 'PASS', 0), ('assert False', 'FAIL', 1), ('pytest.skip()', 'SKIPPED', 0)])
def test_pytest_junit(tmp_path, statement, expected, code):
    test = tmp_path / 'test_fixture.py'
    test.write_text(f'import pytest\ndef test_check():\n    {statement}\n', encoding='utf-8')
    report = tmp_path / 'pytest.xml'
    process = subprocess.run([sys.executable, '-I', '-m', 'pytest', '--noconftest', '-q',
                              '--junitxml', str(report), str(test)], cwd=tmp_path, timeout=30,
                             env={**os.environ, 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1', 'PYTEST_ADDOPTS': ''})
    assert process.returncode == code
    case = Case(key='sample', adapter='junit', assertions=['test_check'])
    result = normalize(case, report.read_bytes(), exit_code=process.returncode, cleanup_confirmed=True)
    assert result.verdict == expected


def gate(attempts, **kwargs):
    suite = Suite(name='Smoke', workflow_id='wf', workflow_revision=1, cases=[CASE],
                  gate=Gate(maximum_flakes=1, minimum_pass_rate=0.5,
                            maximum_p95_increase=0.1 if kwargs else None))
    return evaluate(suite, {'test': attempts}, plan_sha256='a' * 64, **kwargs)


def test_process_failure_and_recovery():
    assert gate([read(PASS)])['verdict'] == 'PASS'
    assert gate([])['verdict'] == 'INCONCLUSIVE'
    for code in (None, True, -1, 1):
        assert gate([read(PASS, code)])['verdict'] == 'INCONCLUSIVE'
    assert gate([read(PASS, clean=False), read(PASS)])['verdict'] == 'BLOCKED'
    retried = gate([read(FAIL, 1), read(PASS)])
    assert retried['verdict'] == 'FAIL'
    assert retried['flakes'] == 1 and retried['first_pass_rate'] == 0 and retried['pass_rate'] == 1


def test_performance():
    base = Performance('b' * 64, (100,) * 20)
    def compare(sample):
        return gate([read(PASS)], baseline=base, candidate=sample)
    assert compare(None)['verdict'] == 'INCONCLUSIVE'
    assert compare(Performance('c' * 64, (100,) * 20))['verdict'] == 'INCONCLUSIVE'
    assert compare(Performance('b' * 64, (100,) * 19))['verdict'] == 'INCONCLUSIVE'
    assert compare(Performance('b' * 64, (110,) * 20))['verdict'] == 'PASS'
    assert compare(Performance('b' * 64, (111,) * 20))['verdict'] == 'FAIL'
    assert compare(base) == compare(base)
