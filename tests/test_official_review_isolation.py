"""The background 2+1 review Harness stays offline (only its local model gate), whatever the Agent panel does."""
from app.services import official_review_host as host


def test_background_review_sandbox_denies_network_except_the_local_model_gate():
    rules = [line.strip() for line in host._SANDBOX.splitlines() if line.strip()]
    assert "(deny network*)" in rules
    allows = [line for line in rules if "network" in line and line.startswith("(allow")]
    assert allows == ['(allow network-outbound (remote ip (param "FUNDS_TRACE_REVIEW_GATE")))']
    # Writes only inside its own review folder.
    assert "(deny file-write*)" in rules
    assert '(allow file-write* (subpath (param "FUNDS_TRACE_REVIEW_DIR")))' in rules
