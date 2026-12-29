"""Generates `redact_reference.py` (R-MASK F0): the masking definitions cut out, byte for byte, of the commit `<rev>` of `<repo>`.

    python3 -I tests/make_redact_reference.py <repo> <rev> tests/redact_reference.py

With the `SOURCE_SHA` of the current copy as `<rev>` it gives the same file byte for byte (the history of the commit must be in `<repo>`).
A change of the masking rules on purpose is a new freeze: the decision is written into the plan of that work, and the copy is never edited by
hand. A commit that holds the window sieve cannot be frozen as it is (`_redact` and `_mask_text` call helpers outside `NAMES`): the generator must
first learn to write the pipeline without the sieve and the memory of the scope; listing those helpers would put the sieve into the reference. It fails when a listed name is gone, a name is defined twice, or a copied definition refers to a
name that is not in the output (a new helper in the product: add it to the list)."""
import ast
import builtins
import subprocess
import symtable
import sys

NAMES = {
    'skillsync_workflow/secret_words.py': (
        'SECRET_WORDS SHORT_SECRET_WORDS _REPORT_NAME _CAMEL_PART WORKDIR_NAMES _PATH_VALUE _CODE_START _SPACED_EQUALS _WORD _NEXT_KEY '
        'name_parts secret_key_name harmless_assignment VALUE_PATTERN _COMPOUND_END _PLACE _SHORT_KEY _VALUE short_pairs '
        '_PRIVATE_KEY PRIVATE_KEY_WINDOW mask_private_key_blocks _ESCAPES _LEFT TOKEN_SHAPES _CSI _CSI_MARKS _SEPARATOR_RANGES '
        '_mask_shapes mask_token_shapes').split(),
    'skillsync_workflow/common.py': (
        '_URL_CREDENTIALS _AUTHORIZATION _AUTHORIZATION_DIGEST _BEARER _redact _HTML_PART _HTML_ATTRIBUTE _HTML_BLOCK _HTML_BLOCKS _HTML_ID is_html_field '
        'map_html _hidden_char _crossing_cut _redact_html _FORMAT_HINT _INVISIBLE _HIDDEN_HINT _without_format_characters _mask_text '
        '_secret_spans _joined_spans _mask_secrets _masked_spans _mask_short_pairs _SECRET_KEY_VALUE _mask_value _masked_pair '
        '_RENDER_DROPPED _search_form _kept_positions redact_markdown_source').split(),
}


def git(repo, *arguments):
    return subprocess.run(['git', '-C', repo, *arguments], check=True, capture_output=True, text=True, encoding='utf-8').stdout


def cut(source, wanted):
    """`[(name, kind, text)]` in source order; `text` includes the comment lines directly above the definition."""
    lines = source.split('\n')   # not `splitlines`: the line numbers of `ast` count `\n` only
    found = []
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            name, kind = node.name, 'function'
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name, kind = node.targets[0].id, 'constant'
        else:
            continue
        if name not in wanted:
            continue
        start = node.lineno - 1
        while start and lines[start - 1].startswith('#'):
            start -= 1
        found.append((name, kind, '\n'.join(lines[start:node.end_lineno])))
    missing = set(wanted) - {name for name, _, _ in found}
    if missing or len(found) != len(wanted):
        raise SystemExit(f'missing or repeated definitions: missing {sorted(missing)}, found {len(found)} of {len(wanted)}')
    return found


# the only edit of a copied definition: the environment secrets come from the caller, not from the environment
EDITS = {
    'redact_markdown_source': (('def redact_markdown_source(text):\n', 'def redact_markdown_source(text, secrets):\n'),
                               ('    secrets = masking_secrets()\n', '')),
}


def edited(name, text):
    for old, new in EDITS.get(name, ()):
        if text.count(old) != 1:
            raise SystemExit(f'{name}: the line to edit is not there once: {old!r}')
        text = text.replace(old, new)
    return text


def unresolved(text):
    top = symtable.symtable(text, 'redact_reference', 'exec')
    defined = {symbol.get_name() for symbol in top.get_symbols() if symbol.is_assigned() or symbol.is_imported() or symbol.is_namespace()}
    missing, tables = set(), [top]
    while tables:
        table = tables.pop()
        tables += table.get_children()
        for symbol in table.get_symbols():
            name = symbol.get_name()
            if symbol.is_referenced() and (table is top or symbol.is_global()) and name not in defined and not hasattr(builtins, name):
                missing.add(name)
    return missing


def main(repo, rev, output):
    sha = git(repo, 'rev-parse', rev).strip()
    sections, functions, constants = [], [], []
    for path, wanted in NAMES.items():
        found = cut(git(repo, 'show', f'{sha}:{path}'), wanted)
        sections.append(f'# {"-" * 75} {path}\n\n' + '\n\n\n'.join(edited(name, text) for name, _, text in found))
        for name, kind, _ in found:
            (functions if kind == 'function' else constants).append(f'{path.rsplit("/", 1)[1]}:{name}')
    listed = lambda names: '\n'.join(f'    {name}' for name in names)   # noqa: E731
    header = f'''"""FROZEN, self-contained copy of the masking of `common.redact` from before CORE-2120-RMASK: the reference of the differential tests of
`test_skillsync_redact_differential.py`. Do NOT update it together with the product code: a speed-up must give the same results as this copy.

Source commit: {sha}
Generated by `tests/make_redact_reference.py`; do not edit by hand. The same file, byte for byte:
    python3 -I tests/make_redact_reference.py . {sha} tests/redact_reference.py
A change of the masking rules on purpose is a new freeze (see the generator), with the decision written into the plan of that work; never an
edit of this file.

Copied functions:
{listed(functions)}

Copied constants:
{listed(constants)}

From `skillsync_workflow` it may import only the names of `ALLOWED_PRODUCT_IMPORTS` (constants that R-MASK does not change); a test holds it to
that. The environment secrets are not read here: `redact` and `redact_markdown_source` take them from the caller (the only edit of a copied
definition).
"""
import html
import re
import unicodedata

from skillsync_workflow.common import SECRET_MIN_LENGTH

SOURCE_SHA = '{sha}'
ALLOWED_PRODUCT_IMPORTS = frozenset({{'SECRET_MIN_LENGTH'}})
'''
    tail = '''def redact(value, secrets):
    """`common.redact` with the environment secrets given by the caller."""
    return _redact(value, secrets)
'''
    text = header + '\n\n' + '\n\n\n'.join(sections) + '\n\n\n' + tail
    missing = unresolved(text)
    if missing:
        raise SystemExit(f'the copy refers to names that it does not hold: {sorted(missing)}')
    with open(output, 'w', encoding='utf-8', newline='\n') as stream:
        stream.write(text)
    print(f'{output}: {sha}, {len(functions)} functions, {len(constants)} constants, {text.count(chr(10))} lines')


if __name__ == '__main__':
    main(*sys.argv[1:])
