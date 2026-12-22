"""What a session waits for and who: `waiting_items` (the `czeka:` notes, acceptances, retro answers) and the expert questions
(`build_expert_questions`). Moved in M3 (CORE-2110-M3) from `dashboard` so that `plan_fresh` reads them without importing the
status page; `dashboard` imports these names from here."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import time

from . import i18n
from . import protocol_tokens as tokens
from .checkpoint_log import _first_segment_match
from .common import cut_whole, redact
from .doctext import read_inside
from .plan_text import WAIT_NONE, WAIT_RE, WHO_RE


PROTOTYPES_DIR = 'docs/prototypes'

WHO_ROLES = ('acceptor', 'developer', 'expert', 'commenter', 'agent')   # role names; the labels come from the catalog (WHO_ROLE_KEYS)

WHO_ROLE_KEYS = {'acceptor': 'srv.who.acceptor', 'developer': 'srv.who.developer', 'expert': 'srv.who.expert', 'commenter': 'srv.who.commenter',
                 'agent': 'srv.who.agent'}

ACCEPTANCE_HEADS = ('odbiór', 'odbior', 'acceptance')   # the head of `(kto: odbiór)` / `(who: acceptance)`: an acceptor with its own label

WHO_ALIASES = {'akceptujący': 'acceptor', 'akceptujacy': 'acceptor', 'programista': 'developer', 'ekspert': 'expert',
               'komentujący': 'commenter', 'komentujacy': 'commenter', 'odbiór': 'acceptor', 'odbior': 'acceptor',
               'approver': 'acceptor', 'acceptance': 'acceptor'}

STATUS_WAIT_RE = re.compile(r'(?:czeka\s+na|waiting\s+for)\s+(?P<what>[^);,]+)', re.IGNORECASE)

# a retro proposal: YES/NO (TAK/NIE) or P<n>. Linear: the text after a YES is searched only up to the next one
RETRO_ANSWER_RE = re.compile(rf'\b{tokens.token_alternation("yes")}\b(?:(?!\b{tokens.token_alternation("yes")}\b).)*\b{tokens.token_alternation("no")}\b|\bP\d+\b')



def wait_marker(text):
    """Value of the `czeka:` segment of a checkpoint text, or None."""
    match = _first_segment_match(WAIT_RE, text)
    if not match:
        return None
    value = match.group('seg').strip().rstrip('.')
    return None if value.lower() in WAIT_NONE else value



def split_who(value, lang='pl'):
    """`(text without the suffix, who)` for a `czeka:` value: `who` = `{role, login, label}` from `(kto: <role>[ <login>])`, or None
    without a suffix. An unknown role keeps its text as `label` with `role: None` (no error)."""
    match = WHO_RE.search(value)
    if not match:
        return value, None
    clean = value[:match.start()].rstrip()
    words = match.group('who').split()
    if not words or not clean:
        return value, None
    head = words[0].lower()
    role = head if head in WHO_ROLES else WHO_ALIASES.get(head)
    login = ' '.join(words[1:]) or None if role else None
    label = i18n.t(lang, WHO_ROLE_KEYS[role]) if role else ' '.join(words)
    if head in ACCEPTANCE_HEADS:
        label = i18n.t(lang, 'srv.who.acceptance')
    return clean, {'role': role, 'login': login, 'label': label}



def wait_item(what, source, since=None, ctx=None, lang='pl'):
    """Banner entry: what the session waits for, what to do and where the link leads (`doc` or `prototype`)."""
    ctx = ctx or {}
    low = what.lower()
    item = {'what': what, 'source': source, 'since': since, 'action': i18n.t(lang, 'srv.wait.generic', what=what), 'link': None}
    if 'prototyp' in low:   # also "prototype"
        match = re.search(r'prototyp\w*\s+(?P<slug>[A-Za-z0-9][\w.-]*)', what, re.IGNORECASE)
        slug = match.group('slug') if match else ctx.get('slug')
        item.update(action=i18n.t(lang, 'srv.wait.prototype'),
                    link={'kind': 'prototype', 'slug': slug} if slug else None)
    elif 'go plan' in low:
        item.update(action=i18n.t(lang, 'srv.wait.goPlan'),
                    link=ctx.get('spec') and {'kind': 'doc', 'path': ctx['spec']}, word='GO plan', approve='spec')
    elif 'go implement' in low:
        item.update(action=i18n.t(lang, 'srv.wait.goImplement'),
                    link=ctx.get('plan') and {'kind': 'doc', 'path': ctx['plan']}, word='GO implement', approve='plan')
    elif (re.match(r'(odpowied\w*|pytani\w*|answer\w*|question\w*)?\s*Q\d', what, re.IGNORECASE) or 'pytani' in low or 'odpowied' in low
          or 'question' in low or 'answer' in low):
        item.update(action=i18n.t(lang, 'srv.wait.questions', what=what), link=ctx.get('spec') and {'kind': 'doc', 'path': ctx['spec']})
    elif re.fullmatch(r'(CP|CPD)!?', what.strip(), re.IGNORECASE):
        item.update(action=i18n.t(lang, 'srv.wait.cp'),
                    word=what.strip().upper(),
                    approve='cp' if what.strip().upper().startswith('CP') and 'D' not in what.upper() else None)
    elif re.fullmatch(r'READY!?', what.strip(), re.IGNORECASE):
        item.update(action=i18n.t(lang, 'srv.wait.ready'),
                    word=what.strip().upper(), approve='ready')
    elif RETRO_ANSWER_RE.search(what):
        item.update(action=i18n.t(lang, 'srv.wait.retro', what=what))
    return item



def prototypes_root(root):
    """`docs/prototypes` as a directory without a symlink on the way, or None."""
    base = root / PROTOTYPES_DIR
    if base.parent.is_symlink() or base.is_symlink() or not base.is_dir():
        return None
    return base



EXPERT_QUESTIONS_FILE = 'questions.json'

EXPERT_QUESTIONS_MAX_BYTES = 2 * 1024 * 1024  # the server writes up to 1 MiB plus one operation; the margin keeps such a file counted

EXPERT_QUESTION_SLUG = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')

EXPERT_QUESTION_TYPES = ('ask', 'answer', 'comment', 'recorded', 'withdraw')



def _read_questions(path, root=None):
    """`(asked, closed)` of one `questions.json` (`expert-questions/1`), read like the prototype server folds it: `asked` = `{questionId: its
    first `ask` operation}` in order of asking; `closed` = `{questionId: 'answered'|'withdrawn'}` from the first `answer` or `withdraw`
    of it. Operations without id/at/questionId/known type are skipped. None for an unreadable or malformed file."""
    try:
        raw = read_inside(root if root is not None else Path(path).parent, path, EXPERT_QUESTIONS_MAX_BYTES + 1)
    except OSError:
        return None
    if len(raw) > EXPERT_QUESTIONS_MAX_BYTES:
        return None
    try:
        data = json.loads(raw.decode('utf-8-sig'))
    except (ValueError, RecursionError):
        return None
    version = data.get('questionsFormat') if isinstance(data, dict) else None
    operations = data.get('operations') if type(version) is int and version == 1 else None
    if not isinstance(operations, list):
        return None
    usable = [op for op in operations
              if isinstance(op, dict) and isinstance(op.get('id'), str) and isinstance(op.get('at'), str)
              and isinstance(op.get('questionId'), str) and op.get('type') in EXPERT_QUESTION_TYPES]
    asked, closed, seen = {}, {}, set()
    # the same order and de-duplication as the server's fold: operations by (at, id), an `ask` of a question first,
    # an operation whose id was already seen is skipped
    ordered = sorted(usable, key=lambda op: (op['at'], op['id']))
    for op in ordered:
        if op['type'] == 'ask' and op['id'] not in seen:
            seen.add(op['id'])
            asked.setdefault(op['questionId'], op)
    for op in ordered:
        if op['type'] == 'ask' or op['id'] in seen:
            continue
        seen.add(op['id'])
        if op['type'] in ('answer', 'withdraw'):
            closed.setdefault(op['questionId'], 'answered' if op['type'] == 'answer' else 'withdrawn')
    return asked, closed



def _addressees(op):
    """Logins an `ask` is addressed to: a sorted list of strings; empty = every expert of the run."""
    value = op.get('addressees')
    return sorted({item for item in value if isinstance(item, str) and item}) if isinstance(value, list) else []



QUESTION_TEXT_LIMIT = 160

QUESTION_ITEMS_LIMIT = 50



def _question_items(slug, asked, closed):
    """`expertQuestions.items[]` entries of one run: `{id, runSlug, text (up to 160 characters), blocking, addressees, state, at, url}`;
    `state` = `open`, `answered` or `withdrawn`."""
    items = []
    for qid, op in asked.items():
        text = ' '.join(redact(str(op.get('text') or '')).split())   # masked whole, then trimmed and cut
        items.append({'id': qid, 'runSlug': slug, 'text': cut_whole(text, QUESTION_TEXT_LIMIT), 'blocking': op.get('blocking') is True,
                      'addressees': _addressees(op), 'state': closed.get(qid, 'open'), 'at': op['at'], 'url': f'/_experts/{slug}'})
    return items



def _expert_questions_pass(root):
    """`(expertQuestions without `current`, {slug: (asked, closed)})`: one reading of every `questions.json` of the project
    (`docs/prototypes/<slug>/questions.json`), shared by the project view and the view of the run (`build_current_questions`)."""
    base = prototypes_root(root)
    runs, items, folded_by_slug = [], [], {}
    if base is not None:
        try:
            names = sorted(os.listdir(base))
        except OSError:
            names = []
        for name in names:
            if not EXPERT_QUESTION_SLUG.fullmatch(name):
                continue
            directory = base / name
            meta, questions = directory / 'prototype.json', directory / EXPERT_QUESTIONS_FILE
            if directory.is_symlink() or not directory.is_dir() or meta.is_symlink() or not meta.is_file():
                continue
            if questions.is_symlink() or not questions.is_file():
                continue
            folded = _read_questions(questions, root)
            if folded is None:
                continue
            folded_by_slug[name] = folded
            asked, closed = folded
            items += _question_items(name, asked, closed)
            still_open = [op for qid, op in asked.items() if qid not in closed]
            if still_open:
                everyone = any(not _addressees(op) for op in still_open)
                runs.append({'slug': name, 'open': len(still_open), 'blocking': sum(1 for op in still_open if op.get('blocking') is True),
                             'url': f'/_experts/{name}',
                             'addressees': 'all' if everyone else sorted({login for op in still_open for login in _addressees(op)})})
    items.sort(key=lambda item: (item['at'], item['id']), reverse=True)
    summary = {'open': sum(run['open'] for run in runs), 'blocking': sum(run['blocking'] for run in runs), 'runs': runs,
               'items': items[:QUESTION_ITEMS_LIMIT]}
    return summary, folded_by_slug



def build_expert_questions(root):
    """Contract field `expertQuestions` (without `current`): open questions to a domain expert across ALL runs of the project
    (`docs/prototypes/<slug>/questions.json`), not only the run of the visible spec. `runs` lists only runs with open
    questions; `url` is the path of that run's page on the prototype server (the consumer adds the origin)."""
    return _expert_questions_pass(root)[0]



