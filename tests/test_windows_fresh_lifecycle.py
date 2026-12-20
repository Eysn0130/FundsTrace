"""Offline CI orchestration guards; native Windows execution remains a separate gate."""
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def test_installed_report_writer_only_records_the_controlled_handoff():
    # Run the same helper the three native report writers use, without starting the app or a backend.
    binding = dict(testRun="123", testAttempt="2", testCommit="a" * 40, accountRole="main", targetSha256="b" * 64)
    script = """
    const assert = require('node:assert/strict');
    const {bindInstalledReport} = require('./desktop/tests/installed-report.cjs');
    const key = 'FUNDS_TRACE_INSTALL_LIFECYCLE';
    const original = JSON.parse(process.env[key]);
    const rows = [];
    for (const accountRole of ['main', 'standard-user', 'fresh-standard-user']) {
      process.env[key] = JSON.stringify({...original, accountRole});
      const report = {};
      bindInstalledReport(report);
      assert.equal(process.env[key], undefined);
      rows.push(report);
    }
    assert.throws(() => bindInstalledReport({}), /Invalid installed lifecycle/);
    for (const wrong of [{testRun:123}, {testAttempt:'0'}, {testCommit:'x'}, {targetSha256:null},
                         {accountRole:'other'}, {extra:'not-public'}]) {
      process.env[key] = JSON.stringify({...original, ...wrong});
      const report = {};
      assert.throws(() => bindInstalledReport(report), /Invalid installed lifecycle/);
      assert.deepEqual(report, {});
    }
    process.stdout.write(JSON.stringify(rows));
    """
    env = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR")}
    env["FUNDS_TRACE_INSTALL_LIFECYCLE"] = json.dumps(binding)
    reports = json.loads(subprocess.check_output(["node", "-e", script], cwd=ROOT, env=env))
    assert reports == [{"lifecycle": {**binding, "accountRole": role}}
                       for role in ("main", "standard-user", "fresh-standard-user")]


def test_installer_passes_identity_only_to_the_report_processes():
    installer = (ROOT / "scripts/test-windows-installer.ps1").read_text()
    assert installer.index("$Report.currentInstallerSha256 = Get-Sha256") < installer.index("$ReportEnvironment =")
    assert installer.index("$Start.Environment.Remove") < installer.index("$Start.Environment[$Name] =")
    for line, invocation in enumerate(installer.split("Invoke-Native -FileName ")[1:]):
        arguments = invocation.split("-TimeoutSeconds", 1)[0]
        writer = any(name in arguments for name in (
            "installed-app-smoke.cjs", "import-recovery-smoke.cjs", "installed-formats-smoke.cjs",
            "test-windows-updater.ps1",
        ))
        assert ("-Environment $ReportEnvironment" in arguments) == writer, line
    for name in ("installed-app-smoke", "import-recovery-smoke", "installed-formats-smoke"):
        source = (ROOT / f"desktop/tests/{name}.cjs").read_text()
        assert source.index("bindInstalledReport(report)") < source.index("JSON.stringify(report, null, 2)")
    standard = (ROOT / "scripts/test-windows-standard-user.ps1").read_text()
    assert "$Binding = __REPORT_BINDING__ | ConvertFrom-Json" in standard
    assert "& __LIFECYCLE__ @RunArguments" in standard
    assert standard.count("lifecycle = $Binding; standardToken") == 2


