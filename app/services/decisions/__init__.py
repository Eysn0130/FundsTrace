"""Background 2+1 decisions shared by the import, pair and trace domains.

Rules decide first. What rules leave and the originals can settle goes to two
independent first answers; a model result is written back only when both
agree, both clear the confidence gate and the domain's own program proof of
the original holds. Everything else stays pending at its original control.
"""


def runtime_present(state):
    """Whether the desktop host handed this backend a model runtime.

    The installed application always does, whatever the runtime's status
    (missing weights or low memory leave it present but unavailable). The
    product decision service reads models only through it, never through the
    source-only `desktop_model_trial` configuration.
    """
    return getattr(state, "model_runtime", None) is not None


def product_cards(state):
    """Whether trace and pair cards follow the product path.

    The installed application (model runtime) and the source-only desktop trial
    that measures it read the same cards; a plain source run keeps the ordinary
    path.
    """
    return runtime_present(state) or getattr(state, "desktop_model_trial", None) is not None

