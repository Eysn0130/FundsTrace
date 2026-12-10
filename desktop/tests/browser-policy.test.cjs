'use strict';
// Built-in browser request rules (synthetic addresses only): web pages load as in an ordinary browser, but never reach
// the app through its origin, and FundsTrace's headers go only to the app's own requests.
const test = require('node:test');
const assert = require('node:assert/strict');
const { classifyRequest, foreignFrame } = require('../host-policy.cjs');

const origin = 'http://127.0.0.1:41000';
const browser = true;

test('the app keeps its own requests and headers; pages never reach the app', () => {
  assert.deepEqual(classifyRequest({ url: origin + '/api/cases', origin }), { allow: true, headers: true });
  assert.deepEqual(classifyRequest({ url: origin + '/api/cases', origin, initiatorOrigin: origin }), { allow: true, headers: true });
  for (const initiatorOrigin of ['https://web.example.com', 'null', 'http://192.168.1.2']) {
    assert.deepEqual(classifyRequest({ url: origin + '/api/cases', origin, initiatorOrigin }), { allow: false, headers: false }, initiatorOrigin);
  }
  // The app's address spelled another way (ws:, localhost) is the app too.
  for (const url of [origin.replace('http:', 'ws:') + '/__agent/x/api/remote.mux', 'http://localhost:41000/api/cases', 'http://localhost.:41000/api/cases', 'http://0.0.0.0:41000/api/cases']) {
    assert.deepEqual(classifyRequest({ url, origin, initiatorOrigin: 'https://web.example.com' }), { allow: false, headers: false }, url);
  }
  // An outside redirect back to the app (same request id) is refused even though the app started the navigation.
  assert.deepEqual(classifyRequest({ url: origin + '/', origin, initiatorOrigin: origin, tainted: true }), { allow: false, headers: false });
});

test('outside requests load as in an ordinary browser, never with FundsTrace headers', () => {
  for (const [url, initiatorOrigin, resourceType] of [
    ['https://web.example.com/', origin, 'subFrame'], ['https://cdn.example.net/p.png', origin, 'image'],
    ['https://cdn.example.net/app.js', 'https://web.example.com', 'script'], ['http://192.168.1.2/', 'https://web.example.com', 'xhr'],
    ['http://localhost:8080/', 'https://web.example.com', 'xhr'], ['wss://web.example.com/s', 'https://web.example.com', 'webSocket'],
  ]) assert.deepEqual(classifyRequest({ url, origin, initiatorOrigin, resourceType, browser }), { allow: true, headers: false }, url);
  // The app window's own document is never an outside page; non-web schemes are not loaded.
  assert.equal(classifyRequest({ url: 'https://web.example.com/', origin, initiatorOrigin: origin, resourceType: 'mainFrame' }).allow, false);
  for (const url of ['file:///etc/hosts', 'ftp://web.example.com/', 'not a url']) assert.equal(classifyRequest({ url, origin }).allow, false, url);
});

test('without the browser tab (installed app, synthetic mode) nothing outside the app loads', () => {
  for (const url of ['https://web.example.com/', 'https://cdn.example.net/p.png', 'http://192.168.1.2/']) {
    assert.deepEqual(classifyRequest({ url, origin, initiatorOrigin: origin, resourceType: 'image' }), { allow: false, headers: false }, url);
  }
  assert.deepEqual(classifyRequest({ url: origin + '/api/cases', origin }), { allow: true, headers: true });
});

test('frames are judged by origin: anything but the app\'s own (opaque children of pages included) is foreign', () => {
  assert.equal(foreignFrame(origin, origin), false);
  for (const frameOrigin of ['https://web.example.com', 'null', '']) assert.equal(foreignFrame(frameOrigin, origin), true, frameOrigin);
});
