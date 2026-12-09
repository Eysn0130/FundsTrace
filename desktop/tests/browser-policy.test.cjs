'use strict';
// Built-in browser request rules (synthetic addresses only).
const test = require('node:test');
const assert = require('node:assert/strict');
const { publicAddress, publicWebUrl, classifyRequest, foreignFrame, resolvableHost } = require('../host-policy.cjs');

const origin = 'http://127.0.0.1:41000';
const confirmed = site => site === 'https://web.example.com';

test('only public internet addresses count as public', () => {
  for (const address of ['8.8.8.8', '2606:4700::1111']) assert.equal(publicAddress(address), true, address);
  for (const address of ['127.0.0.1', '10.1.2.3', '172.16.0.1', '192.168.1.1', '169.254.1.1', '100.64.0.1', '0.0.0.0',
    '::1', '::', 'fe80::1', 'fd00::1', '::ffff:127.0.0.1', '::ffff:10.0.0.1', '224.0.0.1', '::7f00:1', '64:ff9b::a00:1', '2002:7f00:1::1', 'fec0::1']) assert.equal(publicAddress(address), false, address);
});

test('the browser opens only public http(s) addresses without credentials', () => {
  for (const url of ['https://web.example.com/a', 'http://web.example.com/', 'https://8.8.8.8/']) assert.equal(publicWebUrl(url), true, url);
  for (const url of ['http://localhost:8080/', 'http://localhost.:18764/', 'http://app.localhost./', 'http://nas.local./', 'http://printer./', 'http://app.localhost/', 'http://printer/', 'http://127.0.0.1:41000/', 'http://2130706433/',
    'http://0x7f000001/', 'http://[::1]/', 'http://10.0.0.5/', 'https://user:pw@web.example.com/', 'file:///etc/hosts',
    'ftp://web.example.com/', 'http://nas.local/', 'https://web.example.com/' + 'x'.repeat(2100)]) assert.equal(publicWebUrl(url), false, url);
});

test('the app keeps its own requests and headers; pages never reach the app', () => {
  assert.deepEqual(classifyRequest({ url: origin + '/api/cases', origin }), { allow: true, headers: true });
  assert.deepEqual(classifyRequest({ url: origin + '/api/cases', origin, initiatorOrigin: origin }), { allow: true, headers: true });
  for (const initiatorOrigin of ['https://web.example.com', 'null']) {
    assert.deepEqual(classifyRequest({ url: origin + '/api/cases', origin, initiatorOrigin, network: true }), { allow: false, headers: false }, initiatorOrigin);
  }
  // An outside redirect back to the app (same request id) is refused even though the app started the navigation.
  assert.deepEqual(classifyRequest({ url: origin + '/', origin, initiatorOrigin: origin, tainted: true }), { allow: false, headers: false });
});

test('with the network switch off nothing outside is reached, whoever asks', () => {
  for (const [initiatorOrigin, resourceType] of [[origin, 'subFrame'], [origin, 'image'], ['https://web.example.com', 'xhr'], ['null', 'image']]) {
    assert.deepEqual(classifyRequest({ url: 'https://web.example.com/x', origin, initiatorOrigin, resourceType, network: false, confirmed }),
      { allow: false, headers: false });
  }
});

test('with the network on: confirmed browser pages and their own requests, never app images or opaque frames', () => {
  const on = { origin, network: true, confirmed };
  assert.deepEqual(classifyRequest({ ...on, url: 'https://web.example.com/', initiatorOrigin: origin, resourceType: 'subFrame' }), { allow: true, headers: false });
  assert.equal(classifyRequest({ ...on, url: 'https://other.example.com/', initiatorOrigin: origin, resourceType: 'subFrame' }).allow, false, 'unconfirmed host');
  assert.equal(classifyRequest({ ...on, url: 'http://web.example.com/', initiatorOrigin: origin, resourceType: 'subFrame' }).allow, false, 'https confirmed does not cover http');
  // The app window's own document is never an outside page, whoever starts it.
  for (const initiatorOrigin of [origin, 'https://web.example.com']) {
    assert.equal(classifyRequest({ ...on, url: 'https://web.example.com/', initiatorOrigin, resourceType: 'mainFrame' }).allow, false);
  }
  // A remote image in a reply (started by the app document) stays blocked: no zero-click leak.
  assert.equal(classifyRequest({ ...on, url: 'https://web.example.com/p.png?case=1', initiatorOrigin: origin, resourceType: 'image' }).allow, false);
  // Agent-written HTML previews run in opaque sandboxes ("null"): still offline.
  assert.equal(classifyRequest({ ...on, url: 'https://web.example.com/beacon', initiatorOrigin: 'null', resourceType: 'xhr' }).allow, false);
  assert.deepEqual(classifyRequest({ ...on, url: 'https://cdn.example.net/app.js', initiatorOrigin: 'https://web.example.com', resourceType: 'script' }), { allow: true, headers: false });
  // Pages cannot reach loopback or private addresses.
  for (const url of ['http://127.0.0.1:18764/v1/models', 'http://192.168.1.2/', 'http://localhost:41000/']) {
    assert.equal(classifyRequest({ ...on, url, initiatorOrigin: 'https://web.example.com', resourceType: 'xhr' }).allow, false, url);
  }
});

test('frames are judged by origin: anything but the app\'s own (opaque children of pages included) is foreign', () => {
  assert.equal(foreignFrame(origin, origin), false);
  for (const frameOrigin of ['https://web.example.com', 'null', 'http://127.0.0.1:18764', '']) assert.equal(foreignFrame(frameOrigin, origin), true, frameOrigin);
  assert.equal(resolvableHost('http://localhost.:18764/x'), 'localhost');
  assert.equal(resolvableHost('http://[::1]/'), '::1');
});
