"""The registry of the providers of `skillsync doctor` and `skillsync readiness` (CORE-2130 A2, D8).

`quality` (package `workflow`) asks here instead of importing a module of a higher package; `cli` registers the providers
(`cli.register_providers`), and each of them imports its module only when it is called. `quality` decides whether a provider is
needed, without that import, and a needed provider that nobody registered never passes silently.

A provider of the kind `doctor` is `fn(ctx) -> [(level, path, reason)]`, one of the kind `readiness` is
`fn(root, manifest, plan) -> gate`.
"""

KINDS = ('doctor', 'readiness')
_providers = {}   # (kind, package) -> function, in the order of the first registration


def register(kind, package, fn):
    """Add the provider of `package`; the same pair again replaces the function and keeps its place."""
    if kind not in KINDS:
        raise ValueError(f'unknown provider kind: {kind!r}')
    _providers[(kind, package)] = fn


def provider(kind, package):
    """The registered function or None."""
    return _providers.get((kind, package))


def registered():
    return list(_providers)


def reset():
    """Tests only: an empty registry."""
    _providers.clear()


def snapshot():
    """Tests only: the state for `restore`."""
    return dict(_providers)


def restore(state):
    """Tests only."""
    _providers.clear()
    _providers.update(state)
