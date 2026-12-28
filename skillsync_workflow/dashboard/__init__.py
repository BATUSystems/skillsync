"""The Cockpit (`skillsync dashboard`): `core` builds the page data, `http` serves it, the other modules are its parts.

Until 2.11.0 `skillsync_workflow.dashboard` was one module; its code is now `skillsync_workflow.dashboard.core`. This file stays empty
on purpose: the light modules (`ports`, `token`, `servers`, `identity`) are loaded alone and must not pull `core` in. An attribute of the
former module is not forwarded (a forward would silently change the target of a `mock.patch`): it fails with the name to use instead.
The old names of the other modules (`skillsync_workflow.dashboard_http` and the rest) are aliases, see `skillsync_workflow/__init__.py`.
"""


def __getattr__(name):
    if name.startswith('__'):
        raise AttributeError(name)
    raise AttributeError(f"module 'skillsync_workflow.dashboard' has no attribute {name!r}: the code of the former module "
                         f"`skillsync_workflow.dashboard` is in `skillsync_workflow.dashboard.core` since 2.11.0")
