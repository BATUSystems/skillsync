"""Validation and reading of the optional manifest key `workflow.escalation` (CORE-2110-ESCALATE, step E1).

The key is a list of rules that tell an orchestrator which `model` and `effort` to use for the next
sub-agent call of a step that already failed. Like `workflow.ceremony` it is read only from the project
manifest (never from `workflow/defaults.yaml` or `workflow/projects/<slug>.yaml`), so this module takes the
raw manifest and does not use `workflow_config`. A missing key means "off"; this module never changes
generated artifacts and never calls a sub-agent.

Rule keys: `role` (optional, non-empty string), `cause_key` (optional, `[a-z0-9][a-z0-9-]{0,47}`),
`after` (required, integer >= 2), `model` (optional, any non-empty string) and `effort` (optional, one of
`EFFORTS`); at least one of `model` and `effort` must be present.
"""
import json
import re

KEY = 'workflow.escalation'
EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')
RULE_KEYS = ('role', 'cause_key', 'after', 'model', 'effort')
MIN_AFTER = 2
STOP_AFTER = 3   # `library/skills/feature/SKILL.md`: stop after 3 failed cycles
CAUSE_KEY_RE = re.compile(r'[a-z0-9][a-z0-9-]{0,47}')
_MISSING = object()


def _raw_value(manifest):
    section = manifest.get('workflow') if isinstance(manifest, dict) else None
    if not isinstance(section, dict) or 'escalation' not in section:
        return _MISSING
    return section['escalation']


def _is_text(value):
    return isinstance(value, str) and bool(value.strip())


def _rule_errors(index, rule):
    """Readable messages for one rule; they start with the key path and never contain the offending value."""
    where = f'{KEY}[{index}]'
    if not isinstance(rule, dict):
        return [f'{where}: a rule must be a mapping']
    errors = []
    for name in rule:
        if name not in RULE_KEYS:
            errors.append(f'{where}: unknown rule key (allowed: {", ".join(RULE_KEYS)})')
            break
    after = rule.get('after')
    if 'after' not in rule:
        errors.append(f'{where}.after: required (integer >= {MIN_AFTER})')
    elif isinstance(after, bool) or not isinstance(after, int) or after < MIN_AFTER:
        errors.append(f'{where}.after: must be an integer >= {MIN_AFTER}')
    if 'role' in rule and not _is_text(rule['role']):
        errors.append(f'{where}.role: must be a non-empty string')
    if 'cause_key' in rule:
        cause = rule['cause_key']
        if not isinstance(cause, str) or not CAUSE_KEY_RE.fullmatch(cause):
            errors.append(f'{where}.cause_key: must match [a-z0-9][a-z0-9-]{{0,47}}')
    if 'model' in rule and not _is_text(rule['model']):
        errors.append(f'{where}.model: must be a non-empty string')
    if 'effort' in rule:
        effort = rule['effort']
        if not isinstance(effort, str) or effort not in EFFORTS:
            errors.append(f'{where}.effort: must be one of: {", ".join(EFFORTS)} (lowercase)')
    if rule.get('model') is None and rule.get('effort') is None:
        errors.append(f'{where}: at least one of model and effort is required')
    return errors


def validate_escalation(manifest):
    """Return `(errors, warnings)` as lists of readable messages that start with the key path.

    A missing key is fine (feature off). A present key must be a non-empty list of valid rules.
    """
    value = _raw_value(manifest)
    if value is _MISSING:
        return [], []
    if value is None:
        return [f'{KEY}: key present without a value (use a list of rules)'], []
    if not isinstance(value, list):
        return [f'{KEY}: must be a list of rules'], []
    if not value:
        return [f'{KEY}: the list of rules must not be empty (remove the key to turn it off)'], []
    errors = []
    for index, rule in enumerate(value):
        errors.extend(_rule_errors(index, rule))
    return errors, []


def escalation_rules(manifest):
    """Return the rules as normalized dicts in manifest order, or `[]` when the key is absent or invalid.

    Each rule has the keys `role`, `cause_key`, `model`, `effort` (`None` when unset) and `after` (int).
    """
    errors, _ = validate_escalation(manifest)
    value = _raw_value(manifest)
    if errors or value is _MISSING:
        return []
    return [{'role': rule.get('role'), 'cause_key': rule.get('cause_key'), 'after': rule['after'],
             'model': rule.get('model'), 'effort': rule.get('effort')} for rule in value]


def escalation_info(manifest):
    """Return `{enabled, rules[, error]}`; an invalid key gives `enabled: False` and the first message as `error`."""
    errors, _ = validate_escalation(manifest)
    if errors:
        return {'enabled': False, 'rules': [], 'error': errors[0]}
    rules = escalation_rules(manifest)
    return {'enabled': bool(rules), 'rules': rules}


