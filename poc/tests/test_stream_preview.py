"""Live text may persist only through the bounded diagnostic projection."""
from runtime.sandbox_tools import SandboxTools
from runtime.stream_preview import StreamTextPreview


def test_preview_waits_for_a_complete_line_before_redacting_split_credentials(monkeypatch):
    monkeypatch.setenv('PLATFORM_TEST_TOKEN', 'injected-fixture-value')
    sandbox = SandboxTools('repo_sbx_000000000000000000000000', {})
    events = []
    preview = StreamTextPreview(sandbox, 1, events.append)
    preview.accept('File checked, bearer injected-')
    assert events == []
    preview.accept('fixture-value\n')
    assert events[0]['text'] == 'File checked, Bearer [REDACTED]\n'
    assert events[0]['complete'] is False
    preview.finish('Done. Token: injected-fixture-value')
    assert events[1]['complete'] is True
    assert events[1]['preview_id'] == events[0]['preview_id']
    assert 'injected-fixture-value' not in str(events)


def test_multiline_secret_disables_partial_preview(monkeypatch):
    monkeypatch.setenv('PLATFORM_TEST_SECRET', 'line one secret\nline two secret')
    sandbox = SandboxTools('repo_sbx_000000000000000000000000', {})
    events = []
    preview = StreamTextPreview(sandbox, 2, events.append)
    preview.accept('Hello\nline one secret\n')
    assert events == []
    preview.finish('Hello\nline one secret\nline two secret')
    assert events[0]['text'] == 'Hello\n[REDACTED]'
