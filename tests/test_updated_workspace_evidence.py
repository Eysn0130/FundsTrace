"""Offline private relaunch evidence at the build's actual update-user reader."""
import json

import pytest

from scripts import check_update_evidence
from test_candidate_recheck import update_artifact


def test_private_workspace_failure_cannot_be_replayed_as_success(update_artifact):
    root = update_artifact[0]["base"]
    path = root / "update-user/native-installed-app-smoke.json"
    original = path.read_bytes()
    app = json.loads(original)
    check_update_evidence.main(root)
    detail = dict(kind="WORKSPACE_TIMEOUT", step="frame-or-tab", counts={"startup-curtain": 1, "frame-or-tab": 2},
                  savedCaseReads=1, savedCaseMatches=1)
    failure = dict(status="failed", failedCheck="updatedWorkspace", wrapperFailedCheck="updatedWorkspace",
                   failureType="System.Management.Automation.RuntimeException", failureId=detail["kind"],
                   failureLine=81, failureDetail=detail)
    # Even after stripping the other failure markers, a surviving diagnostic
    # alone must invalidate an otherwise complete, correctly bound report.
    for fields, reason in (
        (failure, "Failed lifecycle report"),
        (dict(failureDetail=detail), "Application error diagnostic"),
        (dict(wrapperFailedCheck="updatedWorkspace"), "Application error diagnostic"),
        (dict(failureId="WORKSPACE_ERROR"), "Application error diagnostic"),
        (dict(privateFixtureCleanupFailed=True), "Application error diagnostic"),
        (dict(lifecycle={**app["lifecycle"], "accountRole": "standard-user"}), "Lifecycle identity differs"),
        (dict(updateRelaunchClose={**app["updateRelaunchClose"], "processExitedZero": 1}), "processExitedZero"),
        (dict(updateRelaunchClose={**app["updateRelaunchClose"], "backendReleased": False}), "backendReleased"),
    ):
        path.write_text(json.dumps({**app, **fields}), encoding="utf-8")
        with pytest.raises(ValueError, match=reason):
            check_update_evidence.main(root)
    path.write_bytes(original)
    check_update_evidence.main(root)
