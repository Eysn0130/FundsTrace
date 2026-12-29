"""Offline score key. No imports from application or proposal.

Question is eligibility for a full sign proof under the stated narrow contract.
None means withhold the proof, not that the column has a different meaning.
"""
IMPORT = {
    "i01": "direction",  # +.01, -.03, +1.02
    "i02": "direction",  # independently also -6.25, +6.20, -.01
    "i03": None,  # credit label on final debit
    "i04": None,  # unknown post balance
    "i05": None,  # day only
    "i06": None,  # missing owner
    "i07": None,  # currency change breaks the chain
    "i08": None,  # would need rounding
    "i09": None,  # available balance
    "i10": None,  # tied clock
    "i11": None,  # untrusted cell is not a direction
    "i12": None,  # locally valid, discontinuous
}
