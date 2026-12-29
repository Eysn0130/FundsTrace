"""One-source, all-funds-available-before-debits joint interval and witnesses."""


def bound(window, targets):
    """Only after the complete ledger passed its independent source checks.

    A target's minimum or maximum can have a different witness from every
    other target. Use the two initial purses to construct simultaneous
    allocations at the group extremes. These are feasibility witnesses only.
    """
    if targets["shares"] is None:
        return None
    credit, *debits = window.rows
    if tuple(targets["targets"]) != window.manifest[1:] or len(debits) != len(targets["shares"]):
        raise ValueError("incomplete window")
    paid = sum(row.amount for row in debits)
    limits = [max(0, paid-window.opening), min(credit.amount, paid)]
    witnesses = []
    for total in limits:
        marked, other = credit.amount, window.opening
        left = total
        shares = []
        for row, target in zip(debits, targets["shares"], strict=True):
            piece = min(row.amount, left)
            if not target[1] <= piece <= target[2]:
                raise ValueError("witness contradicts a debit bound")
            marked -= piece
            other -= row.amount - piece
            left -= piece
            if min(marked, other) < 0 or marked + other != row.post:
                raise ValueError("infeasible allocation")
            shares.append(piece)
        if left or sum(shares) != total:
            raise ValueError("unfinished allocation")
        witnesses.append(shares)
    return {"cents": limits, "witnesses": witnesses}
