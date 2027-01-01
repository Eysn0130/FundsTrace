"""Version and scope for verifying a principal paid again beside repeated returns.

This reading depends on actual posting evidence. The ordinary amount-sign
reading and earlier receipts keep their old identities. A prepared request
without this additional reading is compared on the old path before booking.
"""
from contextlib import contextmanager
from contextvars import ContextVar

VERSION = 2
POLICY = "return-interval-v2"
PREVIOUS = "return-interval-v1"
RECEIPT_KEY = "return_interval"
PLAN_FLAG = "_read_return_interval"
REPREVIEW = "return_interval_repreview"
REPREVIEW_MESSAGE = "冲正和再次收付的核对结果与旧预览不同。请按同一原件重新预览后确认。"
LABEL = "冲正与再次收付的余额核对"
CONFLICT = "同一账卡的重复表区列出了相同的收付和冲正，但后续余额不一致。请核对此笔是否再次收付。"

_ACTIVE = ContextVar("read_return_interval", default=True)
_USED = ContextVar("return_interval_receipt", default=None)


def active():
    return _ACTIVE.get()


def saved(version):
    if type(version) is not int:
        return False
    return 1 if version == 1 else version == VERSION


def policy(mark):
    if mark is True:
        return POLICY
    if type(mark) is int and mark == 1:
        return PREVIOUS
    raise ValueError("unknown retry interval reading")


@contextmanager
def reading(enabled):
    if enabled is None:
        yield
        return
    token = _ACTIVE.set(True if enabled is True else saved(enabled))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


@contextmanager
def recording():
    flag = [False]
    token = _USED.set(flag)
    try:
        yield flag
    finally:
        _USED.reset(token)


def observed():
    flag = _USED.get()
    if flag is not None:
        flag[0] = active()
