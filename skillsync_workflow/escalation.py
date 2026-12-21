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
import re

KEY = 'workflow.escalation'
EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')
RULE_KEYS = ('role', 'cause_key', 'after', 'model', 'effort')
MIN_AFTER = 2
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
