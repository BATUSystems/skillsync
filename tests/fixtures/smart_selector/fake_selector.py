"""Stand-in for `workflow.testing.selector` (TESTSCOPE, tests of `smart-test` and `test-run --selected`).

Every call first writes a marker (JSON: argv, cwd, the path and content of `--files-from`) to `--marker`, so a test proves whether the
selector ran (K7) and what it received ({base}, {files_from}). Then it acts by `--mode`:
pass (contract JSON with `--modules`), exit (valid JSON, exit 2), sleep (spawns a child, writes its pid to `--pid-file`, sleeps),
garbage (not JSON), big (more than 1 MiB of stdout before valid JSON), notpass, uncertain, empty, stderr (pass plus a secret on stderr).
"""
import json
import os
import subprocess
import sys
import time


def option(name, default=None, many=False):
    argv = sys.argv[1:]
    values = []
    for index, item in enumerate(argv):
        if item == name:
            if many:
                rest = argv[index + 1:]
                for value in rest:
                    if value.startswith('--'):
                        break
                    values.append(value)
                return values
            return argv[index + 1] if index + 1 < len(argv) else default
        if item.startswith(name + '='):
            return item.split('=', 1)[1]
    return values if many else default


def main():
    marker = option('--marker')
    files_from = option('--files-from')
    content = None
    if files_from and os.path.isfile(files_from):
        with open(files_from, encoding='utf-8') as handle:
            content = handle.read()
    if marker:
        with open(marker, 'w', encoding='utf-8') as handle:
            json.dump({'argv': sys.argv[1:], 'cwd': os.getcwd(), 'files_from': files_from, 'files_from_content': content}, handle)
    mode = option('--mode', 'pass')
    names = option('--modules', many=True) or ['tests.test_a']
    modules = [{'name': name, 'reasons': ['changed']} for name in names]
    if mode == 'sleep':
        pid_file = option('--pid-file')
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        if pid_file:
            with open(pid_file, 'w', encoding='utf-8') as handle:
                handle.write(str(child.pid))
        time.sleep(60)
        return 0
    if mode == 'garbage':
        print('this is not json {')
        return 0
    if mode == 'big':
        sys.stdout.write(' ' * (1024 * 1024 + 4096))
        print(json.dumps({'status': 'PASS', 'modules': modules, 'uncertain': False}))
        return 0
    if mode == 'stderr':
        secret = 'ghp_' + 'A1b2C3d4' * 5   # assembled at run time (no token literal in the repository)
        print('STDERR-MARK-7f3a password=' + 'Abcdefgh' + '123 token ' + secret, file=sys.stderr)
    status = 'FAIL' if mode == 'notpass' else 'PASS'
    payload = {'status': status, 'modules': [] if mode == 'empty' else modules, 'uncertain': mode == 'uncertain'}
    print(json.dumps(payload))
    return 2 if mode == 'exit' else 0


if __name__ == '__main__':
    sys.exit(main())