def choose_rule(rules, failures, role=None, cause_key=None):
    """Return `(index, rule)` of the rule that applies after `failures` failed attempts, or `(None, None)`.

    A rule matches when `after <= failures`, its `role` is unset or equals `role` (a rule with a role never matches `role=None`) and
    its `cause_key` is unset or equals `cause_key`. The largest `after` wins; on a tie the later rule in manifest order."""
    best = None
    for index, rule in enumerate(rules):
        if rule['after'] > failures:
            continue
        if rule.get('role') is not None and rule['role'] != role:
            continue
        if rule.get('cause_key') is not None and rule['cause_key'] != cause_key:
            continue
        if best is None or rule['after'] >= best[1]['after']:
            best = (index, rule)
    return best if best else (None, None)


def is_stop(rules, failures, passed, role=None, cause_key=None):
    """True when the step has `STOP_AFTER` failures, no PASS and (with a table) no matching rule reaches `failures` or more."""
    if passed or failures < STOP_AFTER:
        return False
    return not any(rule['after'] >= failures
                   and (rule.get('role') is None or rule['role'] == role)
                   and (rule.get('cause_key') is None or rule['cause_key'] == cause_key)
                   for rule in rules)


def _note_line(step, failures, cause_key, rule, stop):
    if rule is None:
        action = 'bez zmiany'
    else:
        parts = []
        if rule['model'] is not None:
            parts.append(f"model={rule['model']}")
        if rule['effort'] is not None:
            parts.append(f"effort={rule['effort']}")
        action = ' '.join(parts)
    text = f"eskalacja: {step} pr\u00f3ba {failures + 1} ({cause_key or 'bez klucza'}) -> {action}"
    return text + ('; stop' if stop else '')


def cmd_escalate(args):
    from . import runs   # lazy: `runs` is a heavy import and the other light commands must not load it
    from .common import read_project
    root, manifest = read_project(args.path, getattr(args, 'manifest', None))
    try:
        step = runs._slug(args.step, '--step')
        records = runs.read_run_records(root, args.run)
        if not records:
            raise ValueError(f'No records of run {args.run}')
    except ValueError as error:
        return _blocked(args, {'step': args.step, 'role': args.role}, str(error))
    info = escalation_info(manifest)
    result = {'status': 'NOT_RUN', 'enabled': False, 'step': step, 'role': args.role}
    if info.get('error'):
        return _blocked(args, result, info['error'])
    counts = runs.step_failures(records, step)
    if not counts['records']:
        return _blocked(args, result, f'No records of step {step} in run {args.run}')
    rules = info['rules']
    index, rule = choose_rule(rules, counts['failures'], args.role, counts['cause_key']) if rules else (None, None)
    stop = is_stop(rules, counts['failures'], counts['passed'], args.role, counts['cause_key'])
    result.update(enabled=info['enabled'], status='PASS' if info['enabled'] else 'NOT_RUN',
                  records=counts['records'], failures=counts['failures'], cause_key=counts['cause_key'],
                  model=rule['model'] if rule else None, effort=rule['effort'] if rule else None,
                  rule=index, stop=stop, noted=False)
    if args.note and info['enabled']:
        from . import plan_fresh
        note = runs._note_text(_note_line(step, counts['failures'], counts['cause_key'], rule, stop))
        result['noted'] = plan_fresh.append_note(runs._note_path(root, args.run), note, step, counts['last_status'])[0]
    _print(args, result)
    return 0


def _blocked(args, result, reason):
    """BLOCKED (exit 2): a missing run or step, a bad argument or a bad key; with --json as JSON, otherwise the text the other commands print."""
    if not args.json:
        raise ValueError(reason)
    from .quality import _redact
    _print(args, {**result, 'status': 'BLOCKED', 'enabled': False, 'noted': False, 'reason': _redact(reason)})
    return 2


def _print(args, result):
    from .quality import _redact
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    if result['status'] == 'BLOCKED':
        print(f"BLOCKED: {_redact(result['reason'])}")
        return
    first = f"{result['status']}: {result['step']} failures={result['failures']} stop={'yes' if result['stop'] else 'no'}"
    if not result['enabled']:
        print(first + ' (workflow.escalation is off)')
        return
    print(first)
    print(f"rule={result['rule'] if result['rule'] is not None else '-'} model={result['model'] or '-'} effort={result['effort'] or '-'}")


def register(subparsers):
    parser = subparsers.add_parser(
        'escalate', help='Choose the model and effort for the next sub-agent call of a failed step (workflow.escalation)',
        description='Read the records of a run, count the failed attempts of a step and print the model and effort that the rules of '
                    '`workflow.escalation` give for the next attempt, and whether the step should stop. Read only, except --note.')
    parser.add_argument('path', nargs='?', default='.', help='Project directory (default: .)')
    parser.add_argument('--run', required=True, help='Id of the run whose records are read (.skillsync/runs/<run-id>.json)')
    parser.add_argument('--step', required=True, help='Id of the plan step')
    parser.add_argument('--role', help='Role of the sub-agent that will be called (rules with a role match only this role)')
    parser.add_argument('--note', action='store_true', help='Also append one line to .skillsync/runs/<run-id>/checkpoints.md (only when the key is set)')
    parser.add_argument('--json', action='store_true', help='Print the result as indented JSON')
    parser.add_argument('--manifest', metavar='FILE', help='project manifest outside the repository; the project root stays <path>')
    parser.set_defaults(func=cmd_escalate)
