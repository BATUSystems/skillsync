"""Machine config in the kernel: its path, the error of an invalid one and the `--layer` flag. Standard library only.

`layers` offers the same names: `LayerError` and `add_layer_argument` are these objects, `layers.config_path` delegates to
`config_path` here, so one patch (a guard of the tests) covers every reader.
"""
import os
from pathlib import Path


class LayerError(ValueError):
    """Invalid layer input or configuration. `status` is the command status (BLOCKED)."""

    def __init__(self, message, code='layer-error', status='BLOCKED'):
        super().__init__(message)
        self.code = code
        self.status = status


def config_path():
    """Machine config path: `SKILLSYNC_CONFIG` or `~/.config/skillsync/config.yaml` (`skillsync.config_path()` delegates here)."""
    if os.environ.get('SKILLSYNC_FORBID_REAL_CONFIG') and not os.environ.get('SKILLSYNC_CONFIG'):
        raise RuntimeError('SKILLSYNC_FORBID_REAL_CONFIG is set: reading the real machine config is forbidden; set SKILLSYNC_CONFIG to an isolated file')
    return Path(os.environ.get('SKILLSYNC_CONFIG') or (Path.home() / '.config' / 'skillsync' / 'config.yaml'))


def add_layer_argument(parser):
    """Shared repeatable `--layer id=path` flag (replaces the layers for one command)."""
    parser.add_argument('--layer', dest='layers', action='append', default=[], metavar='ID=PATH',
                        help='Use this layer instead of the configured ones (repeatable, ascending precedence; default: the layers of the machine config)')
