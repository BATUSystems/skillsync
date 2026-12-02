"""`skillsync resources [path] [--json] [--max N]`: how many more sub-agents the machine can take now (read only, exit code 0).

Sources: the open runs of the log `agents.jsonl` (`agent_runs`) in every run directory of the project, the load of the machine
(`os.getloadavg`; on Windows the busy fraction of the CPU from two samples of `GetSystemTimes`) and the available memory (Linux
`/proc/meminfo`, macOS `vm_stat`, Windows `GlobalMemoryStatusEx`; see `hostmetrics`). The limits are a prudence heuristic of one session, not the cost of a
particular sub-agent, and they are independent of the protocol of the station (`heavy-run.lock`, 10 GiB for heavy runs) and of
`dispatch.max_parallel`.

Known limits of the data: `running` sees only the runs written with `agent-run` in THIS project (it understates the load); `cpu_count`
and the memory readings do not see the cgroup of a container; a source that fails is `null` (it limits nothing and `reason` says so);
the Windows CPU sample is one short window (more jumpy than a one-minute load average, no run queue depth); the hook of the session
(`plan-fresh`) takes no CPU sample.

The limit of the sub-agents and of the writers is soft and configurable (`limits.py`): `--max` > `workflow.limits` of the manifest >
`limits` of the machine config > 5 and 2; the report names the source (`limitSource`) and carries the warnings about wrong values.

The function `collect` is pure over injected sources (`load`, `mem`, `cpus`, `now`, `busy`, `limits`), so the tests need no real machine.
"""
import argparse
import json
import math
import os
import platform
from datetime import datetime, timedelta
from pathlib import Path

from . import agent_runs, hostmetrics, i18n, limits as limits_config
from .common import read_project

SCHEMA = 1
DEFAULT_MAX = limits_config.DEFAULT_SUBAGENTS
MAX_ALLOWED = limits_config.MAX_SUBAGENTS   # `--max` is 1..16: the soft limit of the sub-agents of one session (feature skill)
STALE_MINUTES = 90         # an open run older than this is abandoned (a session died without `agent-run end`)
LOAD_PER_CPU = 0.75        # byLoad = floor(0.75 * cpus - load1): one core per sub-agent, a quarter kept for the rest
MEMORY_RESERVE_MIB = 3072  # kept free for the machine and the session itself
MEMORY_PER_AGENT_MIB = 1024  # byMemory = floor((MemAvailable - reserve) / per agent)


def read_load1():
    """Load average of the last minute, or None (no `os.getloadavg`, e.g. Windows)."""
    try:
        return float(os.getloadavg()[0])
    except (AttributeError, OSError):
        return None


def read_mem_available_mib():
    """Available memory in MiB on this system (see `hostmetrics`), or None."""
    return hostmetrics.read_mem_available_mib()


def _now():
    return datetime.now().astimezone()


def open_agent_runs(root, now, max_age_minutes=STALE_MINUTES):
    """Open runs of every `agents.jsonl` of the project: `[{agent, role, step, startedAt}]` in the order of the directories.
    A run without a readable start time (ISO with a zone) or older than `max_age_minutes` (None: no limit) is left out."""
    from .dashboard import parse_iso   # public parser of the status page (an ISO time with a zone)
    base = Path(root) / '.skillsync' / 'runs'
    found = []
    if Path(root, '.skillsync').is_symlink() or base.is_symlink() or not base.is_dir():
        return found
    for directory in sorted(base.iterdir()):
        if directory.is_symlink() or not directory.is_dir():
            continue
        try:
            opened = agent_runs.open_runs(agent_runs.read_events(directory))
        except (OSError, ValueError):
            continue
        for agent, item in opened.items():
            started = parse_iso(item.get('t')) if isinstance(item.get('t'), str) else None
            if started is None:
                continue
            if max_age_minutes is not None and now - started > timedelta(minutes=max_age_minutes):
                continue
            found.append({'agent': agent, 'role': item.get('role'), 'step': item.get('step'), 'startedAt': item.get('t'),
                          '_kind': item.get('kind'), '_run': directory.name, '_started': started})
    return found


def public_runs(items):
    return [{key: value for key, value in item.items() if not key.startswith('_')} for item in items]


