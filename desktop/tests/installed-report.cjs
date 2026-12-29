'use strict';

// Only the CI smoke helpers see this handoff. Do not forward it to the application.
function bindInstalledReport(report) {
  const raw = process.env.FUNDS_TRACE_INSTALL_LIFECYCLE;
  delete process.env.FUNDS_TRACE_INSTALL_LIFECYCLE;
  const invalid = () => new Error('Invalid installed lifecycle identity');
  let value;
  try { value = JSON.parse(raw); } catch { throw invalid(); }
  const fields = {
    testRun: /^[1-9][0-9]*$/, testAttempt: /^[1-9][0-9]*$/, testCommit: /^[0-9a-f]{40}$/,
    accountRole: /^(main|standard-user|fresh-standard-user|update-user)$/, targetSha256: /^[0-9a-f]{64}$/,
  };
  if (!value || Object.keys(value).length !== Object.keys(fields).length
      || !Object.entries(fields).every(([key, pattern]) => typeof value[key] === 'string' && pattern.test(value[key]))) {
    throw invalid();
  }
  report.lifecycle = value;
}

module.exports = { bindInstalledReport };