def _local_hhmm(millis):
    return time.strftime('%H:%M', time.localtime(millis / 1000.0))



def writing_item(slug, writing, lang='pl'):
    """Banner entry for a valid writing marker: the agent is still writing screens, nothing to accept yet."""
    planned, done = writing.get('screensPlanned'), writing.get('screensDone')
    until = _local_hhmm(writing['expiresAt'])
    what = (i18n.t(lang, 'srv.writing.whatCount', done=done, planned=planned, until=until) if planned and done is not None
            else i18n.t(lang, 'srv.writing.what', until=until))
    return {'what': what, 'source': 'writing',
            'since': _local_hhmm(writing['since']),
            'action': i18n.t(lang, 'srv.writing.action'),
            'link': {'kind': 'prototype', 'slug': slug}}



def expert_item(expert, lang='pl'):
    """Banner entry for open blocking questions to a domain expert (link like the toast: one run or the list)."""
    runs = [run for run in (expert.get('runs') or []) if run.get('blocking')]
    single = runs[0] if len(runs) == 1 and len(expert.get('runs') or []) == 1 else None
    blocking = expert['blocking']
    return {'what': i18n.t(lang, 'srv.expert.what', n=blocking), 'source': 'expert', 'since': None,
            'action': i18n.t(lang, 'srv.expert.action'),
            'link': {'kind': 'expert', 'slug': single['slug'] if single else None,
                     'url': single['url'] if single else '/_experts'}}



