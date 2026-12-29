"""A project together with its layers: the manifest read by `common`, the `LayerSet` resolved by the generator."""
from pathlib import Path

from . import layers as _layers
from .common import _read_manifest, config_file


def load_layer_project(path='.', layers=None, *, config=None, manifest_file=None):
    """(root, manifest, LayerSet): layers from the machine config (`layer_rules` by the project path) or
    the `--layer id=path` overrides. Raises `layers.LayerError` (BLOCKED) when nothing matches.
    The manifest's own library setting is not read (`doctor` warns about it, K3)."""
    root, manifest = _read_manifest(path, manifest_file)
    return root, manifest, _layers.resolve_layers(root, layers=list(layers or []) or None, config=config)


def as_layerset(library):
    """`LayerSet` as is; a library `Path` as a one-layer `LayerSet` (`core` at that path, origin `path`,
    no K12 checks). Only for the `Path` form of `projectcfg:expand_skills` (generator entry script,
    e.g. without the workflow package); workflow modules pass a resolved `LayerSet`."""
    if isinstance(library, _layers.LayerSet):
        return library
    path = Path(library).expanduser().resolve()
    config = _layers.parse_machine_config({}, config_file(), exists=False)
    return _layers.LayerSet((_layers.Layer('core', 'core', path),), config, 'path')
