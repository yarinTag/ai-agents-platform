"""Bounded JSON and constrained JUnit XML adapters (R2)."""
from xml.etree import ElementTree as ET

from .base import parse_strict_json


def json_report(text: str) -> dict[str, str]:
    data = parse_strict_json(text)
    if set(data) != {'assertions'} or not isinstance(data['assertions'], dict):
        raise ValueError('Invalid report')
    if any(type(value) is not bool for value in data['assertions'].values()):
        raise ValueError('Boolean observations required')
    return {key: 'PASS' if value else 'FAIL' for key, value in data['assertions'].items()}


def junit_report(text: str) -> dict[str, str]:
    # Constrained pytest subset. Reject DTDs and entity declarations before parsing.
    if '<!' in text or '\x00' in text:
        raise ValueError('Unsupported XML declaration')
    root = ET.fromstring(text)
    suites = [root] if root.tag == 'testsuite' else list(root)
    if root.tag not in {'testsuite', 'testsuites'} or not suites:
        raise ValueError('Expected JUnit suites')
    observations: dict[str, str] = {}
    totals = dict(tests=0, errors=0, failures=0, skipped=0)
    for suite in suites:
        if suite.tag != 'testsuite':
            raise ValueError('Unexpected suite element')
        counts = dict(tests=0, errors=0, failures=0, skipped=0)
        for test in suite:
            if test.tag in {'system-out', 'system-err'} and not len(test):
                continue
            name = test.get('name')
            if (test.tag != 'testcase' or not name or name in observations
                    or set(test.attrib) - {'name', 'classname', 'time', 'file', 'line'}):
                raise ValueError('Invalid or ambiguous testcase')
            status = 'PASS'
            for child in test:
                if child.tag in {'system-out', 'system-err'} and not len(child):
                    continue
                if status != 'PASS' or child.tag not in {'failure', 'error', 'skipped'}:
                    raise ValueError('Unexpected testcase evidence')
                status = {'failure': 'FAIL', 'error': 'ERROR', 'skipped': 'SKIPPED'}[child.tag]
                counts[{'failure': 'failures', 'error': 'errors', 'skipped': 'skipped'}[child.tag]] += 1
            counts['tests'] += 1
            observations[name] = status
        if any(key in suite.attrib and suite.get(key) != str(value) for key, value in counts.items()):
            raise ValueError('Contradictory suite counts')
        for key, value in counts.items():
            totals[key] += value
    if any(key in root.attrib and root.get(key) != str(value) for key, value in totals.items()):
        raise ValueError('Contradictory aggregate counts')
    return observations
