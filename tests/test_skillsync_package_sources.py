"""`tests/package_sources.py`: the guards that read the sources of the package see every file of it, at any depth."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from package_sources import PACKAGE, module_name, package_files, relative_name  # noqa: E402


class PackageSources(unittest.TestCase):
    def test_files_in_subdirectories_are_listed_with_their_dotted_names(self):
        with tempfile.TemporaryDirectory(prefix='package-sources-') as directory:
            package = Path(directory)
            (package / 'sub' / 'deeper').mkdir(parents=True)
            for path in (package / '__init__.py', package / 'top.py', package / 'sub' / '__init__.py', package / 'sub' / 'inner.py',
                         package / 'sub' / 'deeper' / 'leaf.py', package / 'sub' / 'notes.txt'):
                path.write_text('', encoding='utf-8')
            files = package_files(package)
            self.assertEqual({relative_name(path, package) for path in files},
                             {'__init__.py', 'top.py', 'sub/__init__.py', 'sub/inner.py', 'sub/deeper/leaf.py'})
            self.assertEqual({module_name(path, package) for path in files}, {'__init__', 'top', 'sub', 'sub.inner', 'sub.deeper.leaf'})

    def test_every_python_file_of_the_real_package_is_listed(self):
        walked = {os.path.join(directory, name) for directory, _, names in os.walk(PACKAGE) for name in names if name.endswith('.py')}
        self.assertEqual({str(path) for path in package_files()}, walked)
        self.assertTrue(any(path.parent != PACKAGE for path in package_files()), 'the package has a subdirectory the guards must see')


if __name__ == '__main__':
    unittest.main()
