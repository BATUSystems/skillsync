#!/usr/bin/env python3
"""Import graph of `skillsync_workflow` against the package map (`scripts/packages.yaml`): a report of the package boundaries and of
the knowledge that routes to each package.

    python scripts/import_graph.py                                      # Markdown summary on stdout
    python scripts/import_graph.py --json                               # the report as JSON (`schema: 1`) on stdout
    python scripts/import_graph.py --output graph.json --summary graph.md   # both files at once (for CI)
    python scripts/import_graph.py --repo <checkout> --map <packages.yaml>

The sources are only read and parsed with `ast`; nothing of the analysed package is imported.
Edges (one per pair of modules, self-imports left out):
  static   `import` / `from ... import`, absolute or relative, anywhere in the file;
  dynamic  `lazy_module(...)` and `importlib.import_module(...)` whose name is written in the call: a literal, or `__name__` / `__package__`
           with a literal ending (a relative name needs the package argument written the same way). A name that comes from a variable gives
           no edge and is listed as `unresolved` with its file and line, as is a name inside the package that is not a module.
An edge is lazy when at least one of its imports is not a direct statement of the module body (inside a function, lambda,
class, `try`, `if`),
or comes from `lazy_module`. A violating edge goes from a package to one listed lower in the map; it fails the script only for a package
listed in `strict`.
A module belongs to the package whose `modules` match its name; a name written exactly by one package wins over patterns of the others.
`missing_imports` of the report (`{from, module, line}`) lists the relative imports of what does not exist: `from .x import y` without a
module or subpackage `.x`, and `from . import x` where `x` is neither a module nor a name bound on the level of the `__init__` of that
package (assignment, `def`, `class`, `import`; names given only by `__getattr__` or by `import *` do not count). Each one is a failure.
`compat` of the map is a closed list of exceptions, each for one upward edge (`from`, `to`). An entry is honoured only when every import of
the edge runs on use (inside the body of a function or lambda, or through `lazy_module`); an import that runs with the module, one in a
`try`, `if` or class body included, leaves the edge violating. An honoured edge is in no violation and not part of the strongly connected
components; the report lists it under `compat`. An entry that names no upward edge is a failure.
Knowledge (`knowledge` of the report): the records of `docs/domain/index.yaml` and `docs/lessons/index.yaml` of the repository (no layer
lessons) that `paths` give for ONE module file, as `route` would, without the `load: bootstrap` records. Per package: median and maximum
of their bytes (CRLF counted as LF), the file of the maximum, the files over `knowledge.max_bytes` of the map, and the modules that no
record names (a pattern that matches every module does not count). Report only: nothing here changes the exit code.
Exit codes: 0 = report; 1 = a module in no package or in more than one, a relative import of a missing module, a violating edge of a
`strict` package, or a `compat` entry without an upward edge (the report is still written); 2 = unusable input (usage, map, knowledge index, parse error, unwritable output). Standard library and PyYAML."""
import argparse
import ast
import fnmatch
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = 'skillsync_workflow'
MAP_PATH = 'scripts/packages.yaml'
SCHEMA = 1
MAP_VERSION = 1
LAZY_MODULE = 'lazy_module'
IMPORT_MODULE = 'import_module'
KNOWLEDGE_INDEXES = (('docs/domain', 'entries'), ('docs/lessons', 'lessons'))


class InputError(RuntimeError):
    pass


def check_knowledge(path, item):
    """The optional `knowledge` of a package: `sample` (a module name), `expect` (record paths) and `max_bytes` (the budget)."""
    knowledge = item.get('knowledge')
    if knowledge is None:
        return
    expect = knowledge.get('expect') if isinstance(knowledge, dict) else None
    if not (isinstance(knowledge, dict) and isinstance(knowledge.get('sample'), str) and isinstance(expect, list) and expect
            and all(isinstance(record, str) and record for record in expect)
            and type(knowledge.get('max_bytes')) is int and knowledge['max_bytes'] > 0):
        raise InputError(f'{path}: package {item["id"]}: `knowledge` needs `sample` (a module), `expect` (a nonempty list of record paths) '
                         'and `max_bytes` (a positive integer)')


