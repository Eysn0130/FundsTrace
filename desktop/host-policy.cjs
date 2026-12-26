'use strict';

const path = require('node:path');
const fs = require('node:fs');

const HEADER = 'X-FundsTrace-Desktop';
const PAGES = new Set(['/', '/analysis', '/license', '/workspace', '/workspace/']);

// Electron work areas and BrowserWindow bounds both use DIP, including at 200% DPI.
function windowBounds(workArea, current) {
  // The 16:9 design minimum applies only when it fits the usable desktop.
  // Do not scale DIP again or let a taskbar/high-DPI work area strand controls.
  const inset = 32 * 2;
  const minWidth = Math.min(1280, workArea.width), minHeight = Math.min(720, workArea.height);
  const initialWidth = Math.round(Math.min(1440, workArea.width - inset, (workArea.height - inset) * 16 / 9));
  const width = Math.max(minWidth, Math.min(current?.width ?? initialWidth, workArea.width));
  const height = Math.max(minHeight, Math.min(current?.height ?? Math.round(initialWidth * 9 / 16), workArea.height));
  const x = current?.x ?? workArea.x + Math.floor((workArea.width - width) / 2);
  const y = current?.y ?? workArea.y + Math.floor((workArea.height - height) / 2);
  return { width, height, minWidth, minHeight,
    x: Math.max(workArea.x, Math.min(x, workArea.x + workArea.width - width)),
    y: Math.max(workArea.y, Math.min(y, workArea.y + workArea.height - height)) };
}

function sameOrigin(url, origin) {
  try { const parsed = new URL(url); return parsed.origin === origin && !parsed.username && !parsed.password; }
  catch { return false; }
}
function pageAllowed(url, origin) {
  return sameOrigin(url, origin) && PAGES.has(new URL(url).pathname);
}
function popupKind(url, origin) {
  if (!sameOrigin(url, origin)) return 'deny';
  const pathname = new URL(url).pathname;
  if (pathname === '/api/export/tracked.xlsx' || pathname === '/api/account-ids/template'
      || /^\/api\/cases\/[1-9]\d*\/export$/.test(pathname)) return 'download';
  return PAGES.has(pathname) ? 'page' : 'deny';
}
// ---- Built-in browser: who may reach the app ------------------------------
// The browser tab is an iframe in the same window and session as the app, so requests are told apart by the origin
// that started them. The app's own origin admits only the app's own requests (with FundsTrace's headers); a request a
// web page starts, or an outside redirect back to the app (tainted), never reaches it. A web page's own requests load as
// in an ordinary browser, without FundsTrace's headers. The app itself reaches outside only to load a page into the
// browser tab's frame: no picture, script, style, font or call of its own, so neither an answer nor a preview can send
// anything. A document without an origin counts as a web page only inside one (web); a file preview is not.
// The app's own address spelled another way (ws:, localhost) is the app too.
function appAddress(url, origin) {
  try {
    const target = new URL(url), app = new URL(origin);
    const host = raw => { const name = raw.replace(/\.+$/, ''); return ['localhost', '[::1]', '0.0.0.0', '[::ffff:127.0.0.1]', '[::ffff:7f00:1]'].includes(name) ? '127.0.0.1' : name; };
    return target.port === app.port && host(target.hostname) === host(app.hostname) && ['http:', 'https:', 'ws:', 'wss:'].includes(target.protocol);
  } catch { return false; }
}
function requestAllowed(url, origin, webContentsId, owned) {
  return owned.has(webContentsId) && sameOrigin(url, origin);
}
// browser: the Agent workbench, which has upstream's browser tab. Without it (the installed app, --synthetic) nothing
// outside the app's own origin loads, as before.
function classifyRequest({ url, origin, initiatorOrigin, resourceType, tainted = false, browser = false, web = false }) {
  const fromApp = initiatorOrigin === undefined || initiatorOrigin === '' || initiatorOrigin === origin;
  if (sameOrigin(url, origin)) return { allow: fromApp && !tainted, headers: fromApp && !tainted };
  if (appAddress(url, origin)) return { allow: fromApp && !tainted, headers: false };
  if (!browser) return { allow: false, headers: false };
  let protocol;
  try { protocol = new URL(url).protocol; } catch { return { allow: false, headers: false }; }
  if (!['http:', 'https:', 'ws:', 'wss:'].includes(protocol) || resourceType === 'mainFrame') return { allow: false, headers: false };
  if (fromApp) return { allow: resourceType === 'subFrame', headers: false };
  return { allow: initiatorOrigin !== 'null' || web, headers: false };
}
/** Whether a frame is a web page's document or lies inside one (a file preview's frame lies only in the app's). */
function webFrame(frame, origin) {
  for (let at = frame; at; at = at.parent) if (/^https?:/i.test(at.url) && !sameOrigin(at.url, origin)) return true;
  return false;
}
/** A frame whose document is not the app's (by origin: a web page, or an opaque 'null' child of one). */
function foreignFrame(frameOrigin, origin) {
  return frameOrigin !== origin;
}

