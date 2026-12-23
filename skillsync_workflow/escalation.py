"""The optional manifest key `workflow.escalation` and the `escalate` command (CORE-2110-ESCALATE).

Validation and reading of the key (`validate_escalation`, `escalation_rules`, `escalation_info`), the choice of a rule
(`choose_rule`), the stop after `STOP_AFTER` failures (`is_stop`) and the command `skillsync escalate` (`cmd_escalate`,
`register`), which counts the failed attempts of a step in the records of a run (`runs.step_failures`).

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
import sys

KEY = 'workflow.escalation'
EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')
RULE_KEYS = ('role', 'cause_key', 'after', 'model', 'effort')
MIN_AFTER = 2
STOP_AFTER = 3   # `library/skills/feature/SKILL.md`: stop after 3 failed cycles
CAUSE_KEY_RE = re.compile(r'[a-z0-9][a-z0-9-]{0,47}')
# a model name as hosts write it (`opus`, `claude-opus-5-5`, `opus[1m]`, `org/model:tag`): no `;` (the Cockpit splits a line there), no space, bounded
MODEL_RE = re.compile(r'[A-Za-z0-9._:/\[\]-]{1,100}')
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
    if 'model' in rule and (not isinstance(rule['model'], str) or not MODEL_RE.fullmatch(rule['model'])):
        errors.append(f'{where}.model: must match [A-Za-z0-9._:/[]-]{{1,100}}')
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


def stop_after(rules, role=None, cause_key=None):
    """The number of failures at which a step stops: `max(STOP_AFTER, 1 + the largest after)` of the rules that match `role` and
    `cause_key` (decision of 22.12 11:54). A rule `after: n` pays for attempt n+1, so it lifts the ceiling to n+1 and no further:
    the ceiling stays finite. Without a matching rule (or with `after: 2` only) the step stops at `STOP_AFTER` failures."""
    afters = [rule['after'] for rule in rules
              if (rule.get('role') is None or rule['role'] == role)
              and (rule.get('cause_key') is None or rule['cause_key'] == cause_key)]
    return max([STOP_AFTER] + [after + 1 for after in afters])


def is_stop(rules, failures, closed_pass, role=None, cause_key=None):
    """True when the step is not closed with PASS (its last record) and has `stop_after(...)` failures or more."""
    return not closed_pass and failures >= stop_after(rules, role, cause_key)


def _note_line(lang, step, failures, cause_key, rule, stop):
    """The `--note` line in the language of the project (catalog keys `escalation.*`): `eskalacja: <step> próba <n> (<key>) -> <action>`."""
    from . import i18n
    if stop:   # no `;`: the status page splits a line into segments at `;`
        action = 'stop'
    elif rule is None:
        action = i18n.t(lang, 'escalation.noChange')
    else:
        parts = []
        if rule['model'] is not None:
            parts.append(f"model={rule['model']}")
        if rule['effort'] is not None:
            parts.append(f"effort={rule['effort']}")
        action = ' '.join(parts)
    head = i18n.t(lang, 'escalation.note', step=step, attempt=failures + 1, cause=cause_key or i18n.t(lang, 'escalation.noKey'))
    return f'{head} -> {action}'   # the arrow stays out of the catalog: its values carry no `<` or `>`


def cmd_escalate(args):
    from . import runs   # lazy: `runs` is a heavy import and the other light commands must not load it
    from .common import read_project
    root, manifest = read_project(args.path, getattr(args, 'manifest', None))
    info = escalation_info(manifest)
    try:
        step = runs._slug(args.step, '--step')
        run_id = runs._slug(args.run, '--run')
        if info.get('error'):
            raise ValueError(info['error'])
        records = runs.read_run_records(root, run_id)
        counts = runs.step_failures(records, step)
        if info['enabled'] and not records:   # without the key the command is off: NOT_RUN and exit 0, whatever the records
            raise ValueError(f'No records of run {run_id}')
        if info['enabled'] and not counts['records']:
            raise ValueError(f'No records of step {step} in run {run_id}')
        note_path = runs._note_path(root, run_id) if args.note and info['enabled'] else None
    except ValueError as error:
        return _blocked(args, {'step': args.step, 'role': args.role}, str(error))
    result = {'status': 'NOT_RUN', 'enabled': False, 'step': step, 'role': args.role}
    rules = info['rules']
    index, rule = choose_rule(rules, counts['failures'], args.role, counts['cause_key']) if rules else (None, None)
    stop = is_stop(rules, counts['failures'], counts['last_status'] == 'PASS', args.role, counts['cause_key'])   # K3: a step closed PASS
    result.update(enabled=info['enabled'], status='PASS' if info['enabled'] else 'NOT_RUN',
                  records=counts['records'], failures=counts['failures'], cause_key=counts['cause_key'],
                  model=rule['model'] if rule else None, effort=rule['effort'] if rule else None,
                  rule=index, stop=stop, noted=False)
    if note_path is not None:
        from . import plan_fresh
        from .i18n import resolve_language
        lang = resolve_language(manifest)[0]   # the project's `language`, `pl` by default (no warning here: `doctor` reports a bad value)
        try:
            note = runs._note_text(_note_line(lang, step, counts['failures'], counts['cause_key'], rule, stop))
            result['noted'], warnings = plan_fresh.append_note(note_path, note, step, counts['last_status'])
        except ValueError as error:
            return _blocked(args, result, str(error))
        if not result['noted']:   # a refused write (UTF-16 file, an OS error) is BLOCKED, as the docs say; the last warning names the cause
            return _blocked(args, result, warnings[-1] if warnings else 'the note was not written')
        for warning in warnings:   # like `checkpoint --note`: the line may be written and still worth a warning
            print(f'skillsync: warning: {runs._redact(warning)}', file=sys.stderr)
    _print(args, result)
    return 0


def _blocked(args, result, reason):
    """BLOCKED (exit 2): a missing run or step, a bad argument or a bad key; with --json as JSON, otherwise the text the other commands print."""
    if not args.json:
        raise ValueError(reason)   # `main` prints `skillsync: <reason>` (redacted) and exits with 2
    _print(args, {**result, 'status': 'BLOCKED', 'enabled': False, 'noted': False, 'reason': reason})
    return 2


def _clean(value):
    """Every string of the result redacted, like `runs._emit`: `--step`, `--role` and the reason are free text of the caller."""
    from .quality import _redact
    if isinstance(value, str):
        return _redact(value)
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_clean(item) for item in value]
    return value


def _print(args, result):
    result = _clean(result)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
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
