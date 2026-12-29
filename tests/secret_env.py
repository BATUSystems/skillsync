"""A clean environment for the tests of the mask (MASK-TESTENV).

The mask reads the secrets of the environment (`common._environment_secrets`). A test that runs in the real environment of a machine reads its real
secrets, and a failed assertion on them prints them. `clean_environ()` replaces `os.environ` for the duration of a test by the variables a process
needs to run (paths, temporary directories, locale, the switches of Skillsync and of the test run, `SKILLSYNC_*` without a word of a secret in the name) and by nothing that could hold a secret; `values` are added on top.
The machine config is never the real one (`SKILLSYNC_CONFIG` points to a file that does not exist), unless `values` sets it.

Use it as a context manager (`with clean_environ({'GITHUBPAT': VALUE}):`) or start it in `setUp` (`self.enterContext(clean_environ())` or
`patcher.start()` + `addCleanup`). The guard `test_skillsync_secret_test_hygiene` accepts a `patch.dict(os.environ, ...)` without `clear=True` only inside it.
"""
import os
from unittest import mock

# The names a process needs; none of them says it holds a secret. `SKILLSYNC_*` (without a word of a secret) are the switches of the tests and of the tool.
KEPT = frozenset({'PATH', 'HOME', 'USERPROFILE', 'SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP', 'TMPDIR', 'LANG',
                  'LC_ALL', 'LC_CTYPE', 'PYTHONPATH', 'PYTHONUTF8', 'PYTHONIOENCODING', 'PYTHONDONTWRITEBYTECODE', 'PYTHONHASHSEED',
                  'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR', 'LOCALAPPDATA', 'APPDATA',
                  'GIT_CONFIG_GLOBAL', 'GIT_CONFIG_NOSYSTEM'})
SECRET_WORDS = ('token', 'secret', 'passw', 'pwd', 'pat', 'key', 'auth', 'credential', 'cookie', 'session')
ABSENT_CONFIG = os.devnull + '.absent'


def kept_items(environ=None):
    """The variables of `environ` (default `os.environ`) that `clean_environ` keeps."""
    environ = os.environ if environ is None else environ
    items = {}
    for name, value in environ.items():
        upper = name.upper()
        if upper in KEPT or (upper.startswith('SKILLSYNC_') and not any(word in name.casefold() for word in SECRET_WORDS)):
            items[name] = value
    return items


def clean_environ(values=None):
    """`mock.patch.dict(os.environ, ..., clear=True)` with the kept variables, an absent machine config and `values`."""
    return mock.patch.dict(os.environ, {**kept_items(), 'SKILLSYNC_CONFIG': ABSENT_CONFIG, **(values or {})}, clear=True)
