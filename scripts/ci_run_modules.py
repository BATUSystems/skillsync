#!/usr/bin/env python3
"""Run unittest modules by name the way `unittest discover` does (the CI test job runs the modules of its shard with it).

    PYTHONPATH=tests python scripts/ci_run_modules.py test_skillsync_a test_skillsync_b        # verbosity 2, the log format of `-v`
    python scripts/ci_run_modules.py --tests-dir tests --durations 30 test_skillsync_a

Why not `python -m unittest <names>`: it imports the names itself, so a module that raises `unittest.SkipTest` at import time (for example
`tests/test_skillsync_install_sh.py` on native Windows) ends the whole process with a traceback. `discover` turns such a module into one skipped test
(`unittest.loader.ModuleSkipped.<module>`, the id of the baseline in tests/skip-baseline.json) and any other import failure into a failed test
(`unittest.loader._FailedTest.<module>`); this runner makes the same two substitutions with the loader's own helpers, so the log, the skip check and the
exit code are the same as in a discover run of the same modules.
`sys.path` as in `python -m unittest discover -s tests` run from the repository root: `--tests-dir` first, then its parent directory (the root, once, not
added again when it is already there), so a test module imports the packages of the repository without PYTHONPATH and without installing them.
`--durations N` prints the N slowest tests at the end (Python 3.12+; ignored on older versions, which reject the option).
Exit codes: 0 = every test passed or skipped, 1 = a failure or error (also a failed import), 2 = unusable arguments. Standard library only."""
import argparse
import os
import sys
import unittest
from unittest import loader as unittest_loader


def load_module(loader, name):
    """The suite of one module, or the substitute test that `discover` would have produced for it."""
    try:
        return loader.loadTestsFromName(name)
    except unittest.SkipTest as skip:
        return unittest_loader._make_skipped_test(name, skip, loader.suiteClass)
    except Exception:   # discover catches everything, so a SyntaxError or an error raised by the module itself is one failed test as well
        case, message = unittest_loader._make_failed_import_test(name, loader.suiteClass)
        loader.errors.append(message)
        return case


def main(argv=None):
    parser = argparse.ArgumentParser(description='Run unittest modules by name like `unittest discover`.')
    parser.add_argument('modules', nargs='+', help='module names (importable from --tests-dir)')
    parser.add_argument('--tests-dir', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, 'tests'),
                        help='directory put first on sys.path, its parent directory right after it, as in a discover run from the root')
    parser.add_argument('--durations', type=int, default=0, help='print the N slowest tests (Python 3.12+)')
    args = parser.parse_args(argv)
    tests_dir = os.path.abspath(args.tests_dir)
    sys.path.insert(0, tests_dir)
    root = os.path.dirname(tests_dir)
    if root not in sys.path:
        sys.path.insert(1, root)
    loader = unittest.TestLoader()
    suite = loader.suiteClass([load_module(loader, name) for name in args.modules])
    options = {'verbosity': 2, 'warnings': None if sys.warnoptions else 'default'}
    if args.durations and sys.version_info >= (3, 12):
        options['durations'] = args.durations
    result = unittest.TextTestRunner(**options).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
