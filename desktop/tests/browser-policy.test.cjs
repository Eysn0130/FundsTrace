'use strict';
// Built-in browser request rules (synthetic addresses only): web pages load as in an ordinary browser, but never reach
// the app through its origin, and FundsTrace's headers go only to the app's own requests.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { classifyRequest, webFrame, foreignFrame, permissionAllowed } = require('../host-policy.cjs');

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
    ['https://web.example.com/', origin, 'subFrame'], ['https://cdn.example.net/p.png', 'https://web.example.com', 'image'],
    ['https://cdn.example.net/app.js', 'https://web.example.com', 'script'], ['http://192.168.1.2/', 'https://web.example.com', 'xhr'],
    ['http://localhost:8080/', 'https://web.example.com', 'xhr'], ['wss://web.example.com/s', 'https://web.example.com', 'webSocket'],
  ]) assert.deepEqual(classifyRequest({ url, origin, initiatorOrigin, resourceType, browser }), { allow: true, headers: false }, url);
  // The app window's own document is never an outside page; non-web schemes are not loaded.
  assert.equal(classifyRequest({ url: 'https://web.example.com/', origin, initiatorOrigin: origin, resourceType: 'mainFrame' }).allow, false);
  for (const url of ['file:///etc/hosts', 'ftp://web.example.com/', 'not a url']) assert.equal(classifyRequest({ url, origin }).allow, false, url);
});

test('the app and the files it previews load nothing outside themselves', () => {
  for (const initiatorOrigin of [origin, '', undefined]) for (const resourceType of ['image', 'media', 'font', 'stylesheet', 'script', 'xhr', 'ping', 'webSocket', 'object', 'other', undefined]) {
    assert.equal(classifyRequest({ url: 'https://62220001.example.net/p.png', origin, initiatorOrigin, resourceType, browser }).allow, false, String(resourceType));
  }
  // A preview has no origin of its own, like a sandboxed frame inside a web page: where it lies tells them apart.
  const app = { url: origin + '/__agent/x/', parent: null }, page = { url: 'https://web.example.com/', parent: app };
  assert.equal(webFrame({ url: 'about:srcdoc', parent: app }, origin), false);
  assert.equal(webFrame({ url: 'blob:' + origin + '/1', parent: app }, origin), false);
  assert.equal(webFrame({ url: 'about:srcdoc', parent: page }, origin), true);
  assert.equal(webFrame(null, origin), false);
  for (const resourceType of ['image', 'xhr', 'subFrame']) {
    const sent = { url: 'https://cdn.example.net/', origin, initiatorOrigin: 'null', resourceType, browser };
    assert.equal(classifyRequest(sent).allow, false, resourceType);
    assert.equal(classifyRequest({ ...sent, web: true }).allow, true, resourceType);
  }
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

// ---- Device permissions: the shapes are the ones Electron 44 hands to the session's two handlers ----------------
const app = { origin, owned: true };
const web = 'https://web.example.com';
const request = (frame, mediaTypes, extra = {}) => permissionAllowed({ ...app, permission: 'media', requestingUrl: frame + '/', securityOrigin: frame + '/', mediaTypes, ...extra });
const check = (frame, mediaType, embeddingOrigin, extra = {}) => permissionAllowed({ ...app, permission: 'media', requestingOrigin: frame + '/', requestingUrl: frame + '/page',
  ...(embeddingOrigin ? { embeddingOrigin } : { securityOrigin: frame + '/' }), mediaType, ...extra });

test("the app's own document may use the microphone, and only the microphone", () => {
  assert.equal(request(origin, ['audio']), true);
  assert.equal(check(origin, 'audio'), true);
  assert.equal(check(origin, 'audio', origin + '/'), true);
  for (const mediaTypes of [['video'], ['audio', 'video'], [], undefined, 'audio', ['audio', 'unknown']]) assert.equal(request(origin, mediaTypes), false, JSON.stringify(mediaTypes));
  for (const mediaType of ['video', 'unknown', undefined, null]) assert.equal(check(origin, mediaType), false, String(mediaType));
});

test('nothing else is granted to anyone', () => {
  for (const permission of ['geolocation', 'notifications', 'clipboard-read', 'display-capture', 'mediaKeySystem', 'midi', 'midiSysex', 'pointerLock',
    'fullscreen', 'openExternal', 'speaker-selection', 'storage-access', 'top-level-storage-access', 'window-management', 'fileSystem', 'hid', 'serial', 'usb',
    'idle-detection', 'keyboardLock', 'local-fonts', 'screen-wake-lock', 'sensors', 'background-sync', 'accessibility-events', 'unknown']) {
    assert.equal(permissionAllowed({ ...app, permission, requestingUrl: origin + '/', securityOrigin: origin + '/', mediaTypes: ['audio'] }), false, permission);
    assert.equal(permissionAllowed({ ...app, permission, requestingOrigin: origin + '/', requestingUrl: origin + '/', mediaType: 'audio' }), false, permission);
  }
});

test('a web page in the built-in browser tab never gets the microphone', () => {
  // The tab is an iframe of the app's window: same web contents, same session, another origin.
  for (const frame of [web, 'http://localhost:41000', 'http://127.0.0.1:41001', 'https://127.0.0.1:41000', 'null', 'file://']) {
    assert.equal(request(frame, ['audio']), false, frame);
    assert.equal(check(frame, 'audio'), false, frame);
    assert.equal(check(frame, 'audio', origin + '/'), false, frame);
  }
  // Every origin reported has to be the app's: a frame of the app inside a page, or a mismatch between them.
  assert.equal(check(origin, 'audio', web + '/'), false);
  assert.equal(request(origin, ['audio'], { securityOrigin: web + '/' }), false);
  assert.equal(request(origin, ['audio'], { requestingUrl: web + '/' }), false);
  assert.equal(check(origin, 'audio', undefined, { requestingOrigin: web + '/' }), false);
  assert.equal(request(origin, ['audio'], { requestingUrl: 'http://user@127.0.0.1:41000/' }), false);
});

test('nothing is granted to a window that is not the app\'s, before the app has an origin, or without a frame to judge', () => {
  assert.equal(request(origin, ['audio'], { owned: false }), false);
  assert.equal(request(origin, ['audio'], { origin: undefined }), false);
  assert.equal(permissionAllowed({ ...app, permission: 'media', mediaTypes: ['audio'] }), false);
  assert.equal(permissionAllowed({ ...app, permission: 'media', securityOrigin: origin + '/', mediaTypes: ['audio'] }), false);
  assert.equal(request(origin, ['audio'], { requestingUrl: 42 }), false);
});

test('the session answers both permission questions by that rule, for its own windows only', () => {
  const main = fs.readFileSync(path.join(__dirname, '../main.cjs'), 'utf8');
  const handlers = main.slice(main.indexOf('const permitted ='), main.indexOf('const tainted ='));
  assert.match(handlers, /permissionAllowed\(\{ \.\.\.details, permission, origin, owned: owned\.has\(contents\.id\) \}\)/);
  assert.match(handlers, /setPermissionRequestHandler\(\(contents, permission, callback, details\) => callback\(permitted\(/);
  assert.match(handlers, /setPermissionCheckHandler\(\(contents, permission, requestingOrigin, details\) => permitted\(/);
  assert.doesNotMatch(main, /setPermission(Request|Check)Handler\([^\n]*=> (callback\()?true/);
  assert.equal(main.match(/setPermissionRequestHandler/g).length, 1);
  assert.equal(main.match(/setPermissionCheckHandler/g).length, 1);
});
