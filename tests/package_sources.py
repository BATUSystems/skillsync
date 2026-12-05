"""The Python files of `skillsync_workflow`, subdirectories included, for the guards that read the sources of the package."""
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / 'skillsync_workflow'


def package_files(package=PACKAGE):
    """Every `.py` file of the package, at any depth."""
    return sorted(Path(package).rglob('*.py'))


def relative_name(path, package=PACKAGE):
    """The path inside the package with `/` (`fsutil.py`, `test_adapters/pytest.py`)."""
    return Path(path).relative_to(package).as_posix()


def module_name(path, package=PACKAGE):
    """The dotted module name inside the package (`fsutil`, `test_adapters.pytest`, `test_adapters`; the package itself is `__init__`)."""
    parts = Path(path).relative_to(package).with_suffix('').parts
    return '.'.join(parts[:-1] if len(parts) > 1 and parts[-1] == '__init__' else parts)