def check_compat(path, compat):
    """The optional `compat`: a list of `{from, to}` module names (as in the report), no pair twice."""
    if not (isinstance(compat, list)
            and all(isinstance(entry, dict) and set(entry) == {'from', 'to'} and all(isinstance(name, str) and name for name in entry.values())
                    for entry in compat)
            and len({(entry['from'], entry['to']) for entry in compat}) == len(compat)):
        raise InputError(f'{path}: `compat` must be a list of mappings with the module names `from` and `to`, each pair once')


def load_map(path):
    """`{'strict': [ids], 'compat': [{'from': ..., 'to': ...}], 'packages': [{'id': ..., 'modules': [patterns], 'knowledge': {...}}]}`;
    `compat` and `knowledge` are optional."""
    try:
        data = yaml.safe_load(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
        raise InputError(f'cannot read the map {path}: {error}')
    if not isinstance(data, dict) or data.get('version') != MAP_VERSION:
        raise InputError(f'{path}: a mapping with `version: {MAP_VERSION}` is required')
    packages = data.get('packages')
    if not isinstance(packages, list) or not packages:
        raise InputError(f'{path}: `packages` must be a nonempty list')
    ids = []
    for item in packages:
        if not isinstance(item, dict) or not isinstance(item.get('id'), str) or not item['id']:
            raise InputError(f'{path}: every package needs an `id`')
        patterns = item.get('modules')
        if not isinstance(patterns, list) or not patterns or not all(isinstance(pattern, str) and pattern for pattern in patterns):
            raise InputError(f'{path}: package {item["id"]}: `modules` must be a nonempty list of names or patterns')
        if item['id'] in ids:
            raise InputError(f'{path}: package id {item["id"]} is used twice')
        check_knowledge(path, item)
        ids.append(item['id'])
    strict = data.get('strict', [])
    if not isinstance(strict, list) or not all(isinstance(name, str) and name in ids for name in strict):
        raise InputError(f'{path}: `strict` must be a list of package ids')
    compat = data.get('compat', [])
    check_compat(path, compat)
    return {'strict': strict, 'compat': compat, 'packages': packages}


def short(name):
    """The name used in the map and in the report: relative to the package, which itself is `__init__`."""
    return '__init__' if name == PACKAGE else name[len(PACKAGE) + 1:]


def find_modules(repo):
    """`{dotted name: path}` of every Python file of the package."""
    root = Path(repo) / PACKAGE
    if not root.is_dir():
        raise InputError(f'{root} is not a directory')
    found = {}
    for file in sorted(root.rglob('*.py')):
        parts = file.relative_to(repo).with_suffix('').parts
        found['.'.join(parts[:-1] if parts[-1] == '__init__' else parts)] = file
    return found


def inside(name):
    return name == PACKAGE or name.startswith(PACKAGE + '.')


def relative_source(node, package):
    """The module a `from` statement with leading dots reads from, or None when the dots go above the analysed package."""
    base = package.split('.')
    if node.level > len(base):
        return None
    return '.'.join(base[:len(base) - (node.level - 1)] + ([node.module] if node.module else []))


def bound_names(tree):
    """Names a module binds on its own level (`if`, `try`, `with` and loops included; function and class bodies not)."""
    names, pending = set(), list(tree.body)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
            continue
        if isinstance(node, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            continue
        if isinstance(node, ast.AnnAssign) and node.value is None:
            continue
        if isinstance(node, ast.Import):
            names.update(alias.asname or alias.name.split('.')[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            own = node.level == 1 and not node.module   # `from . import x` in an `__init__` cannot be what makes `x` exist
            names.update(alias.asname or alias.name for alias in node.names if not (own and alias.asname in (None, alias.name)))
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        pending.extend(ast.iter_child_nodes(node))
    return names


def missing_targets(node, package, modules, bound):
    """What a relative `from ... import` statement names and does not exist; `bound` is `{package: names of its __init__}`."""
    if not node.level:
        return []
    source = relative_source(node, package)
    if source is None:
        dots = '.' * node.level
        return [dots + node.module] if node.module else [dots + alias.name for alias in node.names]

    def exists(name):
        return name in modules or any(module.startswith(name + '.') for module in modules)   # a namespace package has no file

    if node.module:
        return [] if exists(source) else [short(source)]
    return [short(f'{source}.{alias.name}') for alias in node.names
            if alias.name != '*' and not exists(f'{source}.{alias.name}') and alias.name not in bound.get(source, ())]


def static_targets(node, package, modules):
    """Modules named by an `import` or `from ... import` statement of a file whose package is `package`."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names if alias.name in modules]
    if node.level:
        base = package.split('.')
        base = base[:len(base) - (node.level - 1)] if node.level > 1 else base
        source = '.'.join(base + ([node.module] if node.module else []))
    else:
        source = node.module or ''
    if not inside(source):
        return []
    targets = (f'{source}.{alias.name}' for alias in node.names)
    return [target for target in (item if item in modules else source for item in targets) if target in modules]


def written_text(node, dunders):
    """The value of an expression made of literals and `__name__` / `__package__`, or None when anything else takes part."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.Name):
        return dunders.get(node.id)
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.FormattedValue):
                if value.conversion != -1 or value.format_spec is not None or not isinstance(value.value, ast.Name):
                    return None
                value = value.value
            parts.append(written_text(value, dunders))
        return None if None in parts else ''.join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = written_text(node.left, dunders), written_text(node.right, dunders)
        return None if left is None or right is None else left + right
    return None


def argument(call, position, keyword):
    if len(call.args) > position:
        return call.args[position]
    return next((item.value for item in call.keywords if item.arg == keyword), None)


def dynamic_name(call, kind, dunders):
    """The absolute module name a `lazy_module` / `import_module` call writes out, or None."""
    expression = argument(call, 0, 'name')
    if expression is None or isinstance(expression, ast.Name):   # a bare `__name__` is not "a name with a literal ending"
        return None
    name = written_text(expression, dunders)
    if name is None or not name.startswith('.'):
        return name
    anchor = argument(call, 1, 'package') if kind == IMPORT_MODULE else None
    package = None if anchor is None else written_text(anchor, dunders)
    if not package:
        return None
    level = len(name) - len(name.lstrip('.'))
    base = package.split('.')
    if level > len(base):
        return None
    return '.'.join(base[:len(base) - (level - 1)] + ([name[level:]] if name[level:] else []))


def loader_names(tree):
    """`{local name: kind}` of the dynamic loaders, `from importlib import import_module as x` included."""
    names = {LAZY_MODULE: LAZY_MODULE, IMPORT_MODULE: IMPORT_MODULE}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name in (LAZY_MODULE, IMPORT_MODULE):
                    names[alias.asname or alias.name] = alias.name
    return names


def call_kind(call, names):
    if isinstance(call.func, ast.Name):
        return names.get(call.func.id)
    if isinstance(call.func, ast.Attribute) and call.func.attr in (LAZY_MODULE, IMPORT_MODULE):
        return call.func.attr
    return None


def build_graph(repo):
    """`{'edges': {(source, target): lazy}, 'at_import': {(source, target)}, 'lines': {module: n}, 'unresolved': [...],
    'missing_imports': [...]}` with dotted module names; `at_import` holds the edges with at least one import that runs while the source
    module is imported; `missing_imports` uses the short names of the report."""
    modules = find_modules(repo)
    edges, at_import, lines, unresolved, missing, trees = {}, set(), {}, [], [], {}

    def add(source, target, lazy, on_use):
        if source != target:
            edges[(source, target)] = edges.get((source, target), False) or lazy
            if not on_use:
                at_import.add((source, target))

    for name, file in modules.items():
        relative = file.relative_to(repo).as_posix()
        try:
            text = file.read_text(encoding='utf-8-sig')
            tree = ast.parse(text, filename=relative)
        except (OSError, SyntaxError, ValueError) as error:   # UnicodeDecodeError is a ValueError
            raise InputError(f'cannot parse {relative}: {error}')
        lines[name] = len(text.splitlines())
        trees[name] = tree
        package = name if file.name == '__init__.py' else name.rsplit('.', 1)[0]
        dunders = {'__name__': name, '__package__': package}
        loaders = loader_names(tree)
        top_statements = {id(node) for node in tree.body}
        bodies = [item for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
                  for item in (node.body if isinstance(node.body, list) else [node.body])]
        in_function = {id(node) for item in bodies for node in ast.walk(item)}
        direct_calls = set()   # calls evaluated by a direct statement of the module body
        for statement in tree.body:
            if isinstance(statement, (ast.Expr, ast.Assign, ast.AnnAssign)):
                inner = list(ast.walk(statement))
                deferred = {id(node) for item in inner if isinstance(item, ast.Lambda) for node in ast.walk(item.body)}
                direct_calls.update(id(node) for node in inner if id(node) not in deferred)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for target in static_targets(node, package, modules):
                    add(name, target, id(node) not in top_statements, id(node) in in_function)
                continue
            kind = call_kind(node, loaders) if isinstance(node, ast.Call) else None
            if kind is None:
                continue
            target = dynamic_name(node, kind, dunders)
            if target is not None and not inside(target):
                continue
            if target in modules:
                add(name, target, kind == LAZY_MODULE or id(node) not in direct_calls, kind == LAZY_MODULE or id(node) in in_function)
            else:
                unresolved.append({'file': relative, 'line': node.lineno, 'expression': ast.unparse(node)})
    packages = {name for name, file in modules.items() if file.name == '__init__.py'}
    bound = {name: bound_names(trees[name]) for name in packages}
    for name, tree in trees.items():
        package = name if name in packages else name.rsplit('.', 1)[0]
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                missing += [{'from': short(name), 'module': target, 'line': node.lineno}
                            for target in missing_targets(node, package, modules, bound)]
    return {'edges': edges, 'at_import': at_import, 'lines': lines, 'unresolved': sorted(unresolved, key=lambda item: (item['file'], item['line'])),
            'missing_imports': sorted(missing, key=lambda item: (item['from'], item['line'], item['module']))}


def components(nodes, edges):
    """Strongly connected components (Tarjan, without recursion)."""
    targets = {node: [] for node in nodes}
    for source, target in sorted(edges):
        targets[source].append(target)
    index, low, stack, on_stack, found = {}, {}, [], set(), []
    for start in sorted(targets):
        if start in index:
            continue
        work = [(start, 0)]
        while work:
            node, position = work.pop()
            if position == 0:
                index[node] = low[node] = len(index)
                stack.append(node)
                on_stack.add(node)
            for offset in range(position, len(targets[node])):
                target = targets[node][offset]
                if target not in index:
                    work.append((node, offset + 1))
                    work.append((target, 0))
                    break
                if target in on_stack:
                    low[node] = min(low[node], index[target])
            else:
                if low[node] == index[node]:
                    component = []
                    while not component or component[-1] != node:
                        component.append(stack.pop())
                        on_stack.discard(component[-1])
                    found.append(component)
                if work:
                    parent = work[-1][0]
                    low[parent] = min(low[parent], low[node])
    return found


def assign(modules, packages):
    """`(module -> package id, unassigned, duplicated, unused patterns)`; a name written exactly by one package wins over the patterns of
    others; a module in two packages keeps the first one for the report."""
    owner, unassigned, duplicated, used = {}, [], [], set()
    for module in sorted(modules):
        hits = []
        for package in packages:
            matched = [pattern for pattern in package['modules'] if fnmatch.fnmatchcase(short(module), pattern)]
            used.update((package['id'], pattern) for pattern in matched)
            if matched:
                hits.append(package['id'])
        exact = [package['id'] for package in packages if short(module) in package['modules']]
        if len(exact) == 1:
            hits = exact
        if not hits:
            unassigned.append(short(module))
            continue
        owner[module] = hits[0]
        if len(hits) > 1:
            duplicated.append({'module': short(module), 'packages': hits})
    unused = [{'package': package['id'], 'pattern': pattern} for package in packages for pattern in package['modules']
              if (package['id'], pattern) not in used]
    return owner, unassigned, duplicated, unused


def matches(path, patterns):
    """The rule of `route` (`skillsync_workflow.common.matches`; copied because the analysed package is never imported, a test compares both)."""
    return any(fnmatch.fnmatchcase(path, pattern) or (pattern.startswith('**/') and fnmatch.fnmatchcase(path, pattern[3:])) for pattern in patterns)


def load_records(repo):
    """The records of the repository's knowledge indexes: `{'path', 'paths', 'bootstrap', 'bytes'}`; a missing index gives none."""
    records = []
    for directory, key in KNOWLEDGE_INDEXES:
        index = Path(repo) / directory / 'index.yaml'
        if not index.exists():
            continue
        try:
            data = yaml.safe_load(index.read_text(encoding='utf-8-sig'))
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
            raise InputError(f'cannot read the knowledge index {directory}/index.yaml: {error}')
        entries = data.get(key, []) if isinstance(data, dict) else None
        if not isinstance(entries, list):
            raise InputError(f'{directory}/index.yaml: a mapping with the list `{key}` is required')
        for entry in entries:
            name = entry.get('path') if isinstance(entry, dict) else None
            patterns = entry.get('paths', []) if isinstance(entry, dict) else None
            if not isinstance(name, str) or Path(name).is_absolute() or '..' in Path(name).parts \
                    or not isinstance(patterns, list) or not all(isinstance(pattern, str) for pattern in patterns):
                raise InputError(f'{directory}/index.yaml: every record needs a relative `path` and `paths` as a list of texts')
            try:
                size = len((Path(repo) / directory / name).read_bytes().replace(b'\r\n', b'\n'))
            except OSError as error:
                raise InputError(f'cannot read the record {directory}/{name}: {error}')
            records.append({'path': f'{directory}/{name}', 'paths': patterns, 'bootstrap': entry.get('load') == 'bootstrap', 'bytes': size})
    return records


def knowledge_report(repo, packages, owner, lines):
    """Bytes of knowledge per module file, budget excesses and the modules no record names, package by package."""
    files = {name: path.relative_to(repo).as_posix() for name, path in find_modules(repo).items()}
    records = [record for record in load_records(repo) if not record['bootstrap']]
    general = {pattern for record in records for pattern in record['paths'] if all(matches(file, [pattern]) for file in files.values())}
    result, covered_total = [], 0
    for package in packages:
        own = sorted((name for name in files if owner.get(name) == package['id']), key=files.get)
        cost, without = {}, []
        for name in own:
            cost[files[name]] = sum(record['bytes'] for record in records if matches(files[name], record['paths']))
            if not any(matches(files[name], [pattern for pattern in record['paths'] if pattern not in general]) for record in records):
                without.append(short(name))
        covered_total += len(own) - len(without)
        setting = package.get('knowledge')
        budget = setting['max_bytes'] if setting else None
        worst = max(cost, key=cost.get, default=None)
        largest = max(own, key=lambda name: lines[name], default=None)
        result.append({'id': package['id'], 'modules': len(own), 'modules_with_record': len(own) - len(without),
                       'budget': budget, 'median_bytes': int(statistics.median(cost.values())) if cost else 0,
                       'max_bytes': cost[worst] if worst else 0, 'max_file': worst,
                       'over_budget': [{'file': file, 'bytes': size} for file, size in cost.items() if budget is not None and size > budget],
                       'without_record': without,
                       'sample': setting['sample'] if setting else None,
                       'sample_in_package': setting['sample'] in {short(name) for name in own} if setting else None,
                       'largest_module': short(largest) if largest else None})
    return {'modules': len(owner), 'modules_with_record': covered_total, 'packages': result}


def build_report(repo, package_map):
    graph = build_graph(repo)
    edges, lines = graph['edges'], graph['lines']
    packages, strict = package_map['packages'], package_map['strict']
    owner, unassigned, duplicated, unused = assign(lines, packages)
    rank = {package['id']: position for position, package in enumerate(packages)}
    upward = {(short(source), short(target)): (source, target) for source, target in edges
              if source in owner and target in owner and rank[owner[target]] > rank[owner[source]]}
    exempt, refused, stale = set(), [], []
    for entry in package_map['compat']:
        edge = upward.get((entry['from'], entry['to']))
        if edge is None:
            stale.append(entry)
        elif edge in graph['at_import']:
            refused.append(entry)
        else:
            exempt.add(edge)
    cycles = [component for component in components(lines, [edge for edge in edges if edge not in exempt]) if len(component) > 1]
    largest = max(cycles, key=lambda item: (len(item), sum(lines[name] for name in item), sorted(item)), default=[])
    component_lines = sum(lines[name] for name in largest)

    def described(source, target):
        return {'from': short(source), 'to': short(target), 'from_package': owner[source], 'to_package': owner[target], 'lazy': edges[(source, target)]}

    violations = [described(*edge) for edge in sorted(upward.values()) if edge not in exempt]
    pairs = Counter((item['from_package'], item['to_package']) for item in violations)

    sizes = []
    for package in packages:
        own = [name for name in lines if owner.get(name) == package['id']]
        cyclic = [name for name in own if name in largest]
        cyclic_lines = sum(lines[name] for name in cyclic)
        sizes.append({'id': package['id'], 'modules': len(own), 'lines': sum(lines[name] for name in own),
                      'component_modules': len(cyclic), 'component_lines': cyclic_lines,
                      'component_share': round(cyclic_lines / component_lines, 4) if component_lines else 0.0})

    return {
        'schema': SCHEMA,
        'modules': len(lines),
        'edges': len(edges),
        'lazy_edges': sum(edges.values()),
        'largest_component': {'modules': len(largest), 'lines': component_lines, 'names': sorted(short(name) for name in largest)},
        'violation_count': len(violations),
        'violations_by_pair': [{'from_package': source, 'to_package': target, 'count': count}
                               for (source, target), count in sorted(pairs.items(), key=lambda item: (-item[1], rank[item[0][0]], rank[item[0][1]]))],
        'violations': violations,
        'compat': [described(*edge) for edge in sorted(exempt)],
        'refused_compat': refused,
        'unused_compat': stale,
        'packages': sizes,
        'unresolved': graph['unresolved'],
        'missing_imports': graph['missing_imports'],
        'strict': strict,
        'strict_violation_count': sum(item['from_package'] in strict for item in violations),
        'unassigned': unassigned,
        'duplicated': duplicated,
        'unused_patterns': unused,
        'knowledge': knowledge_report(repo, packages, owner, lines),
    }


def problems(report):
    """The hard failures (exit 1), one message per line."""
    found = [f'module {name} is in no package: add it to {MAP_PATH}' for name in report['unassigned']]
    found += [f'module {item["module"]} is in more than one package ({", ".join(item["packages"])}): leave it in one in {MAP_PATH}'
              for item in report['duplicated']]
    found += [f'module {item["from"]} (line {item["line"]}) imports {item["module"]}, which does not exist' for item in report['missing_imports']]
    refused = {(entry['from'], entry['to']) for entry in report['refused_compat']}
    found += [f'strict package {item["from_package"]}: {item["from"]} imports {item["to"]} ({item["to_package"]})' + (' lazily' if item['lazy'] else '')
              + ('; a compat entry covers only imports that run on use' if (item['from'], item['to']) in refused else '')
              for item in report['violations'] if item['from_package'] in report['strict']]
    found += [f'compat entry {entry["from"]} -> {entry["to"]} matches no upward edge: remove it from {MAP_PATH}' for entry in report['unused_compat']]
    return found


def summary(report):
    component = report['largest_component']
    out = ['## Import graph of skillsync_workflow', '',
           f'- modules: {report["modules"]}',
           f'- import edges: {report["edges"]} (lazy: {report["lazy_edges"]})',
           f'- largest strongly connected component: {component["modules"]} modules, {component["lines"]} lines',
           f'- violating edges: {report["violation_count"]}',
           f'- strict packages: {", ".join(report["strict"]) or "none"}',
           f'- compat edges (outside the violations and the component): {len(report["compat"])}',
           *[f'  - {item["from"]} -> {item["to"]} ({item["from_package"]} -> {item["to_package"]})' for item in report['compat']],
           '', '| Package | Modules | Lines | In the component (modules) | In the component (lines) | Share of the component |',
           '|---|---|---|---|---|---|']
    out += [f'| {item["id"]} | {item["modules"]} | {item["lines"]} | {item["component_modules"]} | {item["component_lines"]} | {item["component_share"]:.1%} |'
            for item in report['packages']]
    out += ['', '| From package | To package | Violating edges |', '|---|---|---|']
    out += [f'| {item["from_package"]} | {item["to_package"]} | {item["count"]} |' for item in report['violations_by_pair']]
    out += ['', f'Unresolved dynamic imports (no edge): {len(report["unresolved"])}', '']
    out += [f'- `{item["file"]}:{item["line"]}`: `{item["expression"]}`' for item in report['unresolved']]
    knowledge = report['knowledge']
    out += ['', '## Knowledge per package (bytes of the records one module file routes to)', '',
            f'Modules named by a record: {knowledge["modules_with_record"]} of {knowledge["modules"]}', '',
            '| Package | Budget | Median | Maximum | File of the maximum | Over budget | Without a record |', '|---|---|---|---|---|---|---|']
    out += [f'| {item["id"]} | {item["budget"] if item["budget"] is not None else "none"} | {item["median_bytes"]} | {item["max_bytes"]} | '
            f'{item["max_file"] or "none"} | {len(item["over_budget"])} | {len(item["without_record"])} |' for item in knowledge['packages']]
    out += ['']
    out += [f'- over budget ({item["id"]}): `{excess["file"]}` {excess["bytes"]} > {item["budget"]}'
            for item in knowledge['packages'] for excess in item['over_budget']]
    out += [f'- without a record ({item["id"]}): {", ".join(item["without_record"])}' for item in knowledge['packages'] if item['without_record']]
    out += [f'- the sample of {item["id"]} ({item["sample"]}) is not a module of the package'
            for item in knowledge['packages'] if item['sample_in_package'] is False]
    out += [f'- the sample of {item["id"]} ({item["sample"]}) is no longer its largest module ({item["largest_module"]})'
            for item in knowledge['packages'] if item['sample_in_package'] and item['sample'] != item['largest_module']]
    failed = problems(report)
    if failed:
        out += ['', '### Failures', ''] + [f'- {message}' for message in failed]
    return '\n'.join(out).rstrip() + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description='Import graph of skillsync_workflow against the package map.')
    parser.add_argument('--repo', default=str(ROOT), help='repository root (default: the checkout of this script)')
    parser.add_argument('--map', help=f'package map (default: <repo>/{MAP_PATH})')
    parser.add_argument('--json', action='store_true', help='print the report as JSON instead of the summary')
    parser.add_argument('--output', help='also write the JSON report to this file')
    parser.add_argument('--summary', help='also write the Markdown summary to this file')
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', newline='\n')
    repo = Path(args.repo)
    try:
        report = build_report(repo, load_map(args.map or repo / MAP_PATH))
        text = json.dumps(report, ensure_ascii=False, indent=1) + '\n'
        for target, content in ((args.output, text), (args.summary, summary(report))):
            if target:
                Path(target).write_text(content, encoding='utf-8', newline='\n')
    except (InputError, OSError) as error:
        print(f'import_graph: {error}', file=sys.stderr)
        return 2
    sys.stdout.write(text if args.json else summary(report))
    failed = problems(report)
    for message in failed:
        print(f'import_graph: {message}', file=sys.stderr)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
