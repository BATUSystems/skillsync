"""Helpers of the tests that need the `openssl` command (NOPASS part B): the skip decorator and thin wrappers.

Keys, requests and certificates are made only in directories the test creates under the temporary directory and removes afterwards; no key
or certificate is a file of the repository. A password reaches the child process through its environment, as the code under test does."""
from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path

needs_openssl = unittest.skipUnless(shutil.which('openssl'), 'openssl is not installed')

SECRET_VARIABLE = 'SKILLSYNC_TEST_OPENSSL_SECRET'


def openssl(*arguments, secret=None, data=None, check=True, cwd=None):
    """Run `openssl`; returns the `CompletedProcess` (bytes). `secret` goes to the environment of the child as `SECRET_VARIABLE`
    (use `env:` + `SECRET_VARIABLE` in the arguments)."""
    env = dict(os.environ)
    if secret is not None:
        env[SECRET_VARIABLE] = secret
    process = subprocess.run(['openssl'] + [os.fspath(item) for item in arguments], input=data if data is not None else b'',
                             capture_output=True, env=env, timeout=60, cwd=cwd)
    if check and process.returncode != 0:
        raise AssertionError('openssl %s failed: %s' % (' '.join(map(str, arguments[:2])), process.stderr.decode('utf-8', 'replace')[-300:]))
    return process


def text_of(path, kind='x509'):
    """`openssl <x509|req> -text` of a file as a string."""
    return openssl(kind, '-in', path, '-noout', '-text').stdout.decode('utf-8', 'replace')


def make_key(path):
    openssl('genpkey', '-algorithm', 'EC', '-pkeyopt', 'ec_paramgen_curve:P-256', '-out', path)


def make_csr(key, csr, common_name, extensions=None, subject_extra=''):
    """A request signed by `key`; `extensions` are lines of a `[ext]` section the request asks for (a member may ask for anything)."""
    config = Path(str(csr) + '.cnf')
    body = '[req]\ndistinguished_name = dn\nprompt = no\n%s[dn]\nCN = %s\n%s\n' % (
        'req_extensions = ext\n' if extensions else '', common_name, subject_extra)
    if extensions:
        body += '[ext]\n' + extensions + '\n'
    config.write_text(body, encoding='utf-8')
    openssl('req', '-new', '-utf8', '-key', key, '-config', config, '-out', csr)


def supports_validity_dates():
    """True when `x509 -req` knows `-not_before` and `-not_after` (OpenSSL 3.4 and later; LibreSSL, including the one of macOS, does not)."""
    if not shutil.which('openssl'):
        return False
    process = openssl('x509', '-help', check=False)
    text = (process.stdout + process.stderr).decode('utf-8', 'replace')
    return '-not_before' in text and '-not_after' in text
