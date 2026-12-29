"""A value of an object that is worked out when first asked for and then kept."""


class lazy_value:
    """``functools.cached_property`` without its lock.

    Up to Python 3.11 that lock belongs to the class, not to the object: a reader working out the value of one object
    holds back every other object's. Our values read the database, so a background reader that held it waited for the
    writers' lock, while the import that had the writers' lock waited for it, and the program stood still for good
    (29 December 2026). Without a lock, two threads that ask one object at the same moment both work the value out,
    as in Python 3.12: they read the same rows and get the same value."""

    def __init__(self, work):
        self._work, self.__doc__ = work, work.__doc__

    def __set_name__(self, owner, name):
        self._name = name

    def __get__(self, instance, owner=None):
        if instance is None:
            return self
        # An attribute of the object goes before this one, so the next reader never comes here.
        value = instance.__dict__[self._name] = self._work(instance)
        return value
