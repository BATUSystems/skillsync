"""Stand-in for the test command of the `narrows` check (full: its `argv`; narrowed: `run_argv` + module names).

`--record PATH` gets JSON: the remaining arguments (the module names), cwd and, with `--lock-resource R`, whether the resource lock of
`quality._locks` for R is held by someone else at this moment (`locked`/`free`; POSIX only, else `unknown`). `--sleep S` waits before the
summary. The output is the unittest summary, so the run has a count of executed tests.
"""
import hashlib
import json
import os
import sys
import tempfile
import time


def lock_state(resource):
    if os.name == 'nt':
        return 'unknown'
    import fcntl
    path = os.path.join(tempfile.gettempdir(), 'skillsync-resource-locks', hashlib.sha256(resource.encode()).hexdigest() + '.lock')
    if not os.path.exists(path):
        return 'free'
    with open(path, 'a+') as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 'locked'
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    return 'free'


def main():
    argv = sys.argv[1:]
    record, sleep, resource, names = None, 0.0, None, []
    index = 0
    while index < len(argv):
        item = argv[index]
        if item == '--record':
            record, index = argv[index + 1], index + 2
        elif item == '--sleep':
            sleep, index = float(argv[index + 1]), index + 2
        elif item == '--lock-resource':
            resource, index = argv[index + 1], index + 2
        else:
            names.append(item)
            index += 1
    state = lock_state(resource) if resource else None
    if record:
        with open(record, 'w', encoding='utf-8') as handle:
            json.dump({'names': names, 'cwd': os.getcwd(), 'lock': state}, handle)
    if sleep:
        time.sleep(sleep)
    count = max(1, len(names))
    print(f'Ran {count} tests in 0.01s')
    print('OK')
    return 0


if __name__ == '__main__':
    sys.exit(main())