// ---- Device permissions -----------------------------------------------------
// Everything is refused, with one exception: the app's own document may hear the microphone (voice input in the
// Agent panel). Never video, never a web page: the built-in browser tab is an iframe in the app's window and
// session, so the asking frame is told apart by its own origin, and every origin Electron reports for the
// request (the frame's, its last URL's, the embedding document's) has to be the app's. The same rule answers
// requests (mediaTypes) and checks (mediaType); a check that names no kind of media is refused.
function permissionAllowed({ permission, origin, owned, requestingOrigin, requestingUrl, securityOrigin, embeddingOrigin, mediaTypes, mediaType }) {
  if (permission !== 'media' || !owned || !origin) return false;
  const kinds = mediaTypes ?? (mediaType === undefined ? [] : [mediaType]);
  if (!Array.isArray(kinds) || !kinds.length || kinds.some(kind => kind !== 'audio')) return false;
  const named = [requestingOrigin, requestingUrl, securityOrigin, embeddingOrigin].filter(value => value !== undefined);
  return named.length > 0 && (requestingUrl !== undefined || requestingOrigin !== undefined)
    && named.every(value => typeof value === 'string' && sameOrigin(value, origin));
}

function downloadAllowed(url, origin) {
  return sameOrigin(url, origin) || url.startsWith(`blob:${origin}/`);
}
// The installed Windows app's local review models (llama.cpp in resources/llama, weights in the model directory).
// Either a well-formed description or nothing: a problem here leaves the models off (runtime_absent), never the app.
const LLAMA_SERVER = 'funds-trace-llama-server.exe';
const MODEL_ROLES = ['d1-2b', 'd3-nano', 'qwen35-9b'];
// The knowledge base's embedding model: described when the manifest lists it, and ready on its own (a missing or
// failing fourth file never holds the review models back).
const EMBED_ROLE = 'qwen3-embedding-06b';
// Fully qualified: a drive (C:\) or UNC (\\server\share\) root, as the backend's PureWindowsPath.is_absolute() requires.
const fullyQualified = value => typeof value === 'string' && /^(?:[A-Za-z]:[\\/]|[\\/]{2}[^\\/]+[\\/]+[^\\/]+[\\/])/.test(value);
// The background review. The installer ships its tree as one archive (files/, profile/ and the support files) and its
// Node under the file name excluded from Windows Error Reporting. The backend unpacks the archive into the `r` folder
// beside the model folder, checks every file before each review and lets the review container read it.
const REVIEW_NODE = 'fundstrace-review-node.exe';
const REVIEW_ARCHIVE = 'review-runtime.tar';
function reviewRuntime(resourcesPath, modelDirectory) {
  const win = path.win32;
  return { archive: win.join(resourcesPath, REVIEW_ARCHIVE), unpackRoot: win.join(win.dirname(modelDirectory), 'r'),
    node: win.join(resourcesPath, 'review-runtime', REVIEW_NODE) };
}
function modelRuntimeConfig({ resourcesPath, localModels }) {
  try {
    const { directory, totalMemory, manifestFile } = localModels;
    const { belowMemoryFloor, loadManifest } = require('./models.cjs');
    const server = path.win32.join(resourcesPath, 'llama', LLAMA_SERVER);
    if (!fullyQualified(server) || !fullyQualified(directory)) return undefined;
    const files = new Map(loadManifest(manifestFile).files.map(file => [file.id, file]));
    if (!MODEL_ROLES.every(role => files.has(role))) return undefined;
    const roles = files.has(EMBED_ROLE) ? [...MODEL_ROLES, EMBED_ROLE] : MODEL_ROLES;
    const weights = Object.fromEntries(roles.map(role => {
      const { name, bytes, sha256 } = files.get(role);
      return [role, { path: path.win32.join(directory, name), bytes, sha256 }];
    }));
    return { server, lowMemory: belowMemoryFloor(totalMemory), weights, review: reviewRuntime(resourcesPath, directory) };
  } catch { return undefined; }
}
// Whether the Agent offers 知识库查证: equal to ENTRY_OPEN in app/services/knowledge/__init__.py (a test keeps them
// equal), which also decides the workbench entry. Open in 0.2.1.
const KNOWLEDGE_ENTRY = true;
// The knowledge base: the engine folder with the digest its receipt records (the backend checks the executable
// before use) and the Harness's Node for its Markdown link helper. Installed: beside app.asar. Development: a built
// engine named by FT_KNOWLEDGE_ENGINE and FT_KNOWLEDGE_ENGINE_SHA256, and FT_HARNESS_NODE. Absent parts are left out.
function knowledgeConfig({ packaged, platform, resourcesPath, env }) {
  const node = packaged ? path.join(resourcesPath, 'harness-node', 'bin', platform === 'win32' ? 'node.exe' : 'node') : env.FT_HARNESS_NODE;
  let engine = !packaged && env.FT_KNOWLEDGE_ENGINE && { path: env.FT_KNOWLEDGE_ENGINE, sha256: env.FT_KNOWLEDGE_ENGINE_SHA256 };
  if (packaged) {
    // The digest the build checked, from the receipt staged with the engine (desktop/knowledge-engine.cjs).
    const folder = path.join(resourcesPath, 'knowledge-engine');
    try { engine = { path: folder, sha256: JSON.parse(fs.readFileSync(path.join(folder, 'receipt.json'), 'utf8')).engine.sha256 }; }
    catch { engine = undefined; }
  }
  const value = {
    ...(engine && path.isAbsolute(engine.path) && /^[0-9a-f]{64}$/.test(engine.sha256 || '') ? { knowledgeEngine: engine } : {}),
    ...(typeof node === 'string' && path.isAbsolute(node) ? { knowledgeNode: node } : {}),
  };
  return Object.keys(value).length ? value : undefined;
}
function launchConfig({ packaged, platform = process.platform, arch = process.arch, resourcesPath, repoRoot, python, dataDir, synthetic = false, modelTrial = false, localModels, env = process.env }) {
  if (!path.isAbsolute(dataDir)) throw new Error('Data directory must be absolute');
  if (packaged && synthetic) throw new Error('Synthetic mode is not available in packaged applications');
  if (modelTrial && (packaged || path.basename(dataDir) !== 'data' || !path.basename(path.dirname(dataDir)).startsWith('funds-trace-model-trial-')))
    throw new Error('Model trial requires an isolated source profile');
  const modelEndpoints = modelTrial ? env.FUNDS_TRACE_MODEL_ENDPOINTS || null : undefined;
  if (modelEndpoints && Buffer.byteLength(modelEndpoints, 'utf8') > 2048) throw new Error('Invalid local model configuration');
  const referenceScope = modelTrial ? env.FUNDS_TRACE_REFERENCE_REVIEW_SCOPE_FILE : undefined;
  if (referenceScope !== undefined && (platform !== 'darwin' || !modelEndpoints
      || typeof referenceScope !== 'string' || !path.isAbsolute(referenceScope)
      || Buffer.byteLength(referenceScope, 'utf8') > 1024))
    throw new Error('Reference review requires a private Mac model trial scope');
  let command, args, cwd;
  if (packaged) {
    const backendRoot = path.join(resourcesPath, 'backend');
    const manifest = JSON.parse(fs.readFileSync(path.join(backendRoot, 'build-manifest.json'), 'utf8'));
    if (manifest.platform !== platform || manifest.arch !== arch || manifest.protocol !== 1) throw new Error('Backend platform mismatch');
    command = path.join(backendRoot, `funds-trace-backend${platform === 'win32' ? '.exe' : ''}`);
    args = []; cwd = backendRoot;
  } else {
    command = python || path.join(repoRoot, '.venv', platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
    if (!path.isAbsolute(command)) throw new Error('Python executable must be an absolute path');
    args = [path.join(repoRoot, 'desktop_backend.py')]; cwd = repoRoot;
  }
  if (!fs.statSync(command).isFile()) throw new Error('Backend executable is missing');
  const cleanEnv = Object.fromEntries(Object.entries(env).filter(([key]) => !key.startsWith('FUND_') && !key.startsWith('FUNDS_TRACE_') && !key.startsWith('PYTHON')));
  const { FUND_MINERU_EXECUTABLE: mineru, FUND_MINERU_MODEL_DIR: models,
    FUND_MINERU_REVIEW_TIMEOUT_SECONDS: timeout } = env;
  if (modelTrial && (mineru || models || timeout !== undefined)) {
    if (![mineru, models].every(value => typeof value === 'string' && path.isAbsolute(value)))
      throw new Error('MinerU trial executable and model directory require absolute paths');
    cleanEnv.FUND_MINERU_EXECUTABLE = mineru;
    cleanEnv.FUND_MINERU_MODEL_DIR = models;
    if (timeout !== undefined) {
      const seconds = typeof timeout === 'string' ? Number(timeout) : NaN;
      if (!Number.isInteger(seconds) || seconds < 90 || seconds > 900 || String(seconds) !== timeout)
        throw new Error('MinerU trial timeout must be an ASCII integer from 90 to 900 seconds');
      cleanEnv.FUND_MINERU_REVIEW_TIMEOUT_SECONDS = timeout;
    }
  }
  // Which implementation the backend runs, Rust (1) or Python (0); app/native.py reads it.
  if (['0', '1'].includes(env.FUNDS_TRACE_NATIVE)) cleanEnv.FUNDS_TRACE_NATIVE = env.FUNDS_TRACE_NATIVE;
  if (!synthetic && !modelTrial && env.FUNDS_TRACE_LICENSE_SECRET) cleanEnv.FUNDS_TRACE_LICENSE_SECRET = env.FUNDS_TRACE_LICENSE_SECRET;
  if (!synthetic && !modelTrial && env.FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE) {
    if (!path.isAbsolute(env.FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE)) throw new Error('License public key path must be absolute');
    cleanEnv.FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE = env.FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE;
  }
  cleanEnv.PYTHONNOUSERSITE = '1'; cleanEnv.PYTHONDONTWRITEBYTECODE = '1'; cleanEnv.PYTHONUNBUFFERED = '1'; cleanEnv.PYTHONUTF8 = '1';
  const modelRuntime = packaged && platform === 'win32' && !synthetic && !modelTrial && localModels
    ? modelRuntimeConfig({ resourcesPath, localModels }) : undefined;
  const knowledge = knowledgeConfig({ packaged, platform, resourcesPath, env });
  return { command, args, cwd, env: cleanEnv, dataDir, synthetic,
    ...(knowledge ? { knowledge } : {}),
    ...(modelTrial ? { modelTrial: modelEndpoints } : {}),
    ...(modelRuntime ? { modelRuntime } : {}),
    ...(referenceScope === undefined ? {} : { referenceReviewScopeFile: referenceScope }) };
}

module.exports = { LLAMA_SERVER, REVIEW_NODE, REVIEW_ARCHIVE, reviewRuntime, modelRuntimeConfig, classifyRequest, webFrame, foreignFrame, HEADER, windowBounds, sameOrigin, pageAllowed, popupKind, requestAllowed, downloadAllowed, permissionAllowed, launchConfig, KNOWLEDGE_ENTRY };
