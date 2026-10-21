import { test, describe } from 'node:test';
import assert from 'node:assert';
import {
  extractLinks,
  getLinkHostname,
  getLinkPurpose,
  sanitizeExternalUrl,
  splitUrlSuffix,
} from '../lib/linkify.ts';

describe('linkify safety and labelling', () => {
  test('accepts only absolute http(s) destinations', () => {
    assert.strictEqual(sanitizeExternalUrl('https://example.com/redeem'), 'https://example.com/redeem');
    assert.strictEqual(sanitizeExternalUrl('http://example.com/setup?x=1'), 'http://example.com/setup?x=1');
    assert.strictEqual(sanitizeExternalUrl('www.example.com'), 'https://www.example.com/');
    assert.strictEqual(sanitizeExternalUrl('  https://example.com/a  '), 'https://example.com/a');
  });

  test('rejects executable, local and relative destinations', () => {
    for (const unsafe of [
      'javascript:alert(1)',
      'JavaScript:alert(1)',
      'data:text/html,<script>alert(1)</script>',
      'file:///etc/passwd',
      '//example.com/path',
      '/relative/path',
      'ftp://example.com/file',
      'not a url',
      '',
    ]) {
      assert.strictEqual(sanitizeExternalUrl(unsafe), null, `Expected rejection for: ${unsafe}`);
    }
  });

  test('splits trailing punctuation without damaging query strings', () => {
    assert.deepStrictEqual(splitUrlSuffix('https://example.com/a).'), {
      url: 'https://example.com/a',
      suffix: ').',
    });
    assert.deepStrictEqual(splitUrlSuffix('https://example.com/a?b=1'), {
      url: 'https://example.com/a?b=1',
      suffix: '',
    });
  });

  test('extracts unique safe links from prose', () => {
    const text =
      'Redeem at https://example.com/redeem, then read www.example.com/setup. Docs: https://example.com/redeem';
    assert.deepStrictEqual(extractLinks(text), [
      'https://example.com/redeem',
      'https://www.example.com/setup',
    ]);
  });

  test('classifies purpose from verified path, not query text', () => {
    assert.strictEqual(getLinkPurpose('https://example.com/redeem'), 'redeem');
    assert.strictEqual(getLinkPurpose('https://example.com/setup/guide'), 'setup');
    assert.strictEqual(getLinkPurpose('https://example.com/product?note=redeem'), 'link');
    assert.strictEqual(getLinkPurpose('javascript:alert(1)'), 'link');
  });

  test('returns a readable hostname for safe links', () => {
    assert.strictEqual(getLinkHostname('https://www.example.com/path'), 'example.com');
    assert.strictEqual(getLinkHostname('javascript:alert(1)'), 'javascript:alert(1)');
  });
});
