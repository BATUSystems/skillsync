"""A module that is imported on first use.

`server = lazy_module("skillsync_workflow.prototype_server")` binds a stand-in at import time and imports the real module
on the first attribute read. Reads, writes and deletes are forwarded to the real module, so `mock.patch.object(stand_in,
"name", ...)` patches the real module (the same objects the code under test reads). Use it where a heavy module is
needed only by a few functions (see the import rule in docs/development.md).
"""
from __future__ import annotations

import importlib
import types


class LazyModule(types.ModuleType):
    def __init__(self, name: str) -> None:
        object.__setattr__(self, "_lazy_name", name)
        object.__setattr__(self, "_lazy_real", None)
        super().__init__(name)

    def _load(self):
        real = object.__getattribute__(self, "_lazy_real")
        if real is None:
            real = importlib.import_module(object.__getattribute__(self, "_lazy_name"))
            object.__setattr__(self, "_lazy_real", real)
        return real

    def __getattr__(self, attribute: str):
        return getattr(self._load(), attribute)

    def __setattr__(self, attribute: str, value) -> None:
        setattr(self._load(), attribute, value)

    def __delattr__(self, attribute: str) -> None:
        delattr(self._load(), attribute)

    def __dir__(self):
        return dir(self._load())


def lazy_module(name: str) -> LazyModule:
    return LazyModule(name)
