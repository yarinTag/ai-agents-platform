import assert from 'node:assert/strict';
import test from 'node:test';
import { requestTarget } from './isolatedBrowserContext.cjs';

const app = 'http://127.0.0.1:4183';

test('production and development API calls reach the isolated backend', () => {
  for (const origin of [app, 'http://localhost:8000']) {
    for (const path of ['/api/v1/auth/me', '/api/v1/events/stream?after_sequence=7',
      '/api/v1/workflows/executions?limit=1']) {
      assert.equal(requestTarget(new URL(origin + path), app), 'api');
    }
  }
});

test('navigation and static assets stay on the preview server', () => {
  for (const path of ['/workflows?tab=executions', '/assets/app.js', '/agents', '/api/v10/example']) {
    assert.equal(requestTarget(new URL(app + path), app), 'dashboard');
  }
});

test('foreign API origins and non-API localhost requests remain blocked', () => {
  for (const url of ['https://other.invalid/api/v1/auth/me', 'http://127.0.0.1:8000/api/v1/auth/me',
    'http://localhost:8000/fixture-provider', 'http://localhost:8000/api/v10/auth/me']) {
    assert.equal(requestTarget(new URL(url), app), 'blocked');
  }
});
