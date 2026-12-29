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

# Original observations (including both ends), provable mirror positions,
# amount by currency after proven folds. Physical repeats with no evidence
# to discard either remain two observations, economic count undetermined.
PAIR = {
    "p01": (2, [(0, 1)], {"CNY": "12.34"}),
    "p02": (3, [], {"CNY": "37.02"}),
    "p03": (2, [], {"CNY": "24.68"}),
    "p04": (4, [], {"CNY": "24.68"}),  # D6 excludes rows 2 and 3 of book0, gross 49.36
    "p05": (2, [], {"CNY": "24.68"}),
    "p06": (2, [], {"CNY": "24.68"}),
    "p07": (2, [], {"CNY": "12.34", "USD": "12.34"}),
    "p08": (2, [], {"CNY": "24.68"}),
    "p09": (2, [], {"CNY": "24.68"}),
    "p10": (3, [], {"CNY": "37.02"}),
    "p11": (2, [], {"CNY": "24.68"}),
    "p12": (2, [(0, 1)], {"CNY": "12.34"}),
}

# Expected (peer, lower, upper) cents by physical debit. Zero means
# genuinely possible zero. A missing proof is always distinct.
TRACE = {
    "t01": [("SYN-Y", 2, 2), ("SYN-Z", 3, 3)],
    "t02": [("SYN-Y", 0, 2), ("SYN-Z", 0, 3)],
    "t03": [("SYN-Y", 1, 2), ("SYN-Z", 2, 3)],
    "t04": None, "t05": None, "t06": None, "t07": None, "t08": None, "t09": None,
    "t10": [(None, 2, 2), ("SYN-Z", 3, 3)],
    "t11": [("SYN-Z", 2, 2), ("SYN-Y", 3, 3)],
    "t12": None, "t13": None,
    "t14": [("SYN-Y", 900719925474099298, 900719925474099298), ("SYN-Z", 3, 3)],
    "t15": None,
}


def feasible(opening, source, debits):
    """Tiny independent oracle by exhaustive assignment of marked cents.

    No balance recurrence, app formulas, FIFO or dependency on the proposal.
    For this one-inflow interval the two disjoint purses fund all debits.
    """
    from itertools import product
    if any(type(v) is not int or not 0 <= v <= 8 for v in (opening, source, *debits)) or len(debits) > 4:
        raise ValueError("small oracle only")
    return {shares for shares in product(*(range(d+1) for d in debits))
            if sum(shares) <= source and sum(debits) - sum(shares) <= opening}