def test_fresh_gui_precedes_fixture_generation_and_current_backend_seed():
    source = (ROOT / 'scripts/test-windows-installer.ps1').read_text()
    start = source.index("    if ($FreshInstallOnly) {\n        $Stage = 'freshInstalled'")
    first = source[start:source.index("    } else {\n    $Stage = 'priorInstallerDigest'", start)]
    positions = [first.index(value) for value in (
        'Assert-Installed $CurrentVersion', 'Assert-InstalledResources',
        "$OwnUserData = $true", "@('data-v2', 'preferences.json')", "'--fresh-startup'",
        "$FreshStartup.status -cne 'passed'", "$Report.firstStartupPreferencesSha256",
        'scripts/windows_import_fixtures.py', 'desktop/tests/installed-formats-smoke.cjs',
    )]
    assert positions == sorted(positions)
    assert '$PriorInstaller -RawArguments' not in first
    assert "FUND_DATA_DIR" not in first
    assert "--mode', 'seed'" not in first
    assert source.index("$Stage = 'syntheticDataSeeded'", start) > start + len(first)
    assert "[switch]$FreshInstallOnly" in source
    assert '$FreshInstallOnly -and ($PublishedInAppUpdate -or $NextInstaller -or $NextUnpacked -or $TrustedCertificateFixture)' in source


def test_fresh_report_retains_distinct_mode_identity_and_preference_merge():
    source = (ROOT / 'scripts/test-windows-installer.ps1').read_text()
    assert "$Report.mode = 'fresh'; $Report.fixtureOrigin = 'current-seeded'" in source
    assert "'fresh-startup-smoke.json'" in source
    assert "'installed-formats-smoke.json'" in source
    assert '$Report.firstStartupPreferencesSha256' in source
    assert '$BeforeMerge -cne $Report.firstStartupPreferencesSha256' in source
    assert 'foreach ($Key in $FixturePreferences.Keys) { $ClientPreferences[$Key] = $FixturePreferences[$Key] }' in source
    assert 'foreach ($Key in $UnchangedPreferences.Keys)' in source
    assert 'otherClientKeysPreserved = $true' in source
    assert '$Report.checks.Remove($Name)' in source
    assert "'priorInstalled'" in source and "'legacyCasePackageCompatible'" in source
    # Failure cleanup retains the established ownership and normal uninstall bounds.
    assert 'if ($MayHaveInstalled -and $null -ne $InstallRoot)' in source
    assert 'if ($OwnUserData -and (Test-Path -LiteralPath $UserRoot))' in source
    assert 'System.IO.FileAttributes]::ReparsePoint' in source


def test_standard_user_passes_fresh_flag_and_checks_installer_bound_receipt():
    source = (ROOT / 'scripts/test-windows-standard-user.ps1').read_text()
    assert '[switch]$FreshInstallOnly' in source
    assert '-FreshInstallOnly:__FRESH_INSTALL__' in source
    assert "$Template.Replace('__FRESH_INSTALL__'" in source
    assert "$Report.mode = 'fresh'" in source
    for value in ('$Lifecycle.mode', '$Lifecycle.fixtureOrigin', '$Lifecycle.targetVersion',
                  '$Lifecycle.currentVersion', '$Lifecycle.currentInstallerSha256',
                  '$Lifecycle.currentInstallerBytes', '$Lifecycle.checks.cleanup'):
        assert value in source
    assert 'foreach ($Check in $Lifecycle.checks.PSObject.Properties)' in source
    # Disposable SID and profile isolation remain shared with the old upgrade branch.
    assert "'FT兼容' + $RunId.Substring(0, 10)" in source
    assert 'Remove-LocalUser -SID $User.SID' in source
    assert 'if ($Profile.Loaded)' in source


def test_standard_user_reports_the_network_scope_of_the_actual_journey():
    from scripts.upgrade_baseline import OFFLINE_NETWORK, OFFICIAL_UPDATE_NETWORK
    source = (ROOT / "scripts/test-windows-standard-user.ps1").read_text()
    assert f"networkIsolation = '{OFFLINE_NETWORK}'" in source
    published = source.split("if ($PublishedInAppUpdate) {", 1)[1].split("}", 1)[0]
    assert f"$Report.limits.networkIsolation = '{OFFICIAL_UPDATE_NETWORK}'" in published
    assert "if (-not $PublishedInAppUpdate) { $BlockedPrograms +=" in source
    success = source.split("if ($Failed) { exit 1 }", 1)[1]
    assert "$($Report.limits.networkIsolation)" in success
    assert "offline installed startup" not in success