def collect(root, max_agents=None, load=read_load1, mem=read_mem_available_mib, cpus=os.cpu_count, now=_now, busy=hostmetrics.SAMPLE,
            limits=None, lang='en'):
    """The `resources` report (`schema: 1`). `load()`, `mem()`, `cpus()`, `now()` are injected sources (a `None` from `load` or
    `mem` means "no data": that limit is `null` and limits nothing). `busy` is the CPU busy fraction 0..1 used when there is no load
    average: `hostmetrics.SAMPLE` (default) takes the real sample only when `load` is the default reader (an injected `load` never
    triggers it), `None` takes no sample (the hook of the session), a function is called.
    `max_agents=None` resolves the limit from the sources (manifest of `root`, machine config; `limits` injects them as
    `{'manifest': raw, 'machine': raw}` and then no file is read); a number is the source `cli` and reads no file.
    `lang`: the language of the texts of `warnings`; English for the JSON (K19), the text output passes the language of the project."""
    if max_agents is not None and (not isinstance(max_agents, int) or isinstance(max_agents, bool) or not 1 <= max_agents <= MAX_ALLOWED):
        raise ValueError(f'--max: a number 1-{MAX_ALLOWED}')
    if limits is None and max_agents is None:
        limits = limits_config.read_sources(root, lang)
    resolved = limits_config.resolve(max_agents, limits, lang)
    max_agents = resolved['subagents']
    count = max(1, int(cpus() or 1))
    load1 = load()
    busy_fraction = None
    if load1 is None and busy is not None:
        if busy is not hostmetrics.SAMPLE:
            busy_fraction = busy()
        elif load is read_load1:
            busy_fraction = hostmetrics.read_cpu_busy()
    available = mem()
    running = public_runs(open_agent_runs(root, now()))
    by_max = max_agents - len(running)
    if load1 is not None:
        by_load = math.floor(LOAD_PER_CPU * count - load1)
    elif busy_fraction is not None:
        by_load = math.floor(LOAD_PER_CPU * count - busy_fraction * count)   # busy cores instead of a run queue
    else:
        by_load = None
    by_memory = None if available is None else math.floor((available - MEMORY_RESERVE_MIB) / MEMORY_PER_AGENT_MIB)
    by = {'byMax': by_max, 'byLoad': by_load, 'byMemory': by_memory}
    known = {name: value for name, value in by.items() if value is not None}
    allowed = max(0, min(known.values()))
    notes = []
    if not running and allowed < 1:
        allowed = 1   # somebody else's load must not stop the work altogether
        notes.append('no sub-agent of ours is running, so one is always allowed')
    binding = [name for name, value in known.items() if value == min(known.values())]
    reason = f"limited by {', '.join(binding)} ({min(known.values())})"
    if by_load is None:
        notes.append('byLoad unknown (no load average and no CPU sample)')
    if by_memory is None:
        notes.append('byMemory unknown (no reading of the available memory)')
    if notes:
        reason += '; ' + '; '.join(notes)
    sources = {'load': 'loadavg' if load1 is not None else ('cpu-sample' if busy_fraction is not None else None),
               'mem': hostmetrics.mem_source() if available is not None and mem is read_mem_available_mib else None}
    return {'schema': SCHEMA, 'host': {'os': platform.system().lower() or 'unknown', 'cpus': count, 'load1': load1, 'cpuBusy': busy_fraction,
                                       'memAvailableMiB': available, 'sources': sources},
            'running': running, 'max': max_agents, 'writers': resolved['writers'], 'limitSource': resolved['source'],
            'warnings': resolved['warnings'], 'allowed': allowed, 'limits': by, 'reason': reason}


def render(report):
    host = report['host']
    if host['load1'] is not None:
        load = f"load1 {host['load1']:.2f}"
    elif host['cpuBusy'] is not None:
        load = f"cpu busy {round(host['cpuBusy'] * 100)}%"
    else:
        load = 'load1 n/a'
    memory = 'n/a' if host['memAvailableMiB'] is None else f"{host['memAvailableMiB']} MiB"
    lines = [f"allowed: {report['allowed']} (max {report['max']}, running {len(report['running'])})",
             f"limit: {report['max']} ({report['limitSource']['subagents']}), writers {report['writers']} ({report['limitSource']['writers']})",
             f"host: {host['os']}, {host['cpus']} cpus, {load}, memory available {memory}",
             'limits: ' + ', '.join(f"{name}={'n/a' if value is None else value}" for name, value in report['limits'].items()),
             f"reason: {report['reason']}"]
    for item in report['running']:
        lines.append(f"running: {item['agent']} {item['role']}" + (f" step {item['step']}" if item['step'] else '') + f" since {item['startedAt']}")
    lines.extend(f'warning: {text}' for text in report['warnings'])
    return '\n'.join(lines)


def project_root(path):
    """The project root of `path`; a path without a manifest is used as it is (the report needs only the run logs)."""
    try:
        return read_project(path)[0]
    except ValueError:
        return Path(path).resolve()


def _max_type(text):
    """Argparse type of `--max`: an integer 1..16 (a usage error, code 2, otherwise); no `choices`, so help and completion stay short."""
    try:
        value = int(text)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError(f'an integer 1-{MAX_ALLOWED}') from None
    if not 1 <= value <= MAX_ALLOWED:
        raise argparse.ArgumentTypeError(f'a number 1-{MAX_ALLOWED}')
    return value


def text_language(path):
    """The language of the text output, read by a person: the machine config key, else the manifest key of the project (`pl`
    without a usable key), else `en` for a path without a project (`i18n.effective_language`)."""
    try:
        manifest = read_project(path)[1]
    except ValueError:
        return i18n.effective_language(with_project=False)[0]
    return i18n.effective_language(manifest)[0]


def cmd_resources(args):
    root = project_root(args.path)
    lang = 'en' if args.json else text_language(args.path)
    report = collect(root, args.max, limits=limits_config.read_sources(root, lang), lang=lang)
    print(json.dumps(report, ensure_ascii=False) if args.json else render(report))
    return 0


def register(subparsers):
    parser = subparsers.add_parser('resources', help='How many more sub-agents fit now (soft limit, load and memory of the machine); read only',
                                   description='Report how many more sub-agents fit now: the limit of the session minus the open runs, bounded by the load and the free memory of the machine. Read only.')
    parser.add_argument('path', nargs='?', default='.', help='project directory (default: .)')
    parser.add_argument('--json', action='store_true', help='print the report as JSON')
    parser.add_argument('--max', type=_max_type, default=None, metavar='N',
                        help=f'limit of sub-agents of this session, 1-{MAX_ALLOWED}; without it the manifest (workflow.limits), '
                             f'the machine config (limits) or {DEFAULT_MAX} applies')
    parser.set_defaults(func=cmd_resources)