def default_who(item, lang='pl'):
    """`who` of a waiting item without a `(kto: …)` suffix, from its `source` (and consent word): the expert answers `expert` items,
    the session writes `writing` items, `acceptance` (a human acceptance step) goes to the acceptor labelled "odbiór"; consents and
    prototype acceptance belong to the acceptor. None = the page keeps the generic "Sesja czeka na Ciebie"."""
    source = item.get('source')
    if source == 'expert':
        return {'role': 'expert', 'login': None, 'label': i18n.t(lang, WHO_ROLE_KEYS['expert'])}
    if source == 'writing':
        return {'role': 'agent', 'login': None, 'label': i18n.t(lang, WHO_ROLE_KEYS['agent'])}
    if source == 'acceptance':
        return {'role': 'acceptor', 'login': None, 'label': i18n.t(lang, 'srv.who.acceptance')}
    if source in ('prototype', 'plan', 'spec') or item.get('word') or item.get('approve'):
        return {'role': 'acceptor', 'login': None, 'label': i18n.t(lang, WHO_ROLE_KEYS['acceptor'])}
    return None



def waiting_items(run, spec, plan, slug, writing=None, expert=None, lang='pl'):
    """What the session waits for: the `czeka:` marker of the newest checkpoint wins; otherwise facts from the files:
    `Status: … (czeka na …)` of the plan or spec, a prototype with unaccepted screens before "GO implement" and open
    blocking questions to a domain expert.  A valid writing marker (`writing`) of the prototype comes first and replaces every
    acceptance item: there is nothing to accept while the agent still writes."""
    ctx = {'spec': spec.get('path') if spec else None, 'plan': plan.get('path') if plan else None, 'slug': slug}
    newest = run['checkpoints'][0] if run.get('checkpoints') else None
    marker = wait_marker(newest['text']) if newest else None
    items = []
    if marker:
        clean, who = split_who(marker, lang)
        items = [wait_item(clean, 'checkpoint', newest['time'], ctx, lang)]
        if who:
            items[0]['who'] = who
    else:
        for doc, source in ((plan, 'plan'), (spec, 'spec')):
            text = (doc or {}).get('statusText') or ''
            match = STATUS_WAIT_RE.search(text)
            satisfied = match and re.search(r'GO plan|GO implement', match.group('what'), re.IGNORECASE) and \
                doc.get('status') in ('approved', 'in_progress', 'done', 'implemented')
            if match and not satisfied and doc.get('status') in ('draft', 'approved', 'in_progress'):
                items.append(wait_item(match.group('what').strip(), source, None, ctx, lang))
                break
        acc = spec.get('prototypeAcceptance') if spec else None
        before_go = not plan or plan.get('status') in ('draft', 'approved')
        if acc and acc.get('screens') and before_go and (acc['accepted'] < acc['screens'] or acc.get('stale')):
            what = i18n.t(lang, 'srv.wait.protoAcceptance', slug=slug, accepted=acc['accepted'], screens=acc['screens'])
            if not any('prototyp' in item['what'].lower() for item in items):
                items.append(wait_item(what, 'prototype', None, ctx, lang))
        if expert and expert.get('blocking'):
            items.append(expert_item(expert, lang))
    if writing and slug:
        items = [item for item in items if item['source'] != 'prototype'
                 and not (item.get('link') or {}).get('kind') == 'prototype']
        items.insert(0, writing_item(slug, writing, lang))
    for item in items:
        if 'who' not in item:
            who = default_who(item, lang)
            if who:
                item['who'] = who
    return items
