"""Dashboard HTTP server (`skillsync dashboard serve`): a live presentation over the same JSON as `dashboard show`.

The state of every `/api/status` answer is `dashboard.build_status` (contract `schema: 1`, `docs/dashboard-contract.md`);
this module only adds the live parts: a file watcher with a version counter for SSE (`/events`: `hello`, `change`, `ping`),
the Markdown preview `/api/doc`, the page assets and `descriptions.json` of the `dashboard` skill (read from the active
layers through `LayerSet.skill_files`), and the consent buttons `POST /api/approve`.

Every endpoint (GET, HEAD, SSE and POST) answers only to a `Host` header from loopback (`localhost`, `127.0.0.1`, `::1`,
any port), the IP addresses and the name of this machine, `--approve-host`, `--read-host` or `--public-url`; another `Host` (DNS rebinding,
an unlisted tunnel or LAN name) = 403 without content. Everybody who may reach the page reads everything.

The writes (CORE-2000-UNIFIED): `POST /api/approve` (and `/api/feedback-approve`, `/api/plan-status`) from a SESSION with the role `approver`
(the sessions are `prototype_server.SessionRoutesMixin`: `/_login`, `/_api/v1/session|login|logout|password`), in-process through the shared core
functions of `status.py` (no `skillsync` subprocess): "GO plan"/"GO implement" = `set_doc_status(..., expect_sha=<shown sha>)` and then, when the
run directory exists, `record_approval(..., source='dashboard', by=<account>, role='approver', session=<digest>)`; "CP"/"READY" =
`record_approval(...)` into `.skillsync/runs/<run-id>/approvals.jsonl`. No token and no second password: the session, the CSRF token, the exact
`Origin`, `Sec-Fetch-Site: same-origin`, `X-Status-Board: 1`, `Content-Type: application/json`, body <= 4096 bytes; only locally or through TLS
(`--allow-remote-approvals` lifts that); every refusal and every consent goes to `run/audit.jsonl`; `--no-approvals` turns it off. Standard library only.
"""
from __future__ import annotations

import base64
import errno
import hashlib
import html
import hmac
import html
import json
import os
import posixpath
import re
import shlex
import signal
import socket
import socketserver
import sys
import threading
import time
import traceback
import types
import unicodedata
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import yaml

from .. import __version__
from . import core as engine
from .. import dashboard_history
from .. import dashboard_plan_sources
from .. import dashboard_plans_api
from . import plan_run
from .. import plan_worktree_link
from .. import dashboard_listen
from . import ports
from ..netaddr import lan_addresses  # noqa: F401 (moved in M3; `dashboard_token` and the tests use this name)
from . import sessions as dashboard_sessions
from . import tests as dashboard_tests
from .. import dashboard_worktrees
from .. import doc_open
from .. import feedback
from . import token as dashboard_token
from .. import i18n
from .. import oserrors
from ..testing import test_events
from .. import stopsignal
from .. import status as status_core
from ..common import (WriteRefused, address_spans, decode_text, emit, file_lines, is_html_field, read_project, redact,
                      secrets_scope, visible_html_text)
from ..project_context import load_layer_project
from ..layers import LAYER_FILE, LayerError, load_machine_config
from ..layers import config_path as layer_config_path
from .. import prototype_server as proto_engine
from ..prototype_server import LingeringCloseMixin, PrototypeServerError, SessionRoutesMixin

HEADER_RE = engine.HEADER_RE
is_allowed_rel = engine.is_allowed_rel

DEFAULT_PORT = engine.DEFAULT_PORT
PORT_MIN, PORT_MAX = engine.PORT_MIN, engine.PORT_MAX
FORBIDDEN_PORTS = engine.FORBIDDEN_PORTS
SKILL = 'dashboard'
ASSETS_PREFIX = 'assets/'
DESCRIPTIONS_FILE = 'descriptions.json'
ASSET_NAME_RE = re.compile(r'[\w-]+\.(html|css|js|svg)')
ASSET_TYPES = {
    '.html': 'text/html; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.js': 'text/javascript; charset=utf-8',
    '.svg': 'image/svg+xml',
}
MAX_ASSET_BYTES = 2_000_000
MAX_DOC_BYTES = engine.MAX_DOC_BYTES
MAX_SSE_CLIENTS = 64
# Two-socket mode: each socket has its own share of the streams, so devices that fill the read socket cannot take the live refresh of the page that
# gives consents (the single-port mode and the one `page` socket keep the one pool of 64).
FEEDBACK_DRAFT_RE = re.compile(r"F[1-9][0-9]{0,5}")
FEEDBACK_SHA_RE = re.compile(r"[0-9a-f]{64}")
SSE_ROLE_LIMITS = {ports.ROLE_READ: 48, ports.ROLE_APPROVE: 16, ports.ROLE_PAGE: MAX_SSE_CLIENTS}
MAX_BODY = 4096
BODY_DEADLINE_S = 10.0   # the whole body of a consent must arrive within this time (not each read of it)
# The fields of an approval entry anyone may see: who gave it (`by`, `role`, `session`) and from where (`via`, `worktree`) are only for an approver.
PUBLIC_APPROVAL_FIELDS = ("word", "at", "sha", "source", "target", "planState")
# The routes of the page origin for sessions (answered by `SessionRoutesMixin`); `/_login/link` only while the server has a login link prepared.
SESSION_ROUTES = frozenset({"/_login", proto_engine.LINK_PATH, "/_api/v1/session", "/_api/v1/login", "/_api/v1/logout", "/_api/v1/password",
                            "/_api/v1/handoff",
                            proto_engine.HANDOFF_PATH})
# The `Host` names of this machine every socket accepts; `proto_engine.IDENTITY_HOST` (the name of the owner identity) is one of them, but never
# an address to bind (`dashboard_ports.LOOPBACK_NAMES`).
LOOPBACK_HOSTS = frozenset({'127.0.0.1', 'localhost', '::1', proto_engine.IDENTITY_HOST})
# `--single-origin`: the routes of the page; every other path is the prototype engine's (it serves the prototypes on the origin of the page)
PAGE_ROUTES = frozenset({"/", "/index.html", "/healthz", "/events"})
PAGE_PREFIXES = ("/api/", "/assets/")
PROTOTYPE_ACTION_ROUTE = re.compile(r"/api/prototypes/({})/(accept|unaccept|restore|resolve|delete)".format(proto_engine.SLUG_RE.pattern))
PROJECT_ACCEPT_ROUTE = "/api/project/accept"   # beside `/api/prototypes/`: a prototype may have the slug `project`
# `GET /api/prototypes` (the versions of all prototypes) and `GET /api/prototypes/<slug>` (the view of one): what a person is shown before an action
PROTOTYPE_VIEW_ROUTE = re.compile(r"/api/prototypes(?:/({}))?".format(proto_engine.SLUG_RE.pattern))
PROTOTYPE_THREADS_LIMIT = 100
# the roles of which a session needs one for an action (the matrix of the engine, which checks it again); `()` = any account (who may resolve
# which thread is decided by `check_role`)
PROTOTYPE_ACTION_ROLES = {"accept": proto_engine.PRIVILEGED_ROLES, "unaccept": proto_engine.PRIVILEGED_ROLES,
                          "restore": proto_engine.PRIVILEGED_ROLES, "resolve": (), "delete": ("developer",),
                          "project/accept": proto_engine.PRIVILEGED_ROLES}
DOCUMENT_ROUTES = frozenset({"/", "/index.html", "/_login", proto_engine.HANDOFF_PATH})   # a request for one of them goes to the canonical host
APPROVE_KINDS = engine.APPROVE_KINDS
RUNS_DIR = engine.RUNS_DIR
RUN_APPROVALS = engine.APPROVALS_FILE  # .skillsync/runs/<run-id>/approvals.jsonl, the format `skillsync status` reads
MANIFEST = '.github/.skillsync.yaml'
PROTO_CACHE_S = 30
AHEAD_CACHE_S = 10
def _style_hash(css: str) -> str:
    """The CSP source that allows exactly this `<style>` block."""
    return "'sha256-" + base64.b64encode(hashlib.sha256(css.encode("utf-8")).digest()).decode("ascii") + "'"


# The two banners the server writes into an HTML answer are styled by a `<style>` block each, allowed by its hash: the policy of the page has no
# 'unsafe-inline', so no `style` attribute and no other inline block of an answer of this origin applies (the renderer sets sizes through CSSOM).
SINGLE_ORIGIN_CSS = (".ss-single-origin{position:sticky;top:0;z-index:2147483647;grid-column:1/-1;background:#b00020;color:#fff;"
                     "padding:.5rem 1rem;text-align:center;font:600 14px/1.4 sans-serif}")
FRAME_NOTICE_CSS = ".ss-frame-notice{background:#fff3cd;color:#3d2f00;padding:.5rem 1rem;text-align:center;font:600 14px/1.4 sans-serif}"
STYLE_SRC = "style-src 'self' " + _style_hash(SINGLE_ORIGIN_CSS) + " " + _style_hash(FRAME_NOTICE_CSS)
CSP = ("default-src 'self'; script-src 'self'; " + STYLE_SRC + "; img-src 'self' data:; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
# The pairing page of the owner identity (`/_identity/pair`): its one style block and its one script are allowed by their hashes
# (`_login_page_headers`). The token is in the fragment: read, removed from the address bar before anything else, sent once.
IDENTITY_MAX_BODY = 512
CERT_ADDRESS_FAILURES = 30   # refusals of unknown certificates from ONE client address within the window (the limit per certificate is `identity.PAIR_MAX_FAILURES`)
# `Sec-Fetch-Site` values under which an identity session is honoured (also for reads): none (a client that sends no such header), `none`
# (the user typed the address) and `same-origin`; never `same-site` (the origin of the prototypes is same-site) nor `cross-site`
IDENTITY_FETCH_SITES = frozenset({"", "none", "same-origin"})
_IDENTITY_STORE_LOCK = threading.Lock()
# The "signed out" state of the owner identity in this browser (CORE-NOPASS A2b): a cookie without the `serverId`, so a logout under one
# port holds on every status page of this machine (one host name); while it is there no identity session is honoured and the page does not
# make one by itself; a deliberate click (`POST /_identity/session` `{"resume": true}`) removes it. Its value is a MAC under the key of the
# identity store (`IdentityStore.logged_out_marker`), not a secret of a session: a script of the origin of the prototypes (the same host name)
# can set a cookie of this name with any path, but only a value made by this machine counts, so a forged one blocks nothing.
IDENTITY_LOGGED_OUT_COOKIE = "skillsync_id_out"
IDENTITY_LOGGED_OUT_MAX_AGE = 400 * 86400
IDENTITY_PAGE_CSS = "body{font:16px/1.5 sans-serif;margin:2rem auto;max-width:40rem;padding:0 1rem}"
IDENTITY_PAGE_JS = (
    "(function(){var main=document.getElementById('pair'),state=document.getElementById('state'),open=document.getElementById('open');"
    "var found=/^#t=([A-Za-z0-9_-]{43})$/.exec(location.hash);"
    "history.replaceState(null,'',location.pathname);"
    "function show(text,done){state.textContent=text;open.hidden=!done;}"
    "if(!found){show(main.dataset.missing,false);return;}"
    "show(main.dataset.working,false);"
    "fetch('/_identity/pair',{method:'POST',credentials:'same-origin',cache:'no-store',"
    "headers:{'Content-Type':'application/json','X-Status-Board':'1'},body:JSON.stringify({token:found[1]})})"
    ".then(function(response){return response.json().then(function(data){"
    "if(response.status===200){show(main.dataset.done,true);}else{show((data&&data.error)||main.dataset.failed,false);}});})"
    ".catch(function(){show(main.dataset.failed,false);});})();")


def host_refused_message(role: str, host_header: str | None, lang: str = "pl") -> str:
    """The 403 text of a `Host` outside the list of THIS socket: names the flag that opens it for the socket and the `Host` of the request.
    The name is cleaned before it goes into the answer (letters, digits, dot, colon, dash, underscore; everything else `?`; at most 64 characters),
    so it cannot carry a control character, markup or a log injection; the answer is JSON with no page content."""
    shown = re.sub(r"[^A-Za-z0-9._:-]", "?", request_host(host_header))
    shown = (shown[:61] + "...") if len(shown) > 64 else (shown or i18n.t(lang, "srv.http.hostNone"))
    if role == ports.ROLE_READ:
        return i18n.t(lang, "srv.http.hostRead", shown=shown)
    if role == ports.ROLE_APPROVE:
        return i18n.t(lang, "srv.http.hostApprove", shown=shown)
    if role == ports.ROLE_PAGE:
        return i18n.t(lang, "srv.http.hostPage", shown=shown)
    return i18n.t(lang, "srv.http.hostBoth", shown=shown)
TAB_ROUTES = frozenset({"/api/status", "/api/doc", "/api/tests", "/events"})   # the GET routes that take `?tab=<id>`
PROXY_REFUSED = i18n.t("pl", "srv.http.proxyRefused")   # the Polish texts of the refusals and the hint; a project in another language gets them from the catalog
NEXT_HINT = i18n.t("pl", "srv.http.nextHint")


# --------------------------------------------------------------------------- the guard of rendered HTML

# Every tag the renderers write, with the attributes each may have. The page inserts this HTML as it is, on the origin of the consents.
_ALLOWED_HTML = {
    "a": {"href", "target", "rel", "class", "data-doc", "data-anchor"}, "span": {"class", "title", "role", "aria-label"},
    "code": {"class"}, "pre": {"class"}, "p": set(), "br": set(), "strong": set(), "em": set(), "del": set(), "ul": set(), "ol": set(),
    "li": {"class"}, "div": {"class"}, "table": set(), "thead": set(), "tbody": set(), "tr": set(), "th": {"class"}, "td": {"class"},
    "blockquote": set(), "hr": set(), **{f"h{level}": {"id"} for level in range(1, 7)},
}
_ALLOWED_LINKS = ("http://", "https://", "mailto:", "#")
# A tag as the renderers write it. The parser alone reads some other spellings differently from a browser (and differently between Python
# versions), so every `<` must open one of exactly this shape.
_WHOLE_TAG = re.compile(r'</?[a-z][a-z0-9]*(?: [a-z][a-z-]*="[^"<>]*")* ?/?>')
# The HTML fields of the answers: the field beside each one that holds its source (`<name>Html` renders `<name>`), and the keys that go away
# together. Without the HTML the page shows the plain text, which is masked.
_HTML_FIELD_GROUP = ("html", "moreHtml", "moreLines")


def _html_source(key: str) -> str:
    return "text" if key in _HTML_FIELD_GROUP else key[:-len("Html")]


class _Allowlist(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.ok, self.tags = True, 0

    def handle_starttag(self, tag, attrs) -> None:
        self.tags += 1
        allowed = _ALLOWED_HTML.get(tag)
        if allowed is None:
            self.ok = False
            return
        for key, value in attrs:
            if key not in allowed or value is None or any(char in value for char in '<"\x00'):
                self.ok = False
            elif key == "href" and not value.lower().startswith(_ALLOWED_LINKS):
                self.ok = False
            elif key == "data-doc" and not is_allowed_rel(value):
                self.ok = False

    def handle_startendtag(self, tag, attrs) -> None:
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag) -> None:
        self.tags += 1
        if tag not in _ALLOWED_HTML:
            self.ok = False

    def handle_comment(self, data) -> None:
        self.ok = False

    handle_decl = handle_pi = unknown_decl = handle_comment


def safe_html(rendered: str) -> bool:
    """Is `rendered` only the markup of the renderers: allowed tags, attributes and link schemes, and no `<` that is not one of those tags?"""
    if "\x00" in rendered:
        return False
    parser = _Allowlist()
    parser.feed(rendered)
    parser.close()
    return parser.ok and parser.tags == rendered.count("<") == len(_WHOLE_TAG.findall(rendered))


def guard_html(value):
    """The last look at an answer before it leaves the server: a field of rendered HTML that is not `safe_html` is never repaired. Beside a
    plain text it goes away (the page shows the text); `html` of a document, which has none, becomes its own words, escaped."""
    if isinstance(value, list):
        return [guard_html(item) for item in value]
    if not isinstance(value, dict):
        return value
    shown, refused = {}, []
    for key, item in value.items():
        if not is_html_field(key, item):
            shown[key] = guard_html(item)
        elif safe_html(item):
            shown[key] = item
        elif isinstance(value.get(_html_source(key)), str):
            refused += _HTML_FIELD_GROUP if key in _HTML_FIELD_GROUP else (key,)
        else:
            shown[key] = "<pre>" + html.escape(visible_html_text(item).replace("\x00", ""), quote=False) + "</pre>"
    if refused:
        log("renderer: HTML field rejected by the guard: " + ", ".join(sorted(set(refused) & set(value))))
    return {key: item for key, item in shown.items() if key not in refused}


# --------------------------------------------------------------------------- Markdown

def _slug(text: str) -> str:
    s = re.sub(r"<[^<>]+>", "", text).lower()
    s = re.sub(r"[^\w\s-]", "", s, flags=re.UNICODE)
    return "md-" + re.sub(r"[\s_]+", "-", s).strip("-")[:80]


def _render_link(label_html: str, url: str, base_dir: str) -> str:
    url = url.strip()
    if '"' in url:   # no attribute of the renderers holds a quote (`safe_html`): such a target is no link and gives no title
        return f'<span class="md-link-off">{label_html}</span>'
    low = url.lower()
    if low.startswith(("http://", "https://", "mailto:")):
        return (f'<a href="{html.escape(url, quote=True)}" target="_blank" '
                f'rel="noopener noreferrer">{label_html}</a>')
    if url.startswith("#"):
        return f'<a href="#" class="md-anchor" data-anchor="{html.escape(_slug(url[1:]), quote=True)}">{label_html}</a>'
    if re.match(r"^[a-z][a-z0-9+.-]*:", low):  # javascript:, data:, file: …
        return f'<span class="md-link-off">{label_html}</span>'
    path = url.split("#", 1)[0]
    target = posixpath.normpath(posixpath.join(base_dir, path)) if path else ""
    if target and is_allowed_rel(target):
        return f'<a href="#" class="md-doc" data-doc="{html.escape(target, quote=True)}">{label_html}</a>'
    return f'<span class="md-link-off" title="{html.escape(target or url, quote=True)}">{label_html}</span>'


# Every pattern below runs over text a project file can hold (up to the size limit of a document), so each is linear on hostile input: a
# match never crosses the next place where another one could start.
_BACKTICKS = re.compile(r"`+")
_IMAGE = re.compile(r"!\[([^\[\]]*)\]\([^()]*\)")
# A link target never takes `<`, `>` or a placeholder (NUL) of an already rendered fragment: the target goes into an attribute, where the
# HTML of a fragment would end the attribute and write its own (a `style` that covers the page).
_LINK = re.compile(r"\[([^\[\]]+)\]\(\s*<?([^)\s<>\[\]\x00]+)>?\s*(?:(?<=\s)\"[^\"]*\"\s*)?\)")
_AUTOLINK = re.compile(r"<(https?://[^<>\s\x00]+)>")
_EMPHASIS = (
    (re.compile(r"\*\*(?=\S)((?:(?!\*\*).)+?)(?<=\S)\*\*"), "strong"),
    (re.compile(r"(?<![\w])__(?=\S)((?:(?!(?<![\w])__(?=\S)).)+?)(?<=\S)__(?![\w])"), "strong"),
    (re.compile(r"(?<![\w*])\*(?=[^\s*])([^*]+?)(?<=[^\s*])\*(?![\w*])"), "em"),
    (re.compile(r"(?<![\w])_(?=[^\s_])((?:(?!(?<![\w])_(?=[^\s_])).)+?)(?<=[^\s_])_(?![\w])"), "em"),
    (re.compile(r"~~(?=\S)((?:(?!~~).)+?)(?<=\S)~~"), "del"),
)
MAX_NESTING = 8   # quotes and lists inside one another; deeper text is shown without further nesting


def _code_spans(text: str, keep) -> str:
    """Every code span replaced by `keep(html)`: a run of backticks closes at the next run of the same length (one pass over the runs)."""
    runs = [found.span() for found in _BACKTICKS.finditer(text)]
    waiting: dict = {}
    for index in range(len(runs) - 1, -1, -1):
        waiting.setdefault(runs[index][1] - runs[index][0], []).append(index)   # the lowest index of a length is last
    out, done = [], 0
    for index, (start, end) in enumerate(runs):
        later = waiting[end - start]
        while later and later[-1] <= index:
            later.pop()
        if start < done or not later:
            continue
        close_start, close_end = runs[later[-1]]
        out += [text[done:start], keep("<code>" + html.escape(text[end:close_start].strip()) + "</code>")]
        done = close_end
    out.append(text[done:])
    return "".join(out)


def render_inline(text: str, base_dir: str = "", lang: str = "pl") -> str:
    store: list[str] = []

    def keep(fragment: str) -> str:
        store.append(fragment)
        return f"\x00{len(store) - 1}\x00"

    def fragments(part: str) -> str:
        """Autolinks, escaping and emphasis: of the whole text and of a link label (which keeps the placeholders of the text around it)."""
        part = _AUTOLINK.sub(lambda m: keep(_render_link(html.escape(m.group(1)), m.group(1), base_dir)), part)
        part = html.escape(part, quote=False)
        for pattern, tag in _EMPHASIS:
            part = pattern.sub(rf"<{tag}>\1</{tag}>", part)
        return part

    text = text.replace("\x00", "")
    text = _code_spans(text, keep)
    text = _IMAGE.sub(lambda m: keep('<span class="md-img">[' + i18n.t(lang, "srv.md.image", alt=html.escape(m.group(1))) + "]</span>"), text)
    text = _LINK.sub(lambda m: keep(_render_link(fragments(m.group(1)), m.group(2), base_dir)), text)
    text = fragments(text)
    for _ in range(3):  # nested fragments (a link with code in its label)
        text = re.sub(r"\x00(\d+)\x00", lambda m: store[int(m.group(1))], text)
    return text


_TABLE_SEP_CELL = re.compile(r"\s*:?-{2,}:?\s*")
_LIST_ITEM = re.compile(r"^(?P<indent>\s*)(?P<marker>[-*+]|\d{1,9}[.)])\s+(?P<body>.*)$")
_FENCE = re.compile(r"^\s*(?P<fence>`{3,}|~{3,})\s*(?P<lang>[\w+#.-]*)")


def _is_table_separator(line: str) -> bool:
    """`|:--|--:|` with or without the outer pipes: checked cell by cell."""
    cells = line.strip().split("|")
    if len(cells) > 1 and not cells[0]:
        cells = cells[1:]
    if len(cells) > 1 and not cells[-1]:
        cells = cells[:-1]
    return all(_TABLE_SEP_CELL.fullmatch(cell) for cell in cells)


def _split_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", s)]


def _render_table(rows: list[str], sep: str, base_dir: str, lang: str = "pl") -> str:
    aligns = []
    for cell in _split_row(sep):
        left, right = cell.startswith(":"), cell.endswith(":")
        aligns.append("center" if left and right else "right" if right else "")
    head = _split_row(rows[0])
    out = ['<div class="md-table"><table><thead><tr>']
    for i, cell in enumerate(head):
        cls = f' class="al-{aligns[i]}"' if i < len(aligns) and aligns[i] else ""
        out.append(f"<th{cls}>{render_inline(cell, base_dir, lang)}</th>")
    out.append("</tr></thead><tbody>")
    for row in rows[1:]:
        out.append("<tr>")
        for i, cell in enumerate(_split_row(row)):
            cls = f' class="al-{aligns[i]}"' if i < len(aligns) and aligns[i] else ""
            out.append(f"<td{cls}>{render_inline(cell, base_dir, lang)}</td>")
        out.append("</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def _render_list(items: list[dict], base_dir: str, lang: str = "pl") -> str:
    def li(item: dict) -> str:
        body = item["body"]
        m = re.match(r"^\[([ xX])\]\s+(.*)$", body)
        if m:
            checked = m.group(1) != " "
            label = html.escape(i18n.t(lang, "srv.md.checked" if checked else "srv.md.unchecked"))
            box = f'<span class="md-check{" is-done" if checked else ""}" role="img" aria-label="{label}"></span>'
            return f'<li class="md-task">{box}<span>{render_inline(m.group(2), base_dir, lang)}</span>'
        return "<li>" + render_inline(body, base_dir, lang)

    def build(idx: int, indent: int, depth: int = 1) -> tuple[str, int]:
        ordered = items[idx]["ordered"]
        parts = ["<ol>" if ordered else "<ul>"]
        open_li = False
        while idx < len(items) and items[idx]["indent"] >= indent:
            item = items[idx]
            if item["indent"] > indent and open_li and depth < MAX_NESTING:
                sub, idx = build(idx, item["indent"], depth + 1)
                parts.append(sub)
                continue
            if open_li:
                parts.append("</li>")
            parts.append(li(item))
            open_li = True
            idx += 1
        if open_li:
            parts.append("</li>")
        parts.append("</ol>" if ordered else "</ul>")
        return "".join(parts), idx

    out, idx = [], 0
    while idx < len(items):
        chunk, idx = build(idx, items[idx]["indent"])
        out.append(chunk)
    return "".join(out)


def render_markdown(text: str, doc_path: str = "", depth: int = 0, lang: str = "pl") -> str:
    """Simple renderer: headings, paragraphs, lists (nested, checkboxes), tables, code, quotes, links.

    Raw HTML of the source is always escaped (the preview never executes document content). `lang`: the language of the words the renderer
    adds itself (image placeholder, labels of the task boxes).
    """
    base_dir = posixpath.dirname(doc_path)
    lines = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    para: list[str] = []

    def flush() -> None:
        if para:
            # a block of `Key: value` fields (e.g. a plan header): every line on its own
            joiner = "<br>" if len(para) > 1 and all(HEADER_RE.match(x) for x in para) else " "
            if joiner == "<br>":
                body = joiner.join(render_inline(x, base_dir, lang) for x in para)
            else:
                body = render_inline(" ".join(para), base_dir, lang)
            out.append("<p>" + body + "</p>")
            para.clear()

    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()
        fence = _FENCE.match(line)
        if fence:
            flush()
            marker = fence.group("fence")
            code_lang = fence.group("lang")
            body = []
            i += 1
            while i < n and not lines[i].strip().startswith(marker):
                body.append(lines[i])
                i += 1
            i += 1
            cls = f' class="lang-{html.escape(code_lang, quote=True)}"' if code_lang else ""
            out.append(f"<pre><code{cls}>{html.escape(chr(10).join(body))}</code></pre>")
            continue
        if not stripped:
            flush()
            i += 1
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if heading:
            flush()
            level = len(heading.group(1))
            title = heading.group(2).rstrip().rstrip("#").rstrip()   # closing hashes; no pattern that backtracks over the spaces
            content = render_inline(title, base_dir, lang)
            out.append(f'<h{level} id="{_slug(visible_html_text(content))}">{content}</h{level}>')   # an id of the shown words only
            i += 1
            continue
        if re.match(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$", line):
            flush()
            out.append("<hr>")
            i += 1
            continue
        if stripped.startswith(">"):
            flush()
            quote = []
            while i < n and lines[i].strip().startswith(">"):
                quote.append(re.sub(r"^\s*>\s?", "", lines[i]))
                i += 1
            inner = "\n".join(quote)
            body = render_markdown(inner, doc_path, depth + 1, lang) if depth + 1 < MAX_NESTING else "<p>" + html.escape(inner, quote=False) + "</p>"
            out.append("<blockquote>" + body + "</blockquote>")
            continue
        if "|" in line and i + 1 < n and _is_table_separator(lines[i + 1]):
            flush()
            rows, sep = [line], lines[i + 1]
            i += 2
            while i < n and lines[i].strip() and "|" in lines[i]:
                rows.append(lines[i])
                i += 1
            out.append(_render_table(rows, sep, base_dir, lang))
            continue
        item = _LIST_ITEM.match(line)
        if item and not para:
            items: list[dict] = []
            while i < n:
                cur = lines[i]
                m = _LIST_ITEM.match(cur)
                if m:
                    items.append({
                        "indent": len(m.group("indent").expandtabs(4)),
                        "ordered": m.group("marker")[0].isdigit(),
                        "body": m.group("body"),
                    })
                    i += 1
                elif cur.strip() and cur[:1] in (" ", "\t") and items:
                    items[-1].setdefault("more", []).append(cur.strip())
                    i += 1
                elif not cur.strip() and i + 1 < n and _LIST_ITEM.match(lines[i + 1]) \
                        and (lines[i + 1][:1] in (" ", "\t") or items):
                    i += 1
                else:
                    break
            for entry in items:   # the continuation lines of an item, joined once
                if "more" in entry:
                    entry["body"] = " ".join([entry["body"], *entry.pop("more")])
            out.append(_render_list(items, base_dir, lang))
            continue
        para.append(stripped)
        i += 1
    flush()
    return "\n".join(out)


# --------------------------------------------------------------------------- helpers

RESULT_VISIBLE_LINES = 12
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s")


def split_result(text: str, visible: int = RESULT_VISIBLE_LINES) -> tuple[str, str, int]:
    """`(head, rest, rest_lines)` of the `## Wynik` text for the collapsed view: the cut falls only BETWEEN Markdown blocks, never inside a
    table, a list (also a loose one), a fenced code block or a paragraph. A cut point is the line that starts a block: it follows a blank
    line (or is a heading), the cut is not inside a fence, and the line is not a list item that continues a list. Rule: the last cut point
    at or before `visible` lines whose head holds more than headings (so the head is never only a title), else the first cut point after them
    (a long table or list stays whole); no cut point at all = no `rest`. Text of `visible` lines or fewer is not cut."""
    lines = file_lines(text)   # CRLF, LF and a lone CR only: LS, PS, NEL and the like stay inside the line (see the guard of the line ends)
    while lines and not lines[-1].strip():
        lines.pop()
    if len(lines) <= visible:
        return "\n".join(lines), "", 0
    in_fence, fence, safe = False, "", []
    last_filled = ""   # the last non-blank line before the current one (to tell a list continuation from a new block)
    for i, line in enumerate(lines):
        match = _FENCE.match(line)
        if i > 0 and not in_fence and line.strip() and (not lines[i - 1].strip() or _HEADING.match(line)):
            continues_list = bool(_LIST_ITEM.match(line)) and bool(_LIST_ITEM.match(last_filled) or last_filled[:1] in (" ", "\t"))
            if not continues_list:
                safe.append(i)
        if match:
            marker = match.group("fence")[0]
            if not in_fence:
                in_fence, fence = True, marker
            elif marker == fence:
                in_fence = False
        if line.strip():
            last_filled = line
    filled = next((i for i, x in enumerate(lines) if x.strip() and not _HEADING.match(x)), len(lines))   # the first line that is no heading
    meaningful = [i for i in safe if i > filled]
    before = [i for i in meaningful if i <= visible]
    after = [i for i in safe if i > visible]
    cut = before[-1] if before else (after[0] if after else None)
    if cut is None:
        return "\n".join(lines), "", 0
    return "\n".join(lines[:cut]).rstrip(), "\n".join(lines[cut:]), len(lines) - cut


def result_html(result: dict, lang: str = "pl") -> dict:
    """The `result` of the status plus `html` (the visible part), `moreHtml` and `moreLines` (the collapsed rest), rendered by the same
    safe `render_markdown` as `/api/doc` (raw HTML escaped, only safe link schemes). The text was masked as a whole when the plan was read
    (`engine.read_masked`), before any cut; `redact` of the whole answer stays the second layer. `text` and `path` stay as they were."""
    head, rest, rest_lines = split_result(result["text"])
    path = result.get("path") or ""
    answer = dict(result, html=render_markdown(head, path, lang=lang))
    if rest:
        answer["moreHtml"] = render_markdown(rest, path, lang=lang)
        answer["moreLines"] = rest_lines
    return answer


# Inline Markdown of single-line texts of the status page (step titles, "waiting for" items, expert questions): the same safe inline renderer
# as the document view, no blocks. A field `<name>Html` is added only when the text really has formatting (otherwise the plain text is shown).
_INLINE_SPANS = re.compile(r"(?<!`)(`+)(?!`)[^`]+\1|!?\[[^\[\]]*\]\([^()]*\)|\*\*(?:(?!\*\*).)+?\*\*|__(?:(?!__).)+?__|~~(?:(?!~~).)+?~~"
                           r"|<https?://[^<>\s]+>")


def cut_inline(text: str, limit: int) -> str:
    """`text` cut to `limit` characters (+ an ellipsis) so that the cut never falls inside a code span, a link, a bold or strike-through
    span: a span the limit would cut is dropped whole. The cut is made on the SOURCE, before rendering, so it can never cut a tag."""
    if len(text) <= limit:
        return text
    cut = limit
    for span in _INLINE_SPANS.finditer(text):
        if span.start() < limit < span.end():
            cut = span.start()
            break
    return text[:cut].rstrip() + "…"


def inline_html(text: object, limit: int = 0, lang: str = "pl") -> str | None:
    """Safe inline HTML of a one-line text, or None when it has no formatting (the client then shows the plain text)."""
    if not isinstance(text, str) or not text.strip():
        return None
    source = " ".join(text.split())
    if limit:
        source = cut_inline(source, limit)
    rendered = render_inline(source, lang=lang)
    return rendered if rendered != html.escape(source, quote=False) else None


# The feed of checkpoints highlights step ids and key phrases (the same patterns as the page's `decorateCheckpoint`, ASCII word rules like JS).
_FEED_ID = re.compile(r"(?<![\w-])([A-Z]{1,3}-?\d+[a-z]?)(?![\w-])", re.ASCII)
_FEED_PHRASE = re.compile(r"\b(zrobione|w toku|ryzyko|PASS|FAIL|BLOCKED|restart sesji)\b", re.ASCII | re.IGNORECASE)
_TAG = re.compile(r"(<[^>]*>)")


def decorate_feed_html(rendered: str) -> str:
    """`rendered` (the escaped HTML of `render_inline`) with step ids in `<span class="sidc">` and phrases in `<span class="ph">`, only in the TEXT
    segments between tags and never inside `<code>` or `<a>` (nor in attributes: a tag is never touched). The segments are already escaped, and
    the matches are ASCII letters, digits and spaces, so nothing is injected."""
    out, depth = [], 0
    for part in _TAG.split(rendered):
        if part.startswith("<") and part.endswith(">"):
            name = part[1:].lstrip("/").split(None, 1)[0].rstrip(">").lower() if len(part) > 2 else ""
            if name in ("code", "a"):
                depth = max(0, depth - 1) if part.startswith("</") else depth + 1
            out.append(part)
        elif depth or not part:
            out.append(part)
        else:
            pieces, last = [], 0
            for found in _FEED_ID.finditer(part):
                pieces.append(_decorate_phrases(part[last:found.start()]))
                pieces.append(f'<span class="sidc">{found.group(1)}</span>')
                last = found.end()
            pieces.append(_decorate_phrases(part[last:]))
            out.append("".join(pieces))
    return "".join(out)


def _decorate_phrases(text: str) -> str:
    return _FEED_PHRASE.sub(lambda found: f'<span class="ph">{found.group(1)}</span>', text)


def add_inline_html(data: dict, lang: str = "pl") -> dict:
    """Additive fields of `/api/status` (`schema` stays 1): `titleHtml` of the plan steps, of `substeps` and of `progress.current`,
    `textHtml` of `run.checkpoints[]` (the feed), `whatHtml` and `actionHtml` of `waiting[]` (the action text repeats the item), `textHtml` of `expertQuestions.items[]` and `expertQuestions.current.items[]` (cut to the same 160 characters as the plain text). The texts were
    masked when the plan and the checkpoints were read; `text`, `title`, `what` stay as they were (tooltips and `title`/`aria` use them)."""
    def put(item: object, source: str, out: str, limit: int = 0) -> None:
        if isinstance(item, dict):
            rendered = inline_html(item.get(source), limit, lang)
            if rendered:
                item[out] = rendered

    progress = data.get("progress")
    if isinstance(progress, dict):
        for phase in progress.get("phases") or []:
            for step in (phase.get("steps") or []) if isinstance(phase, dict) else []:
                put(step, "title", "titleHtml")
        put(progress.get("current"), "title", "titleHtml")
    run = data.get("run")
    for item in (run.get("checkpoints") or []) if isinstance(run, dict) else []:
        put(item, "text", "textHtml")
        if isinstance(item, dict) and isinstance(item.get("textHtml"), str):
            item["textHtml"] = decorate_feed_html(item["textHtml"])
    for item in data.get("substeps") or []:
        put(item, "title", "titleHtml")
    for item in data.get("waiting") or []:
        put(item, "what", "whatHtml")
        put(item, "action", "actionHtml")
    questions = data.get("expertQuestions")
    current = questions.get("current") if isinstance(questions, dict) else None
    for source in (questions, current):
        for item in (source.get("items") or []) if isinstance(source, dict) else []:
            put(item, "text", "textHtml", 160)
    return data


def log(msg: str) -> None:
    """Every line of the log of the process is masked here, at the outlet: callers do not mask on their own."""
    print(f"[dashboard {datetime.now():%H:%M:%S}] {redact(msg)}", file=sys.stderr, flush=True)


class _MaskedStderr:
    """The log stream of the embedded prototype app: stderr as it is at the time of the write, with the text masked; nothing without a stderr
    (`pythonw`, no standard handles), as the app does with no stream at all."""

    def write(self, text: str) -> int:
        stream = sys.stderr
        return 0 if stream is None else stream.write(redact(text))

    def flush(self) -> None:
        stream = sys.stderr
        if stream is not None:
            stream.flush()


def log_request_error(client_address) -> None:
    """`handle_error` of the servers of the process: an exception that left the handling of a request goes to `log` (masked) with its traceback,
    never through the `traceback.print_exc` of `socketserver`, which writes to stderr unmasked."""
    log(f"exception while handling a request from {client_address}:\n{traceback.format_exc().rstrip()}")


def session_url_ok(url: str | None) -> bool:
    """Session address given at start: https only, no credentials in the address."""
    if not url:
        return False
    u = urlparse(url)
    return u.scheme == "https" and bool(u.hostname) and not u.username and not u.password and len(url) <= 500


def approver_account_command(root) -> str:
    """The command a person runs to make the first account that consents (the console of `dashboard serve` names it): the password is asked on
    a terminal, and the new role makes the users file unreadable for older versions, which the command has to confirm."""
    path = str(root)
    shown = (f'"{path}"' if " " in path else path) if os.name == "nt" else shlex.quote(path)
    return f'skillsync prototype user add {shown} "<e-mail>" --roles approver --password-prompt --confirm-mixed-fleet'


def request_host(host_header: str | None) -> str:
    """Host name of a `Host` header (no port, no IPv6 brackets), lower case."""
    raw = (host_header or "").strip().lower()
    if raw.startswith("["):
        return raw[1:raw.find("]")] if "]" in raw else ""
    return raw.rsplit(":", 1)[0] if raw.count(":") == 1 else raw


def _origin_host_of(url: str | None) -> str | None:
    """The host name (no port) of the `--public-url` origin, lower case; None without one."""
    if not url:
        return None
    try:
        return request_host(urlparse(url).netloc) or None
    except ValueError:
        return None


_CONSENT_AUDIT_LOCK = threading.Lock()
_consent_fold_clock = time.monotonic   # the clock of the one second window of folded refusals (tests set their own)


def project_manifest(root: Path, fallback: dict | None = None) -> dict:
    """The project manifest read now (delivery mode may change while the server runs); unreadable = `fallback` or {}."""
    try:
        return read_project(root)[1]
    except (OSError, ValueError, TypeError, yaml.YAMLError):
        return fallback if fallback is not None else {}


PAGE_TITLE = "<title>{}</title>".format(i18n.t("pl", "ui.page.title")).encode("utf-8")


def page_with_language(body: bytes, lang: str) -> bytes:
    """The page `index.html` with `<html lang="…">` of the project language. The asset carries the static default `lang="pl"` (it is
    served as it is for `pl`, byte for byte); a project in another supported language gets its code instead (the first and only
    occurrence) and the `<title>` its text from the catalog (`ui.page.title`; the heading "Wczytuję status…" stays until the first status), and `app.js` keeps it in step with the `lang` of the status afterwards."""
    if lang == i18n.DEFAULT_LANGUAGE or lang not in i18n.SUPPORTED_LANGUAGES:
        return body
    body = body.replace(b'<html lang="pl">', f'<html lang="{lang}">'.encode("ascii"), 1)
    title = html.escape(i18n.t(lang, "ui.page.title"), quote=False).encode("utf-8")   # the `<title>` is static until the first status: only the Polish default is replaced
    return body.replace(PAGE_TITLE, b"<title>" + title + b"</title>", 1)


def skill_assets(layerset) -> tuple[dict[str, Path], Path | None]:
    """({asset name: Path}, descriptions.json Path) of the `dashboard` skill in the active layers: `LayerSet.skill_files`
    (per file the later layer wins, links skipped), the same rule the generator and `prototype` assets use. Only names of
    the asset allowlist (`[\\w-]+.(html|css|js|svg)` directly in `assets/`) are served."""
    files = layerset.skill_files(SKILL)
    assets = {}
    for rel, (_layer, path) in files.items():
        name = rel[len(ASSETS_PREFIX):] if rel.startswith(ASSETS_PREFIX) else ""
        if ASSET_NAME_RE.fullmatch(name):
            assets[name] = path
    found = files.get(DESCRIPTIONS_FILE)
    return assets, found[1] if found else None


def descriptions_path(path: Path | None, lang: str) -> Path | None:
    """The descriptions file for the project language: `descriptions.<lang>.json` next to `descriptions.json` (the same layer) for a
    supported language other than the default; a missing, non-regular or linked file = the Polish `descriptions.json`."""
    if path is None or lang == i18n.DEFAULT_LANGUAGE or lang not in i18n.SUPPORTED_LANGUAGES:
        return path
    sibling = path.with_name(f"descriptions.{lang}.json")
    try:
        if sibling.is_file() and not sibling.is_symlink():
            return sibling
    except OSError:
        pass
    return path


def load_descriptions(path: Path | None, lang: str = i18n.DEFAULT_LANGUAGE) -> dict:
    """Static descriptions of steps, acts and gates (tooltips): `descriptions.json` of the skill, `{key: {title, text}}`;
    for a project in another supported language its `descriptions.<lang>.json` when present (fallback: the Polish file)."""
    path = descriptions_path(path, lang)
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path else {}
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict) and isinstance(v.get("text"), str)}


# --------------------------------------------------------------------------- live state

def _plan_format_refusal(lang: str, error) -> dict:
    """The refusal of a plan that breaks the format rules F1-F6: `error` is the WHOLE list in the project language (never cut: the page shows
    `error` as it is), `violations` the same as `[{rule, line, message}]`."""
    return {"error": i18n.t(lang, "srv.http.planFormat", list=status_core.plan_violations_text(error.violations)),
            "code": error.code, "violations": error.violations}


def _who_fields(who: dict | None) -> dict:
    """The keyword arguments of `status.record_approval` for `who` (`{by, role, session[, identity]}`; `identity`: the source of an identity
    session, `owner`): nothing for a caller without a session."""
    if not who:
        return {}
    return {key: who[key] for key in ("by", "role", "session", "identity") if who.get(key)}


_MS_SIG_LOCK = threading.Lock()
_MS_SIGS: dict = {}   # (source, worktree checkouts) -> (time, token of the board that made it, signature): `Board._milestone_signature`


# the ignore files of the tree that `specs_info` may match (probes `docs/specs/x.md`, `docs/plans/x.md`)
IGNORE_FILES = (".gitignore", "docs/.gitignore", "docs/specs/.gitignore", "docs/plans/.gitignore")


def _entries(folder) -> list:
    """The entries of one listing; [] for a folder that is missing or cannot be read."""
    try:
        with os.scandir(folder) as scan:
            return list(scan)
    except OSError:
        return []


def _is_folder(entry, follow_symlinks: bool = True) -> bool:
    try:
        return entry.is_dir(follow_symlinks=follow_symlinks)
    except OSError:
        return False


def _named(entries, suffix: str) -> list[str]:
    """The paths of the entries whose name ends with `suffix` (the case as the file system of the platform compares it, like `Path.glob`)."""
    return [entry.path for entry in entries if os.path.normcase(entry.name).endswith(suffix)]


def _stamp(path) -> tuple | None:
    """`(mtime_ns, size, inode)` from `os.stat`, never from a listing (on Windows an entry of a listing has no inode and may be old for a file
    that is being appended to); None for a file that is not there."""
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size, info.st_ino


class Board:
    """Server state: project, file watcher and the version counter for SSE. The status itself is `build_status`."""

    def __init__(self, root: Path, default_plan: str | None = None, poll: float = 1.0,
                 heartbeat: float = 15.0, prototype_port: int = engine.PROTOTYPE_PORT,
                 approvals: bool = True, session_url: str | None = None, approve_hosts: tuple[str, ...] = (),
                 read_hosts: tuple[str, ...] = (),
                 assets: dict[str, Path] | None = None, descriptions: Path | None = None, manifest: dict | None = None,
                 probe_prototype: bool = True, language: "i18n.ServerLanguage | None" = None):
        self.root = Path(root).resolve()
        self.language = language or i18n.ServerLanguage()   # settled once at the start of the server (flag, machine key); None = the manifest of the tab decides
        self.approvals = approvals   # False (`--no-approvals`): every consent is refused (`approvals_disabled`); there is no token
        self._tabs: TabRegistry | None = None   # the registry that wraps this board for `make_server` (one per board, so both sockets share it)
        self.session_url = session_url if session_url_ok(session_url) else None
        self.assets = dict(assets or {})
        self.descriptions = descriptions
        self._manifest = manifest
        self._approve_lock = threading.Lock()
        self._ahead: tuple[tuple, float, dict] = ((), 0.0, {})
        self._base_watch: tuple | None = None    # (stamp of the manifest, `delivery.base`) of `_delivery_base`
        self._layer_watch: tuple | None = None   # (config path and its stamp, files) of `_layer_files`
        self.approve_hosts = LOOPBACK_HOSTS | {h.strip().lower() for h in approve_hosts if h.strip()}
        # Host names of viewers through a tunnel or a proxy (`--read-host`): the page answers under them. Whether a request may CONSENT is decided
        # by its session and by where it comes from (locally or through TLS), never by the Host name.
        self.read_hosts = frozenset(h.strip().lower() for h in read_hosts if h.strip())
        self.default_plan = default_plan
        self.poll = poll
        self.heartbeat = heartbeat
        self.prototype_port = prototype_port
        self.prototype_host = "127.0.0.1"   # where `prototype_up` looks (the bind of the prototype origin of this server)
        self.origin_port = None          # the board of the start directory: the port of the prototype origin of this server (the page's with `--single-origin`)
        self.foreign_origin_port = None  # any other board: that port; its `prototype.port` equal to it is not ITS prototype server
        self.version = 0
        self.changed_at = time.time()
        self.cond = threading.Condition()
        self.stop = threading.Event()
        # The counters of the SSE streams belong to the SERVER: a board of another tab counts into `sse_owner` (the default board, which every tab of a
        # registry points to), so the limits are global. `sse_local` counts the streams of this board only (the observer watches a board that has some).
        self.sse_clients = 0
        self.sse_by_role: dict[str, int] = {}   # streams of the two-port sockets, by role (`sse_clients` stays the total)
        self.sse_owner: Board = self
        self.sse_local = 0
        self._wait_state = None   # (signature, time, flag) of the last full `light_waiting` (`waiting_cached`)
        self.history_count = 0   # `done` + `archived` plans of this tab, counted by `light_waiting` from the plans it lists anyway (the counter of the tab bar)
        self.clock = time.monotonic   # the clock of `touch`; the registry gives its boards the clock of the observer (one clock for "asked for" and "watched")
        self.last_request: float | None = None   # `clock()` of the last request that asked for this tab (`touch`)
        self.next_check = 0.0   # the observer checks this board's signature when its clock passes this
        self._check_lock = threading.Lock()   # one `check_once` at a time (the observer, the requests, the writes): an older signature never replaces a newer one
        self._catch_up_lock = threading.Lock()   # the first requests after a break wait for one look (`catch_up`)
        self.probe_prototype = probe_prototype   # False: the manifest of the tab names no `prototype.port`, so there is no prototype to look for
        self._store: tuple[float, Path] | None = None
        self._proto = (0.0, False)
        self._accept: tuple[tuple, float, dict] = ((), 0.0, {})
        self._ms_lock = threading.Lock()
        self._ms_fields: tuple | None = None   # (key, time, fields) of `milestone_fields`: computed once per change of the watched files, not per request
        self._ms_watch: tuple | None = None    # (time, source, worktree checkouts) of `_milestone_watch`
        self._ms_token = object()   # who made a shared signature of the milestones (`_milestone_signature`)
        self._checked: float | None = self.clock()   # `clock()` at the start of the last completed look at the files
        self._sig = self.signature()

    def manifest(self) -> dict:
        self._manifest = project_manifest(self.root, self._manifest)
        return self._manifest

    def lang(self, fresh: bool = False) -> str:
        """The language of the server for the texts of the answers: the flag or the key of the machine (settled at the start, never read again here),
        else the manifest of the tab. The cached manifest serves the routes that anyone may reach (a refusal does not read the file); `fresh`
        re-reads it (the consent paths)."""
        if self.language.fixed:
            return self.language.fixed
        if fresh or self._manifest is None:
            self.manifest()
        return self.language.of(self._manifest)

    # --- watcher
    def touch(self, now: float | None = None) -> None:
        """A request asked for this tab: the observer keeps its signature fresh for `WATCH_GRACE_S` seconds."""
        self.last_request = self.clock() if now is None else now

    CATCH_UP_S = 2.0   # `catch_up` trusts a look at the files this young (or three polls: a watched board is never looked at less often)

    def catch_up(self) -> None:
        """Before a request of this tab is answered: nobody looks at the files of a tab that nobody watches (`Observer.watched`), so after a break
        look now. The answer, the `hello` of a new stream and what is kept per `version` (`milestone_fields`) then belong to the files of this
        moment. A look that fails is logged and does not fail the request."""
        def young() -> bool:
            return self._checked is not None and 0 <= self.clock() - self._checked < max(3 * self.poll, self.CATCH_UP_S)

        if young():
            return
        with self._catch_up_lock:
            if young():
                return
            try:
                self.check_once()
            except Exception as exc:  # noqa: BLE001 - the page is built from the files anyway
                log(f"observer: {exc!r}")

    def watched_paths(self) -> list[Path]:
        """Every file the watcher looks at: those of this tab and those of the milestones (`_milestone_paths`, statted by `_milestone_signature`)."""
        return self._own_paths() + self._milestone_paths()

    def _own_paths(self) -> list[Path]:
        """`_own_files` as paths, with the files of a run that are looked for before they exist."""
        return [Path(path) for path in self._own_files(missing=True)[0]]

    def _own_files(self, missing: bool = False) -> tuple[list[str], list[str]]:
        """`(files of this tab, slugs of the prototypes with a writing marker)`. Each folder is listed once, and a listing gives names and kinds only:
        what a file looks like comes from `os.stat` (`signature`). `missing`: also the journal and the consents of a run that has none yet (a
        listing already says that there is nothing to stat). Strings, not `Path`: this runs every tick."""
        join = os.path.join
        root = os.fspath(self.root)

        def under(rel: str) -> str:
            return join(root, *rel.split("/"))

        files = [under(MANIFEST)]
        for folder in engine.DOC_DIRS:
            base = under(folder)
            files.append(base)
            files.extend(_named(_entries(base), ".md"))
        runs = under(RUNS_DIR)
        files.append(runs)
        for run in _entries(runs):
            if not _is_folder(run):
                if os.path.normcase(run.name).endswith(".json"):   # the checkpoint records `<run-id>.json`, `<run-id>.<n>.json`: one
                    files.append(run.path)                          # overwritten in place leaves the mtime of the folder
                continue
            inside = _entries(run.path)
            files.append(run.path)
            files.extend(_named(inside, ".md"))
            present = {os.path.normcase(entry.name): entry for entry in inside}
            # the consents; the journal of sub-mind runs and review rounds (N16): a new line refreshes the page
            files.extend(join(run.path, name) for name in (RUN_APPROVALS, "agents.jsonl") if missing or name in present)
            tests = present.get("tests")   # the event files of the test runs (180-A): a new line refreshes the page
            if tests is None or not _is_folder(tests, follow_symlinks=False):
                continue
            files.append(tests.path)
            for step in _entries(tests.path)[:200]:
                if _is_folder(step, follow_symlinks=False):
                    files.append(step.path)
                    logs = [(int(entry.name[:-6]), entry.path) for entry in _entries(step.path)
                            if os.path.normcase(entry.name).endswith(".jsonl") and entry.name[:-6].isascii() and entry.name[:-6].isdecimal()]
                    files.extend(path for _number, path in sorted(logs, key=lambda log_file: log_file[0])[-10:])
        writing = []
        for prototype in _entries(under(engine.PROTOTYPES_DIR)):
            if not _is_folder(prototype):
                continue
            found = {os.path.normcase(entry.name): entry.path for entry in _entries(prototype.path)}
            # `index.html`: the hashes of the screens, an accepted screen may go stale
            files.extend(found[name] for name in ("prototype.json", "comments.json", "questions.json", ".writing.json", "index.html") if name in found)
            if ".writing.json" in found:
                writing.append(prototype.name)
        # `specs.tracked` (`specs_info`, `git check-ignore`): the rules of the tree, and `info/exclude`, whose match of a parent folder hides them
        files.extend(under(name) for name in IGNORE_FILES)
        files.extend(self._layer_files())
        files.extend(map(os.fspath, self._feedback_paths()))
        git, common = (os.fspath(path) for path in self._git_dirs())
        files.extend((join(git, "HEAD"), join(common, "info", "exclude")))
        branch = self._branch(Path(git))
        if branch:
            files.append(join(common, "refs", "heads", *branch.split("/")))
        files.extend(self._remote_files(common))
        # also while they do not exist, and past the limit of the walk
        for name in {branch, self._delivery_base(), "HEAD", "main", "master"} - {None}:
            files.append(join(common, "refs", "remotes", "origin", *name.split("/")))
        return list(dict.fromkeys(files)), writing

    REMOTE_REFS_LIMIT = 2000   # loose refs under `refs/remotes/origin` (a clone packs them; a fetch writes only the ones it moved)

    def _remote_files(self, common) -> list[str]:
        """What a push or a fetch changes, and the origin of the links: `config`, `packed-refs` and every loose ref of origin. Every one of them,
        not only the branch and the base: "CP" may deliver to another branch (`Oddanie:`), and a branch that origin does not have counts its commits
        against all of them (`git_ahead`)."""
        common = os.fspath(common)
        files = [os.path.join(common, "config"), os.path.join(common, "packed-refs")]
        folders = [os.path.join(common, "refs", "remotes", "origin")]
        left = self.REMOTE_REFS_LIMIT
        while folders and left > 0:
            for entry in _entries(folders.pop()):
                if _is_folder(entry, follow_symlinks=False):
                    folders.append(entry.path)
                elif left > 0:
                    files.append(entry.path)
                    left -= 1
        return files

    def _delivery_base(self) -> str | None:
        """`delivery.base`, the manifest parsed only when its file changed (a tick must not parse YAML)."""
        stamp = _stamp(os.path.join(self.root, *MANIFEST.split("/")))
        if self._base_watch is None or self._base_watch[0] != stamp:
            self._base_watch = (stamp, engine.read_delivery(self.manifest()).get("base"))
        return self._base_watch[1]

    def _layer_files(self) -> list[str]:
        """The machine config and `layer.yaml` of every layer it names: the `feedback` of the status reads them (the trusted targets of the machine,
        the `feedback:` section of a layer). The config is parsed only when its file changed; no process is started (unlike `load_layer_project`)."""
        path = layer_config_path()
        key = (str(path), _stamp(path))
        if self._layer_watch is None or self._layer_watch[0] != key:
            files = [str(path)]
            try:
                files.extend(os.path.join(layer.root, LAYER_FILE) for layer in load_machine_config(path).layers.values())
            except (LayerError, OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, yaml.YAMLError):
                pass
            self._layer_watch = (key, files)
        return self._layer_watch[1]

    def _git_dirs(self) -> tuple[Path, Path]:
        """`(git dir, common dir)` of the checkout from `.git` files (`engine.git_locations`): for a linked worktree `.git` is a FILE naming its own git
        directory (HEAD) and the common one (branch refs, packed-refs, origin refs). Git is not run; an unreadable `.git` is the plain `<root>/.git`."""
        try:
            found = engine.git_locations(self.root)
        except (OSError, ValueError):
            found = None
        if found is None:
            return self.root / ".git", self.root / ".git"
        return found[0], found[1]

    @staticmethod
    def _branch(git: Path) -> str | None:
        try:
            head = decode_text(engine.read_inside(git, git / "HEAD", 4096)).strip()   # no link on the way: a `HEAD` that is a link names no branch
        except (OSError, ValueError):
            return None
        return head[4:].strip().removeprefix("refs/heads/") or None if head.startswith("ref:") else None

    FEEDBACK_WATCH_LIMIT = 200
    STORE_TTL_S = 30.0

    def _feedback_store(self) -> Path:
        """The feedback store the watcher looks at, from `.git` files only (`dashboard_worktrees.feedback_store_root`; no `git`, so a tick starts no process),
        kept `STORE_TTL_S` seconds. What is not a git project (or a submodule, a bare repository) watches `<root>/.skillsync/feedback`, which is
        also what `feedback.store_root` answers there. The write paths keep `feedback.store_root`."""
        now = time.monotonic()
        if self._store is not None and now - self._store[0] < self.STORE_TTL_S:
            return self._store[1]
        found = dashboard_worktrees.feedback_store_root(self.root)
        store = Path(found) if found else self.root.joinpath(*dashboard_worktrees.STORE_DIR)
        self._store = (now, store)
        return store

    def _feedback_paths(self) -> list[Path]:
        """The feedback store of the MAIN checkout (a card works in a worktree, the page in the main one): the consents file (also before it exists) and the newest
        draft, preview and result files, so a new preview, a consent or a send record refreshes the page. A missing store is no error."""
        store = self._feedback_store()
        paths = [store / feedback.APPROVALS_FILE]
        try:
            if store.is_dir() and not store.is_symlink():
                pattern = re.compile(r"F([1-9][0-9]{0,5})[.](?:json|preview[.]json|sent[^/]*[.]json|sending[.]json)")
                names = [(int(m.group(1)), name) for name in os.listdir(store) if (m := pattern.fullmatch(name))]
                paths.extend(store / name for _, name in sorted(names, reverse=True)[:self.FEEDBACK_WATCH_LIMIT])
        except OSError:
            pass
        return paths

    MILESTONE_WATCH_FILES = 200   # newest `M*.md` names of the milestone folder of the source (the parser reads at most `milestones.MAX_FILES` = 200)
    MILESTONE_WATCH_WORKTREES = 64   # entries of `<common>/worktrees/`, in the order and to the limit of the parser (`milestone_source.MAX_WORKTREES`)
    MILESTONE_SIG_SHARE_S = 0.5   # the stat pass of one source is shared by the other tabs of the same pass of the observer (see `_milestone_signature`)

    def _milestone_watch(self) -> tuple:
        """`(source, worktree checkouts)` the milestone fields of this tab are read from (CORE-2100), from `.git` files only (no `git`), kept
        `STORE_TTL_S` seconds: the source checkout (`milestone_source.detect_source`; None when it cannot be detected) and, only when the source has
        the files, the checkouts named by the `gitdir` files of the linked worktrees of its repository (unverified: watching is a `stat`, never a
        read), in the order of the parser (newest names first, at most `MILESTONE_WATCH_WORKTREES`). A project without milestone files watches nothing
        more. A source whose repository cannot be read (`Undetectable`, a race with a removed worktree) watches its own files only."""
        now = time.monotonic()
        cached = self._ms_watch
        if cached is not None and now - cached[0] < self.STORE_TTL_S:
            return cached[1], cached[2]
        source, checkouts = None, []
        try:
            from .. import milestone_source as msrc
            from .. import milestones as ms
            try:
                source = Path(msrc.detect_source(self.root))
            except msrc.Undetectable:
                source = None
            if source is not None and any(os.path.lexists(source / rel) for rel in (ms.MILESTONE_DIR, ms.RELEASES_PATH)):
                checkouts.append((source, ""))   # the source itself (a worktree tab does not watch its plans otherwise)
                try:
                    location = msrc.locate(str(source))
                except msrc.Undetectable:
                    location = None
                if location is not None:
                    base = os.path.join(location.common_dir, "worktrees")
                    names = sorted(os.listdir(base), reverse=True) if os.path.isdir(base) else []
                    for name in names[:self.MILESTONE_WATCH_WORKTREES]:
                        try:
                            value = decode_text(engine.read_inside(Path(base), Path(base, name, "gitdir"), 4096)).strip()   # no link on the way
                        except (OSError, ValueError):
                            continue
                        checkout = os.path.dirname(os.path.normpath(os.path.join(base, name, value)))
                        checkouts.append((Path(checkout), location.relative or ""))
        except (OSError, ValueError, ImportError):
            pass
        self._ms_watch = (now, source, checkouts)
        return source, checkouts

    def _milestone_paths(self) -> list[Path]:
        """The files the milestone view depends on (`_milestone_files`, as paths)."""
        return [Path(path) for path in self._milestone_files()]

    def _milestone_files(self) -> list[str]:
        """The files the milestone view depends on: the milestone files, the release plan, the cache of the tracker reads and the manifest of the
        source checkout; for the source and every worktree its `docs/plans` (the folder and as many newest names as the parser reads,
        `milestone_source.MAX_PLANS`: a changed plan with a `Milestone:` line changes the readiness) and the markers that exclude a worktree from
        the page or attach it (`.skillsync/no-dashboard`, `.skillsync/dashboard-attach`, in the checkout and in the project directory: the fields
        name nothing of an excluded worktree, so a new marker must give new fields). Strings, not `Path`: at the limits (64 worktrees with 1000
        plans) the observer stats 64 000 names per pass."""
        source, checkouts = self._milestone_watch()
        if source is None:
            return []
        from .. import milestone_source as msrc
        from .. import milestone_tracker as mt
        from .. import milestones as ms
        join = os.path.join
        top = os.fspath(source)
        paths = [join(top, *ms.RELEASES_PATH.split("/")), join(top, *mt.CACHE_PATH.split("/")), join(top, *MANIFEST.split("/"))]
        folders = [(join(top, *ms.MILESTONE_DIR.split("/")), self.MILESTONE_WATCH_FILES)]
        for checkout, relative in checkouts:
            checkout = os.fspath(checkout)
            project = join(checkout, relative) if relative else checkout
            for base in dict.fromkeys((checkout, project)):
                paths.extend((join(base, ".skillsync", "no-dashboard"), join(base, ".skillsync", "dashboard-attach")))
            folders.append((join(project, "docs", "plans"), msrc.MAX_PLANS))
        for folder, limit in folders:
            paths.append(folder)
            try:
                if os.path.isdir(folder) and not os.path.islink(folder):
                    names = sorted((name for name in os.listdir(folder) if name.endswith(".md")), reverse=True)[:limit]
                    prefix = folder + os.sep
                    paths.extend(prefix + name for name in names)
            except OSError:
                continue
        return paths

    def _milestone_signature(self) -> tuple:
        """`(path, mtime_ns, size)` of `_milestone_paths` that exist. Every tab of one project watches the same source, so one pass of the observer
        stats it once: a tab takes the signature another tab made less than `MILESTONE_SIG_SHARE_S` seconds ago; its own signature it always makes
        again (a tab checked twice sees its own change at once). A change between the two is seen at the next pass."""
        source, checkouts = self._milestone_watch()
        if source is None:
            return ()
        key = (str(source), tuple(str(checkout) for checkout, _relative in checkouts))
        now = time.monotonic()
        with _MS_SIG_LOCK:
            hit = _MS_SIGS.get(key)
        if hit is not None and hit[1] is not self._ms_token and now - hit[0] < self.MILESTONE_SIG_SHARE_S:
            return hit[2]
        sig = []
        stat_of = os.stat
        for path in self._milestone_files():
            try:
                info = stat_of(path)
            except OSError:
                continue
            sig.append((path, info.st_mtime_ns, info.st_size))
        found = tuple(sig)
        with _MS_SIG_LOCK:
            _MS_SIGS[key] = (now, self._ms_token, found)
            while len(_MS_SIGS) > 64:   # one entry per source of the server; a bound for a long-lived process
                _MS_SIGS.pop(next(iter(_MS_SIGS)))
        return found

    MILESTONE_CACHE_S = 30.0   # a safety net: the fields are computed again after this many seconds even when nothing watched has changed

    def milestone_fields(self, root, plans) -> dict:
        """`dashboard._milestone_fields`, kept while the watched files are the same (`version`) and the plan links of this tab are the same: the
        project data is computed once per change, not for every request (spec, "Serwer liczy dane projektu raz na odświeżenie")."""
        key = (self.version, tuple((row.get("path"), row.get("status"), tuple(row["milestoneLine"])) for row in plans if row.get("milestoneLine")))
        with self._ms_lock:
            hit = self._ms_fields
            if hit is not None and hit[0] == key and time.monotonic() - hit[1] < self.MILESTONE_CACHE_S:
                return json.loads(hit[2])
            fields = engine._milestone_fields(root, plans)
            frozen = json.dumps(fields, ensure_ascii=False)
            self._ms_fields = (key, time.monotonic(), frozen)
        return json.loads(frozen)

    def signature(self) -> tuple:
        """`(path, mtime_ns, size, inode, ctime_ns)` of the files of `_own_files` that exist, the validity of the writing markers and the
        milestones. The change time sees a rewrite in place that restores the mtime, as the keys of the caches do (not on Windows, where
        `st_ctime` is the creation time)."""
        files, writing = self._own_files()
        sig = []
        stat_of = os.stat
        for path in files:
            try:
                info = stat_of(path)   # never `DirEntry.stat`: on Windows it has no inode and may be old for a file that is being appended to
            except OSError:
                continue
            sig.append((path, info.st_mtime_ns, info.st_size, info.st_ino, info.st_ctime_ns))
        # A writing marker expires without any file change: its validity is part of the signature, so the page refreshes then too.
        for slug in writing:
            valid = engine.prototype_writing(self.root, slug) is not None
            sig.append((f"writing:{slug}", int(valid), 0))
        milestones = self._milestone_signature()
        if milestones:   # one entry: the files of the source and of the worktrees (a project without them: the signature of 2.1.x)
            sig.append(("\x00milestones", 0, milestones))
        return tuple(sorted(sig))

    def check_once(self) -> bool:
        with self._check_lock:
            began = self.clock()
            sig = self.signature()
            changed = sig != self._sig
            if changed:
                self._sig = sig
                with self.cond:
                    self.version += 1
                    self.changed_at = time.time()
                    self.cond.notify_all()
            self._checked = began   # last: whoever finds the look young finds its `version` too
        return changed

    def watch_loop(self) -> None:
        while not self.stop.wait(self.poll):
            try:
                self.check_once()
            except Exception as exc:  # the watcher must not die
                log(f"observer: {exc!r}")

    # --- probes with caches (the engine calls them)
    def prototype_up(self) -> bool:
        if not self.probe_prototype or self.prototype_port == self.foreign_origin_port:   # no `prototype.port` in the manifest of this tab, or the port of this server's own origin: nothing to probe (never the port of another tab)
            return False
        ts, up = self._proto
        if time.time() - ts < 5:
            return up
        try:
            with socket.create_connection((self.prototype_host, self.prototype_port), timeout=0.3):
                up = True
        except OSError:
            up = False
        self._proto = (time.time(), up)
        return up

    def _accept_table(self) -> dict:
        """The in-memory table of the prototype readers: valid until `comments.json`/`index.html`/`prototype.json` (the title) of the
        prototypes change or for PROTO_CACHE_S seconds. A file is known by the whole stamp of the caches of the documents
        (`dashboard._doc_stamp`): a replacement that keeps the mtime is a change."""
        base = self.root / engine.PROTOTYPES_DIR

        def stamp(path):
            try:
                return engine._doc_stamp(os.stat(path))
            except OSError:
                return ()

        key = tuple(sorted((str(f), stamp(f)) for pat in ("*/comments.json", "*/index.html", "*/prototype.json")
                           for f in base.glob(pat)))
        cached_key, ts, table = self._accept
        if key != cached_key or time.time() - ts > PROTO_CACHE_S:
            table = {}
            self._accept = (key, time.time(), table)
        return table

    def prototype_acceptance(self, slug: str) -> dict | None:
        """Screen acceptance of a prototype (`dashboard.prototype_acceptance`, in-process, read-only), cached (`_accept_table`)."""
        table = self._accept_table()
        if slug not in table:
            table[slug] = engine.prototype_acceptance(self.root, slug)
        return table[slug]

    def prototype_overview(self, slug: str) -> dict | None:
        """`dashboard.prototype_overview` (acceptance, threads, comments after acceptance), cached like the acceptance."""
        table = self._accept_table()
        key = ("overview", slug)
        if key not in table:
            table[key] = engine.prototype_overview(self.root, slug)
        return table[key]

    def ahead(self, branch: str | None, head: str | None) -> dict:
        """`git_ahead` kept in memory until the branch/HEAD or what a push or a fetch writes changes, or for AHEAD_CACHE_S seconds."""
        remote = tuple((path, _stamp(path)) for path in self._remote_files(self._git_dirs()[1]))   # before git runs: a change meanwhile is seen by the next call
        key = (branch, head, remote)
        cached_key, ts, value = self._ahead
        if key != cached_key or time.time() - ts > AHEAD_CACHE_S:
            value = engine.git_ahead(self.root, branch)
            self._ahead = (key, time.time(), value)
        return value

    # --- status (the same JSON as `dashboard show`, plus the live state)
    def status(self, plan_rel: str | None = None) -> dict:
        data = self._status(plan_rel)
        lang = self.lang()
        if isinstance(data.get("result"), dict) and isinstance(data["result"].get("text"), str):
            data["result"] = result_html(data["result"], lang)
        return add_inline_html(data, lang)

    WAIT_RECHECK_S = 30.0   # `waiting_cached` computes again after this many seconds even when the files look unchanged (a safety net, e.g. a swapped symlink)

    def waiting_signature(self, head12: str | None = None):
        """What `light_waiting` depends on, from `stat` only (no file is opened): name, mtime and size of the plans and specs, of `checkpoints.md` and
        `approvals.jsonl` of every run, and the HEAD the consents are matched with."""
        root = str(self.root)
        parts: list = [head12]
        for folder in ("plans", "specs"):
            rows = []
            try:
                with os.scandir(os.path.join(root, "docs", folder)) as scan:
                    for item in scan:
                        if item.name.endswith(".md"):
                            try:   # one broken entry (a dangling link, a file that vanished) must not hide the others
                                info = item.stat()
                            except OSError:
                                rows.append((item.name, None))
                            else:
                                rows.append((item.name, info.st_mtime_ns, info.st_size))
            except OSError:
                pass
            rows.sort(key=repr)
            parts.append(tuple(rows))
        # a spec outside `docs/specs` that a plan points to (`docs/design`, `docs/domain`): `light_waiting` reads its status too
        rows = []
        for plan_row in parts[1]:   # the plans of the listing above (`_plan_content` is cached by the same stamp: no file is opened for a plan that did not change)
            if len(plan_row) != 3:
                continue
            with engine._PLAN_CACHE_LOCK:
                hit = engine._PLAN_CACHE.get(os.path.join(root, "docs", "plans", plan_row[0]))   # parsed by `light_waiting` (cold cache: no row yet, `waiting_cached` signs again after it)
            spec = hit[1][2] if hit else None
            if spec and not spec.startswith("docs/specs/"):
                path = engine.resolve_doc(Path(root), spec)
                try:
                    info = path.stat() if path is not None else None
                except OSError:
                    info = None
                rows.append((spec, info.st_mtime_ns, info.st_size) if info is not None else (spec, None))
        rows.sort(key=repr)
        parts.append(tuple(rows))
        runs = engine.runs_root(Path(root))
        rows = []
        if runs is not None:
            try:
                with os.scandir(runs) as scan:
                    for item in scan:
                        for name in ("checkpoints.md", engine.APPROVALS_FILE):
                            try:
                                info = os.stat(os.path.join(item.path, name))
                            except OSError:
                                rows.append((item.name, name, None))
                            else:
                                rows.append((item.name, name, info.st_mtime_ns, info.st_size))
            except OSError:
                pass
        rows.sort(key=repr)
        parts.append(tuple(rows))
        return tuple(parts)

    def waiting_cached(self, head12: str | None, now: float) -> bool:
        """`light_waiting` again only when `waiting_signature` moved (or `WAIT_RECHECK_S` passed): the refresh of the list every 2 s costs `stat` calls,
        not a read of every plan of every tab. `history_count` stays as the last full pass left it."""
        signature = self.waiting_signature(head12)
        last = self._wait_state
        if last is not None and last[0] == signature and now - last[1] < self.WAIT_RECHECK_S:
            return last[2]
        value = bool(self.light_waiting(head12))
        after = self.waiting_signature(head12)   # the plans are parsed now, so the specs they point to outside `docs/specs` are known
        if after[:3] + after[4:] != signature[:3] + signature[4:]:
            after = None   # a file changed while it was computed: the next refresh computes again
        self._wait_state = (after, now, value)
        return value

    def light_waiting(self, head12: str | None = None) -> bool:
        """"Does the session of this tab wait for the user", from the FILES only (no `git`, no `build_status`): the plan the status would pick, its `czeka na ...`
        status text, the newest `czeka:` of its checkpoints (`engine.waiting_items`), minus what `approvals.jsonl` of the run already holds (GO plan / GO implement
        given at all, CP / READY given for the HEAD of the tab). The light counterpart of `status()["waiting"]` for `worktrees[]`: it leaves out the waiting that
        needs the prototype or the questions of an expert, so it may say False where the status says True, never the other way round after a consent."""
        root = self.root
        resolve = engine._resolve_for_one_call()   # one `resolve_doc` per document; the files are then opened by `doc_open`, never by the checked path
        plans = engine.list_plans(root, resolve)
        chosen, plan_doc, plans, _auto = engine.open_chosen_plan(root, plans, None, resolve)   # a plan that cannot be opened now leaves `plans` (Z8)
        plan_text = None   # read from the handle and closed at once: it does not live through the lists of specs and records
        if plan_doc is not None:
            with plan_doc:
                plan_text = engine.read_masked(root / chosen["path"], engine.HEADER_BYTES, root, plan_doc)
        self.history_count = sum(1 for plan in plans if plan.get("status") in ("done", "archived"))   # no extra file is opened for it; the handle is closed by now
        specs = engine.list_specs(root, resolve)
        spec_act = engine.choose_spec_act(plans, specs, chosen)
        run_act = engine.choose_run_act(root, plans, specs, chosen) if not spec_act else None
        if spec_act or run_act:
            chosen = plan_text = None
        plan_info, fields = None, {}
        if chosen:
            text = plan_text
            _title, fields = engine.parse_header(text)
            status, status_text = engine.doc_status(text)
            plan_info = {"path": chosen["path"], "status": status, "statusText": status_text}
        spec_rel = spec_act["path"] if spec_act else engine.first_token(fields.get("spec"))
        spec_path = resolve(root, spec_rel) if spec_rel else None
        spec, spec_fields = None, {}
        if spec_path:
            try:
                with doc_open.open_doc(root, spec_path) as spec_doc:
                    spec_text = engine.read_masked(spec_path, engine.HEADER_BYTES, root, spec_doc)
            except OSError:   # gone or no regular file since the check: no spec
                spec_path = None
            else:
                _title, spec_fields = engine.parse_header(spec_text)
                status, status_text = engine.doc_status(spec_text)
                spec = {"path": spec_rel, "status": status, "statusText": status_text}
        run_id = (run_act if run_act else engine.spec_run_id(root, spec_rel, spec_fields) if spec_act and spec_path
                  else engine.first_token(fields.get("przebieg")))
        run: dict = {"checkpoints": []}
        directory = engine.run_dir(root, run_id)
        if directory is not None:
            checkpoints = directory / "checkpoints.md"
            try:   # a link, a file that is gone, no regular file: no log (the reader refuses them)
                with doc_open.open_doc(root, checkpoints) as log_doc:
                    log_text = engine.read_masked(checkpoints, engine.MAX_DOC_BYTES, root, log_doc)
            except OSError:
                pass
            else:
                _start, chronological = engine.parse_checkpoints(log_text)
                run["checkpoints"] = list(reversed(chronological))
        items = engine.waiting_items(run, spec, plan_info, None)
        if not items:
            return False
        given = engine.run_approvals(root, run_id) if directory is not None else []
        for item in items:
            word = str(item.get("word") or "").rstrip("!")
            if word in ("GO plan", "GO implement"):
                if any(entry.get("word") == word for entry in given):
                    continue
            elif word in ("CP", "READY") and head12:
                if any(entry.get("word") == word and str(entry.get("sha") or "").startswith(head12) for entry in given):
                    continue
            return True
        return False

    def _status(self, plan_rel: str | None = None) -> dict:
        return engine.build_status(
            self.root, plan_rel or self.default_plan, manifest=self.manifest(), approvals=self.approvals,
            session_url=self.session_url, prototype_port=self.prototype_port, version=self.version, lang=self.lang(),
            ahead=lambda _root, branch, head: self.ahead(branch, head), prototype_up=self.prototype_up,
            acceptance=lambda slug: self.prototype_acceptance(slug), overview=lambda slug: self.prototype_overview(slug),
            milestones=self.milestone_fields)

    # --- documents
    def _milestone_doc_paths(self) -> frozenset:
        """The paths of the group `milestones` of this tab (`dashboard.milestone_group`: only in the source checkout with the function on): the only
        documents of the milestones that `/api/doc` serves. A tab of a worktree, a project without the function or a hand-written `docs/releases.md`
        without a release heading has none, so such a path is a 404 there as before CORE-2100. The fields come from the cache of the status."""
        try:
            group = engine.milestone_group(self.root, self.milestone_fields(self.root, engine.list_plans(self.root)))
        except Exception:  # noqa: BLE001 - no group: no document of the milestones (the page never breaks on them)
            return frozenset()
        return frozenset(item["path"] for item in group["items"]) if group else frozenset()

    def doc(self, rel: str | None) -> dict | None:
        path = engine.resolve_doc(self.root, rel)
        if not path and engine.is_milestone_doc_rel(rel) and rel in self._milestone_doc_paths():
            path = engine.resolve_milestone_doc(self.root, rel)
        if not path:
            return None
        try:   # the file that is opened is the one that is read (no link on the way, no gap after the check); what cannot be opened is no document: 404, never a 500
            with doc_open.open_doc(self.root, path) as handle:
                size, mtime = handle.info.st_size, handle.info.st_mtime
                text = engine.read_masked(path, engine.MAX_DOC_BYTES, self.root, handle)   # the whole document is masked BEFORE it is parsed or rendered: this route is served on the read socket without a login
        except OSError:
            return None
        title, _fields = engine.parse_header(text)
        # second layer, like `/api/status`: the whole answer is masked once more (the file name in `path` and in the fallback title is not part of the text)
        status = None if rel == engine.RELEASES_DOC else engine.doc_status(text)[0]   # a `Status:` there belongs to one release, not to the plan
        return redact({"path": rel, "title": title or path.stem, "status": status,
                       "mtime": engine._iso(mtime), "size": size, "truncated": size > MAX_DOC_BYTES,
                       "html": render_markdown(text, rel or "", lang=self.lang())})

    # --- consents (in-process, the shared core functions of status.py; no subprocess, no own jsonl writer)
    def approve(self, kind: str, rel: str, sha: str, plan: str | None = None, via: dict | None = None,
                plan_state: str | None = None, guard=None, worktree: str | None = None, who: dict | None = None, intent=None,
                shown: dict | None = None) -> tuple[int, dict]:
        """Consent from a button: only the action the page offers right now (the same file and sha).

        GO: `status.set_doc_status(..., expect_sha=sha)` rewrites the Status line (the consent itself), then
        `status.record_approval` writes the trail entry to the run's `approvals.jsonl` when the run directory exists
        (without a run there is no trail: `trail` = null; the session reads the consent from the Status line).

        `guard` (a callable, the server of tabs): called under the consent lock right before the write; False = 409 `tabChanged`, nothing written.
        `worktree`: the directory name of the tab, kept in the trail entry (audit only).
        `who` (`{by, role, session}`, audit only): the account (its pseudonym), the role and the short digest of the session of the page that gave the consent;
        written to the trail entry as `by`, `role`, `session` (never a token). None for a caller without a session (a test, the library).
        `intent` (a callable `(details) -> bool`, the HTTP handler): called under the consent lock right before the write with `{word, path, run, sha}`; it writes the
        audit line of the consent and checks the session again; False = nothing written, 503 `audit_unavailable` (the handler replaces it by the refusal of the
        session). `shown` (CP / READY, `{branch, target, mode, base}`): what the page showed; a difference from the current delivery = 409 `delivery_changed`.
        `guard` is asked again by the writer under its file lock, right before the write (a wait for that lock must not outlive the session).
        Every refusal carries `code`."""
        lang = self.lang(fresh=True)
        if not self.approvals:
            return 403, {"error": i18n.t(lang, "srv.http.approvalsOff"), "code": "approvals_disabled"}
        if kind not in APPROVE_KINDS or not isinstance(rel, str) or not isinstance(sha, str):
            return 400, {"error": i18n.t(lang, "srv.http.badRequest"), "code": "badRequest"}
        if kind in ("cp", "ready"):
            if plan_state is not None and (not isinstance(plan_state, str) or plan_state not in status_core.PLAN_STATUSES):
                return 400, {"error": i18n.t(lang, "srv.http.badRequest"), "code": "badRequest"}
            return self._approve_delivery(kind, rel, sha, plan if isinstance(plan, str) else None, via, plan_state, guard, worktree, who, intent, shown)
        word = APPROVE_KINDS[kind]
        with self._approve_lock:
            current = self.status(rel if kind == "plan" else None)
            offer = next((a for a in current["approvals"]["actions"] if a["kind"] == kind and a["path"] == rel), None)
            if offer is None:
                return 409, {"error": i18n.t(lang, "srv.http.notPossibleFor", word=word, rel=rel), "code": "notPossible"}
            if offer["state"] != "waiting":
                return 409, {"error": i18n.t(lang, "srv.http.inactive", word=offer["word"], reason=offer["reason"]), "code": "inactive"}
            if offer["sha"] != sha:
                return 409, {"error": i18n.t(lang, "srv.http.fileChanged"), "code": "fileChanged"}
            folder = "specs" if kind == "spec" else "plans"
            if guard is not None and not guard():
                return 409, {"error": i18n.t(lang, "srv.http.tabChanged"), "code": "tabChanged"}
            if kind == "plan":   # before the audit `intent` (nothing is announced for a refusal); `set_doc_status` checks the written bytes again
                try:
                    broken = status_core.plan_gate_for_file(self.root, rel, lang)
                except (OSError, ValueError, UnicodeDecodeError):
                    broken = []   # the writer below refuses such a file with its own reason
                if broken:
                    return 409, _plan_format_refusal(lang, status_core.PlanFormatError(broken, lang))
            if intent is not None and not intent({"word": word, "path": rel, "run": offer.get("run"), "sha": sha}):
                return 503, {"error": i18n.t(lang, "srv.http.auditUnavailable"), "code": "audit_unavailable"}
            try:
                texts = {"lang": lang} if kind == "plan" else {}   # the language of the refusal of a plan that breaks the format rules
                report = status_core.set_doc_status(self.root, rel, "approve", folder, expect_sha=sha, before_write=guard, **texts)
            except WriteRefused:
                return 409, {"error": i18n.t(lang, "srv.http.tabChanged"), "code": "tabChanged"}
            except status_core.PlanFormatError as error:   # the file changed between the check and the write: the same refusal (the `intent` line stays)
                return 409, _plan_format_refusal(lang, error)
            except (OSError, ValueError, TypeError, KeyError, UnicodeDecodeError) as error:
                return 409, {"error": i18n.t(lang, "srv.http.statusRefused", reason=status_core._message(error, 300)), "code": "statusRefused"}
            run_id = offer.get("run")
            trail = None
            if run_id:
                record = status_core.record_approval(self.root, word, run_id, sha=sha, source="dashboard", file=rel,
                                                     sha_after=report.get("sha"), via=via, worktree=worktree, **_who_fields(who))
                if record["status"] == "PASS":
                    trail = record["path"]
                else:
                    log(f"consent trail “{word}” not written: {record['reason']}")
            log(f"consent “{word}” for {rel} (sha {sha[:10]}, trail: {trail or 'no run'})")
        self.check_once()
        return 200, {"ok": True, "word": word, "file": rel, "trail": trail, "next": i18n.t(lang, "srv.http.nextHint")}

    def _approve_delivery(self, kind: str, run_id: str, sha: str, plan: str | None = None, via: dict | None = None,
                          plan_state: str | None = None, guard=None, worktree: str | None = None, who: dict | None = None, intent=None,
                          shown: dict | None = None) -> tuple[int, dict]:
        """CP / READY: `status.record_approval` into `.skillsync/runs/<run-id>/approvals.jsonl` with the sha of the HEAD
        shown on the page. The session checks the entry (word, sha = its HEAD) instead of a word typed in the terminal.
        `plan_state` (K13): the plan state the page showed (`planState` of the offer), passed to the writer as `expect_plan_state`: the writer compares it with
        the state read under the file lock and refuses a different one (`code: plan_state_changed`) = 409 (the plan was closed or reopened after the page
        was drawn, which no change of HEAD tells); absent = the state read by the writer, as before."""
        word = APPROVE_KINDS[kind]
        lang = self.lang()
        with self._approve_lock:
            current = self.status(plan)
            offer = next((a for a in current["approvals"]["actions"] if a["kind"] == kind), None)
            if offer is None or offer["path"] != run_id:
                return 409, {"error": i18n.t(lang, "srv.http.notPossible", word=word), "code": "notPossible"}
            if offer["state"] != "waiting":
                return 409, {"error": i18n.t(lang, "srv.http.inactive", word=word, reason=offer["reason"]), "code": "inactive"}
            if offer["sha"] != sha:
                return 409, {"error": i18n.t(lang, "srv.http.headChanged"), "code": "headChanged"}
            d = current["delivery"]
            if shown is not None and any(value != d.get(key) for key, value in shown.items()):
                return 409, {"error": i18n.t(lang, "srv.http.deliveryChanged"), "code": "delivery_changed"}
            if guard is not None and not guard():
                return 409, {"error": i18n.t(lang, "srv.http.tabChanged"), "code": "tabChanged"}
            if intent is not None and not intent({"word": word, "path": (current.get("plan") or {}).get("path"), "run": run_id, "sha": sha}):
                return 503, {"error": i18n.t(lang, "srv.http.auditUnavailable"), "code": "audit_unavailable"}
            record = status_core.record_approval(
                self.root, word, run_id, sha=sha, source="dashboard", target=d.get("target") if kind == "cp" else None,
                branch=d.get("branch"), plan=(current.get("plan") or {}).get("path"), ahead=d.get("ahead"),
                mode=d.get("mode"), via=via, expect_plan_state=plan_state, worktree=worktree, before_write=guard, **_who_fields(who))
            if record.get("code") == "write_refused":
                return 409, {"error": i18n.t(lang, "srv.http.tabChanged"), "code": "tabChanged"}
            if record.get("code") == "plan_state_changed":
                return 409, {"error": i18n.t(lang, "srv.http.planStateChanged"), "code": "plan_state_changed"}
            if record["status"] != "PASS":
                log(f"consent entry “{word}” not written: {record['reason']}")
                return 500, {"error": i18n.t(lang, "srv.http.saveFailed", reason=record["reason"]), "code": "saveFailed"}
            log(f"consent “{word}” for HEAD {sha[:10]} (run {run_id})")
        self.check_once()
        return 200, {"ok": True, "word": word, "file": record["path"], "next": i18n.t(lang, "srv.http.nextHint")}


    # Full literal keys (the i18n guard finds the keys used in code by their literals, so no key is built from a code).
    FEEDBACK_TEXT_KEYS = {"card": "srv.feedback.card", "no_preview": "srv.feedback.noPreview", "content_changed": "srv.feedback.contentChanged",
                          "stale": "srv.feedback.stale", "sent": "srv.feedback.sent", "scan": "srv.feedback.scan", "failed": "srv.feedback.failed"}

    def feedback_approve(self, draft: str, sha: str, via: dict | None = None, guard=None, tab: str | None = None,
                         session_root: Path | None = None, who: dict | None = None, intent=None) -> tuple[int, dict]:
        """Consent to send a feedback draft (`POST /api/feedback-approve`): `feedback.approve_from_preview` with `source='dashboard'`, the previewed
        content only (the full sha). No tracker call. The answer of a refusal is `{error, code}`: a fixed text of the catalogue, never a title, a body or a sha.
        The consent is global for the project: the store is the one of the MAIN checkout (`feedback.store_root`), whatever tab asks; `tab` is only the tab whose token
        was given (logged), `guard` is the same re-validation of that tab as for the other writes (False = 409 `tabChanged`). `who` and `intent` as in `approve`:
        the account of the session (logged; the audit line of `intent` carries it) and the audit-and-check right before the write (False = 503 `audit_unavailable`)."""
        lang = self.lang(fresh=True)
        if not self.approvals:
            return 403, {"error": i18n.t(lang, "srv.http.approvalsOff"), "code": "approvals_disabled"}
        with self._approve_lock:
            if guard is not None and not guard():
                return 409, {"error": i18n.t(lang, "srv.http.tabChanged"), "code": "tabChanged"}
            if feedback.card_alias(self.root):   # a card of THIS tab never consents; the session directory is checked again by `approve_from_preview`
                log(f"feedback consent {draft} refused (card, tab {tab or '-'})")
                return 403, {"error": i18n.t(lang, self.FEEDBACK_TEXT_KEYS["card"]), "code": "card"}
            try:
                session = feedback.open_session(session_root or self.root)
                if intent is not None and not intent({"word": "feedback", "draft": draft, "sha": sha}):
                    return 503, {"error": i18n.t(lang, "srv.http.auditUnavailable"), "code": "audit_unavailable"}
                result = feedback.approve_from_preview(session, draft, sha=sha, source="dashboard", require_view=True, tab=tab, before_write=guard)
            except WriteRefused:
                return 409, {"error": i18n.t(lang, "srv.http.tabChanged"), "code": "tabChanged"}
            except feedback.FeedbackError as error:
                code = error.code if error.code in self.FEEDBACK_TEXT_KEYS else "failed"
                log(f"feedback consent {draft} refused ({code}, sha {sha[:12]}, via {self._via_text(via)})")
                return (403 if code == "card" else 409), {"error": i18n.t(lang, self.FEEDBACK_TEXT_KEYS[code]), "code": code}
            except (ValueError, LayerError, yaml.YAMLError) as error:   # a project the session cannot be opened for: the refusal of a stale target, not a bad request
                log(f"feedback consent {draft} refused (session: {status_core._message(error, 120)})")
                return 409, {"error": i18n.t(lang, self.FEEDBACK_TEXT_KEYS["stale"]), "code": "stale"}
            log(f"feedback consent {draft} (sha {result['sha12']}, {'already recorded' if result['already'] else 'recorded'}, account {(who or {}).get('by') or '-'}, via {self._via_text(via)}, tab {tab or '-'})")
        self.check_once()
        return 200, {"ok": True, "draft": result["draft"], "sha12": result["sha12"], "approval": result["approval"], "already": result["already"]}

    @staticmethod
    def _via_text(via: dict | None) -> str:
        return f"{via.get('host', '')}:{via.get('port', '')}" if via else "-"


# --------------------------------------------------------------------------- tabs

class TabRegistry:
    """The tabs of one server: `tab id -> Board` and the tombstones of the tabs that went away.

    One tab = one `Board` (own root, cache and consent lock). A consent names its tab by the `id` in the body (the ids are public, in `/api/tabs`); the
    right to consent is the session of the request, not the tab. `id` is only a dictionary key (always matched against `dashboard_worktrees.ID_PATTERN`,
    never part of a path). A removed tab leaves a tombstone (at most `TOMBSTONES`, valid for `TOMBSTONE_TTL` seconds): a consent for it gets "gone" (410),
    any other unknown id is 404."""

    TOMBSTONES = 64
    TOMBSTONE_TTL = 600.0
    MISSING_ROUNDS = 2   # a tab that is not on the list of the project goes after this many consecutive refreshes (no flicker on a dismounted disk)

    def __init__(self, default_board: "Board", *, project=None, now=None):
        self.project = project
        self.server_id = dashboard_token.new_server_id()   # random per process: `/healthz` answers it, the state files and the pin directory carry it
        self._now = now or time.time
        self._lock = threading.RLock()
        self._boards: dict[str, Board] = {}
        self._entries: dict[str, dashboard_worktrees.Entry] = {}
        self._paths: dict[str, str] = {}   # id -> the normalised path, computed once at registration (the HMAC never touches the disk)
        self._tombs: list[tuple[str, str, float, str]] = []   # (id, normalised path, time, reason), oldest first; reason: removed | detached | inactive | limit
        self._pins: dict[str, str | None] = {}   # id -> its pin file (None: the directory the server was started in): a pinned tab outlasts the limit of the visible ones
        self._listeners: list = []   # called (without the lock) after the list of the tabs changed: the state files follow it
        self._sync_failed_at = None   # time (`_resync_clock`) of the last failed write of the state files; None after a success
        self._resync_clock = time.monotonic
        self._history_cache = None   # (key, time, answer) of `history_response`
        self._plans_cache = None   # (key, time, state) of `plans_state`
        self._plans_lock = threading.Lock()   # one build of the list at a time: the polls that arrive meanwhile wait for it and take its answer
        self._plans_failed_at = None   # time (`time.monotonic`) of the last background build of the list that failed; None after a success
        self._plans_refreshing = threading.Lock()   # held by the thread in the background that builds the list for `/api/status` (one at a time)
        self._plan_sources_cache = None   # (time, sources, problems) of `dashboard.plans` (the manifest of the main checkout is read at most `PLAN_SOURCES_CACHE_S` apart)
        self._logged: dict[str, float] = {}   # `log_limited` table of the registry (a lasting refusal is not logged on every refresh)
        self._synced = None   # `tabs_state()` as the state files hold it (`mark_synced`); False after a write that failed; None while no listener tracks it
        self.clock = time.monotonic   # of the boards' `touch` and the observer's "watched" (`set_clock`)
        self._history: dict[str, int] = {}   # id -> the number of `done`/`archived` plans, as of the last refresh of the list (with `_waiting`; 0 until one)
        self._waiting: dict[str, bool] = {}   # id -> "waits for the user" from the files, as of the last refresh of the list (`refresh_waiting`; False until one)
        self._shut: set[str] = set()   # ids of the tabs that cannot be removed (the start directory) and carry an exclusion now: their reads answer as for an unknown tab
        self._hidden: list[dict] = []   # `/api/tabs` `hidden[]`: {name, lastActivity, reason} of the last refresh (no path, no token, never an excluded one)
        self._missing: dict[str, int] = {}   # id -> consecutive refreshes in which the tab was not on the list (only `reconcile` touches it)
        path = dashboard_worktrees.normalize_path(default_board.root)
        self.default_id = dashboard_worktrees.tab_id(path, project.main_path if project else None)
        entry = dashboard_worktrees.Entry(self.default_id, path, os.path.basename(path) or path, "main" if self.default_id == "main" else "worktree",
                                          False, False, None, None, None)
        self._add(entry, default_board, path)

    # --- the verdict on the tab a consent names
    def lookup(self, tab_id) -> tuple[str, "Board | None"]:
        """`("ok", board)`, `("gone", None)` (a tab removed a moment ago: a tombstone) or `("unknown", None)` for the `id` of a consent. No token: the id is
        public and the right to consent is the session."""
        if not isinstance(tab_id, str) or dashboard_worktrees.ID_PATTERN.fullmatch(tab_id) is None:
            return "unknown", None
        with self._lock:
            board = self._boards.get(tab_id)
            if board is not None:   # a shut tab (the start directory with an exclusion) too: the write guard answers it with 409 `tabChanged`
                return "ok", board
        if self._tombstone(tab_id) is not None:
            return "gone", None
        return "unknown", None

    # --- the tabs
    def ids(self) -> list[str]:
        with self._lock:
            return list(self._boards)

    def board(self, tab_id: str) -> "Board | None":
        with self._lock:
            return self._boards.get(tab_id) if isinstance(tab_id, str) else None

    def _add(self, entry, board: "Board", path: str) -> None:
        with self._lock:
            self._boards[entry.id] = board
            self._entries[entry.id] = entry
            self._paths[entry.id] = path
            self._adopt_clock(board, self.clock)
            default = self._boards.get(self.default_id)
            if default is not None and default is not board:   # the limits belong to the server: one SSE counter for every tab
                board.sse_owner = default

    def register(self, entry, board: "Board | None" = None, *, notify: bool = True) -> str:
        """Add the tab of an `Entry` (a `Board` of its path is made unless one is given) and drop the tombstone of its id and path.
        A given `board` must have the root of the entry (ValueError otherwise: a board of another directory would be shown as this tab).
        `notify=False` leaves the listeners (the state file) to the caller: a swap at the limit must not publish the 17th tab."""
        if not isinstance(entry.id, str) or not dashboard_worktrees.ID_PATTERN.fullmatch(entry.id):
            raise ValueError("bad tab id")
        path = dashboard_worktrees.normalize_path(entry.path)   # the only disk access of the registration, outside the lock
        if board is not None and dashboard_worktrees.fold_case(dashboard_worktrees.normalize_path(board.root)) != dashboard_worktrees.fold_case(path):
            raise ValueError("the board does not belong to the path of the entry")
        fold = dashboard_worktrees.fold_case(path)   # the paths are compared as the file system does (letter case, NFC), not byte for byte
        with self._lock:
            self._sweep()
            if entry.id in self._boards and dashboard_worktrees.fold_case(self._paths[entry.id]) == fold:
                self._entries[entry.id] = entry
                return entry.id
        if board is None:
            board = self._new_board(path)
        with self._lock:
            if entry.id in self._boards:
                if dashboard_worktrees.fold_case(self._paths[entry.id]) == fold:   # registered meanwhile by another thread: keep that board, drop the new one
                    self._entries[entry.id] = entry
                    self._tombs = [stone for stone in self._tombs if stone[0] != entry.id and dashboard_worktrees.fold_case(stone[1]) != fold]
                    return entry.id
                if entry.id == self.default_id:   # the start directory is never replaced (`deregister` would stop its board and end the observer)
                    raise ValueError("the tab of the start directory cannot be replaced")
                self.deregister(entry.id)
            self._tombs = [stone for stone in self._tombs if stone[0] != entry.id and dashboard_worktrees.fold_case(stone[1]) != fold]
            self._add(entry, board, path)
        if notify:
            self._changed()
        return entry.id

    def _new_board(self, path: str) -> "Board":
        """A `Board` of another directory with the settings of the server (hosts, assets, approvals); its own manifest, cache and lock."""
        with self._lock:
            base = self._boards.get(self.default_id) or next(iter(self._boards.values()), None)
        if base is None:
            raise ValueError("no board to take the settings of the server from (the registry is empty)")
        port = _tab_prototype_port(path)   # the `prototype.port` of THIS tab's manifest; none = no prototype (never the port of the default tab)
        board = Board(Path(path), poll=base.poll, heartbeat=base.heartbeat, prototype_port=port or engine.PROTOTYPE_PORT, approvals=base.approvals,
                     session_url=base.session_url, approve_hosts=tuple(base.approve_hosts), read_hosts=tuple(base.read_hosts),
                     assets=base.assets, descriptions=base.descriptions, probe_prototype=port is not None, language=base.language)
        board.foreign_origin_port = base.origin_port
        if dashboard_worktrees.normalize_path(board.root) != path:   # the path moved between the registration and the board
            raise ValueError("the new board does not belong to the registered path")
        return board

    def claim_prototype_origin(self, port: int) -> None:
        """The prototype origin of this server listens on `port` for the start directory: no other tab takes that port for its own."""
        with self._lock:
            for tab_id, board in self._boards.items():
                if tab_id == self.default_id:
                    board.origin_port = port
                else:
                    board.foreign_origin_port, board._proto = port, (0.0, False)

    GONE_REASONS = ("removed", "detached", "inactive", "limit")

    def deregister(self, tab_id: str, *, tombstone: bool = True, notify: bool = True, reason: str = "removed") -> None:
        """Remove a tab: stop its `Board` (its SSE streams end) and leave a tombstone (none with `tombstone=False`: an excluded tab must not answer 410).
        `reason` is why the tab went (`removed`, `detached`, or `inactive` / `limit` for a worktree the view pushed out); the 410 and the page say it.
        An unknown id is ignored."""
        with self._lock:
            self._sweep()
            board = self._boards.pop(tab_id, None)
            entry = self._entries.pop(tab_id, None)
            path = self._paths.pop(tab_id, None)
            pin = self._pins.pop(tab_id, None)
            self._history.pop(tab_id, None)   # a tab that comes back under the same id starts at 0 again
            if board is None or entry is None or path is None:
                return
            if tombstone:
                self._tombs.append((tab_id, path, self._now(), reason if reason in self.GONE_REASONS else "removed"))
                del self._tombs[:-self.TOMBSTONES]
        if pin:   # the pin lasts until the tab goes
            try:
                os.unlink(pin)
            except OSError:
                pass
        board.stop.set()   # its SSE streams end (they release their slots of the server's counters); the observer no longer sees the board
        with board.cond:
            board.cond.notify_all()
        board._accept = ((), 0.0, {})   # the caches of a tab that is gone are not kept
        self._missing.pop(tab_id, None)
        if notify:
            self._changed()

    def _sweep(self) -> None:
        horizon = self._now() - self.TOMBSTONE_TTL
        self._tombs = [stone for stone in self._tombs if stone[2] > horizon][-self.TOMBSTONES:]

    def _tombstone(self, tab_id: str):
        with self._lock:
            self._sweep()
            return next((stone for stone in reversed(self._tombs) if stone[0] == tab_id), None)

    def gone_reason(self, tab_id) -> str:
        """Why the tab of a tombstone went: `removed`, `detached`, `inactive` or `limit` (`removed` without a tombstone)."""
        stone = self._tombstone(tab_id) if isinstance(tab_id, str) else None
        return stone[3] if stone is not None else "removed"

    def summary(self) -> list[dict]:
        """The tabs for `/api/tabs`: no secret."""
        with self._lock:
            return [{"id": e.id, "name": e.name, "path": e.path, "kind": e.kind, "branch": e.branch, "head": e.head, "current": e.id == self.default_id,
                     "history": self._history.get(e.id, 0)}
                    for e in self._entries.values() if e.id not in self._shut]

    def link_inputs(self) -> tuple[list[dict], list[dict]]:
        """`(entries, hidden)` for `plan_worktree_link.link_plan`: the views (no path) of the visible tabs and of the worktrees the last refresh kept out of them."""
        with self._lock:
            entries = [plan_worktree_link.entry_view(e) for e in self._entries.values() if e.id not in self._shut]
            hidden = [plan_worktree_link.hidden_view({"name": item.get("name")}, item.get("reason")) for item in self._hidden]
        return entries, hidden

    HIDDEN_MAX = 64

    def hidden_summary(self) -> list[dict] | None:
        """`hidden[]` of `/api/tabs`: the worktrees the last refresh kept out of the tabs, newest activity first, at most `HIDDEN_MAX`. None for a server
        without a project (the field is absent there)."""
        if self.project is None:
            return None
        with self._lock:
            return [dict(item) for item in self._hidden]

    def worktrees(self) -> list[dict]:
        """`worktrees[]` of the status JSON (only a server with more than one tab): `{id, name, path, kind, branch, head, current, lastActivity,
        waiting}`. The light summary of every tab: `branch`, `head` and `lastActivity` come from the last refresh of the registry (the observer
        reads them from the `.git` files and the run files, no `git`), `waiting` is the flag the last refresh of the list read from the files of the tab
        (`Board.light_waiting`, also for a tab nobody watches; False until the first refresh)."""
        with self._lock:
            rows = [(e, self._waiting.get(e.id, False)) for e in self._entries.values() if e.id not in self._shut]
        return [{"id": e.id, "name": e.name, "path": e.path, "kind": e.kind, "branch": e.branch, "head": e.head, "current": e.id == self.default_id,
                 "lastActivity": datetime.fromtimestamp(e.last_activity, timezone.utc).isoformat(timespec="seconds") if e.last_activity is not None else None,
                 "waiting": bool(waiting)} for e, waiting in rows]

    def tabs_state(self) -> list[dict]:
        """`tabs[]` of the state file: `{id, path, current}` (no token: there is none)."""
        with self._lock:
            ids = [tab_id for tab_id in self._paths if tab_id not in self._shut]   # a shut tab (excluded start directory) is not listed anywhere
        return [{"id": tab_id, "path": self._paths[tab_id], "current": tab_id == self.default_id} for tab_id in ids if tab_id in self._paths]

    def add_listener(self, listener) -> None:
        self._listeners.append(listener)

    def mark_synced(self, tabs) -> None:
        """What the state files hold after the listener wrote them: `tabs` when every write succeeded, False when one failed."""
        with self._lock:
            self._synced = tabs
            self._sync_failed_at = None if tabs is not False else self._resync_clock()

    RESYNC_BACKOFF_S = 30.0   # after a failed write of the state files `resync` waits this long (the write may retry on Windows and would hold the observer every 2 s)

    def resync(self) -> bool:
        """A write that failed (Windows refusing the replace for longer than the retry) must not stay failed until the next change of the list: when the tabs
        differ from what the files last got, call the listeners again. True when it did."""
        with self._lock:
            if not self._listeners or self._synced is None:   # nobody tracks the files (a registry without state files)
                return False
            synced = self._synced
            if synced is False and self._sync_failed_at is not None and self._resync_clock() - self._sync_failed_at < self.RESYNC_BACKOFF_S:
                return False
        if self.tabs_state() == synced:
            return False
        self._changed()
        return True

    def _changed(self) -> None:
        for listener in list(self._listeners):
            try:
                listener()
            except Exception as exc:  # noqa: BLE001 - a state file that cannot be rewritten must not break the registry
                log(f"tabs: {exc!r}")

    # --- pins (the directory a `dashboard serve` was run in outlasts the limit of the visible tabs)
    def pin(self, tab_id: str, file: str | None = None) -> None:
        with self._lock:
            if tab_id in self._boards:
                self._pins[tab_id] = file

    def is_pinned(self, tab_id: str) -> bool:
        with self._lock:
            return tab_id in self._pins

    def pin_file(self, tab_id: str) -> str | None:
        with self._lock:
            return self._pins.get(tab_id)

    def evictable(self) -> str | None:
        """The least active tab that is neither the main checkout, nor the default one, nor pinned: the one that makes room for a pin at the limit."""
        with self._lock:
            pool = [e for e in self._entries.values() if e.kind != "main" and e.id != self.default_id and e.id not in self._pins]
        pool.sort(key=lambda e: (e.last_activity is not None, e.last_activity or 0.0, e.name))
        return pool[0].id if pool else None

    def set_clock(self, clock) -> None:
        """One clock for the registry's boards (their `touch`) and the observer that judges whether a tab is watched."""
        with self._lock:
            self.clock = clock
            for board in self._boards.values():
                self._adopt_clock(board, clock)

    @staticmethod
    def _adopt_clock(board: "Board", clock) -> None:
        """The board keeps the time of its last look on its clock (`Board._checked`). A board that changes clocks forgets it: a look measured on
        the old clock says nothing about its age on the new one (`catch_up` would read it as young or as from the future). The same clock, as in
        a server (`time.monotonic` everywhere), changes nothing."""
        if board.clock is not clock:
            board.clock = clock
            board._checked = None

    def boards(self) -> list["Board"]:
        """The boards of the registered tabs (a snapshot)."""
        with self._lock:
            return list(self._boards.values())

    def pinned_paths(self) -> list[str]:
        """The normalised paths of the pinned tabs (the default one too): `discover` keeps them whatever their activity."""
        with self._lock:
            return [self._paths[tab_id] for tab_id in self._pins if tab_id in self._paths]

    def reconcile(self, found) -> bool:
        """Bring the tabs in line with a `dashboard_worktrees.discover` result (the refresh of the observer); True when a tab was added or removed.

        Every visible entry gets a tab (a new one only while the server has fewer than `MAX_VISIBLE`: the stale ones go first, the new one comes with the next
        refresh, so the registry never holds more than 16) and its `Entry` is renewed (HEAD, branch, activity). A tab that is not visible any more is removed
        only after `MISSING_ROUNDS` consecutive refreshes without it (an unmounted disk or a worktree being moved does not flicker); it leaves a tombstone
        (410 for a stale page) unless an exclusion removed it (`tombstone=False`: 404/403 as for a tab that never existed). The default tab (the directory the
        server was started in) is never removed, so the registry is never empty and a server whose start directory vanished stays up: its reads are empty
        and every write is refused by the re-validation (409 `tabChanged`)."""
        desired = {entry.id: entry for entry in found.tabs}
        reasons = getattr(found, "hidden_reasons", {})
        hidden = [{"name": e.name, "lastActivity": datetime.fromtimestamp(e.last_activity, timezone.utc).isoformat(timespec="seconds")
                   if e.last_activity is not None else None, "reason": reasons.get(e.id, "limit")} for e in found.hidden[:self.HIDDEN_MAX]]
        with self._lock:
            self._hidden = hidden   # `found.hidden` is already ordered by activity and holds no excluded entry
        excluded = set()
        for path in found.excluded:
            try:
                excluded.add(dashboard_worktrees.normalize_key(path))
            except (OSError, ValueError):
                continue
        changed = False
        for entry in found.tabs:
            with self._lock:
                known = entry.id in self._boards
                full = len(self._boards) >= dashboard_worktrees.MAX_VISIBLE
            if not known and full:
                continue
            try:
                before = known
                self.register(entry)
                changed = changed or not before
            except (ValueError, OSError) as exc:
                log_limited(self._logged, f"register:{entry.id}", f"tabs: {entry.name}: {exc}")
        with self._lock:
            registered = [(tab_id, self._paths[tab_id]) for tab_id in self._boards if tab_id != self.default_id and tab_id not in desired]
            for tab_id in list(self._missing):
                if tab_id in desired or tab_id not in self._boards:
                    del self._missing[tab_id]
        with self._lock:
            default_path = self._paths.get(self.default_id)
        try:
            shut_now = default_path is not None and dashboard_worktrees.normalize_key(default_path) in excluded
        except (OSError, ValueError):
            shut_now = False
        with self._lock:   # the start directory stays registered whatever happens to it; an exclusion only shuts it for reads and writes (the marker or the entry may go again)
            self._shut = {self.default_id} if shut_now else set()
        for tab_id, path in registered:
            self._missing[tab_id] = self._missing.get(tab_id, 0) + 1
            if self._missing[tab_id] >= self.MISSING_ROUNDS:
                try:
                    shut = dashboard_worktrees.normalize_key(path) in excluded
                except (OSError, ValueError):
                    shut = False
                why = reasons.get(tab_id)   # the verdict of the refresh that finally dropped the tab; no verdict = the worktree is gone
                self.deregister(tab_id, tombstone=not shut, reason=why if why in ("inactive", "limit") else "detached" if why in ("unattached", "trace") else "removed")
                changed = True
        return changed

    def refresh_waiting(self) -> None:
        """The `waiting` flag of every tab from its files (`Board.light_waiting`, no `git`): one tab that cannot be read keeps its last value and does not stop the others."""
        with self._lock:
            rows = [(e.id, e.head, self._boards.get(e.id)) for e in self._entries.values()]
        flags, counts = {}, {}
        for tab_id, head, board in rows:
            if board is None:
                continue
            try:
                flags[tab_id] = bool(board.waiting_cached(head, time.monotonic()))
                counts[tab_id] = int(board.history_count)
            except Exception as exc:  # noqa: BLE001 - a broken neighbour must not hide the others
                log(f"tabs: waiting {tab_id}: {exc!r}")
        with self._lock:
            for tab_id, flag in flags.items():
                if tab_id in self._boards:
                    self._waiting[tab_id] = flag
                    if tab_id in counts:
                        self._history[tab_id] = counts[tab_id]
            for tab_id in list(self._waiting):
                if tab_id not in self._boards:
                    del self._waiting[tab_id]
            for tab_id in list(self._history):
                if tab_id not in self._boards:
                    del self._history[tab_id]

    def is_shut(self, tab_id: str) -> bool:
        """True while the tab (the start directory, never removed) carries an exclusion: reads answer 404 as for an unknown tab, writes are refused by the re-validation."""
        with self._lock:
            return tab_id in self._shut

    def stop_all(self) -> None:
        """The server stops: every tab's board stops (its watcher and SSE streams end)."""
        with self._lock:
            boards = list(self._boards.values())
        for board in boards:
            board.stop.set()
            with board.cond:
                board.cond.notify_all()

    def revalidate_for_write(self, tab_id: str) -> bool:
        """Right before a write: does the tab still pass R2 and name the same directory? (best effort). Without a project only a server of exactly
        one registered tab passes; several tabs and no project to check them against fail closed."""
        with self._lock:
            entry = self._entries.get(tab_id)
            alone = len(self._boards) == 1
        if entry is None:
            return False
        if self.project is None:
            return alone
        if not dashboard_worktrees.revalidate_entry(self.project, entry):
            return False
        # R3 at the write too: a tab that is not removed (the start directory, a pinned one) may have got the exclusion marker or an `exclude` entry since
        # it started. The marker and the main manifest are read NOW (no cache of a refresh); a manifest that cannot be read fails closed. The main checkout is always a tab.
        if entry.kind == "main":
            return True
        main = self.project.main_path
        try:
            if main and os.path.isdir(main) and not (Path(main) / ".github" / ".skillsync.yaml").is_file():
                exclude = []   # no manifest at all (never read, not "unreadable"): no list to honour; the marker below still applies
            else:
                exclude = dashboard_token.worktree_settings(self.project, None, None)["exclude"]
        except ValueError as exc:
            log_limited(self._logged, "write-settings", f"tabs: write refused, dashboard.worktrees unreadable: {exc}")
            return False
        return not dashboard_worktrees.is_excluded(entry.path, manifest_exclude=exclude, main_path=self.project.main_path)

    def main_root(self) -> Path | None:
        """The main checkout of the project when the registry has one (the feedback session is opened there), else None (the directory of the tab)."""
        main = self.project.main_path if self.project is not None else None
        return Path(main) if main and os.path.isdir(main) else None

    def worktree_name(self, tab_id: str) -> str | None:
        """The directory name of a tab for the `worktree` field of a trail entry, only when the server has more than one tab (or a project)."""
        with self._lock:
            entry = self._entries.get(tab_id)
            if entry is None or (self.project is None and len(self._boards) < 2):
                return None
        name = "".join(ch for ch in entry.name if ch.isprintable())[:128]
        return name or None


# --------------------------------------------------------------------------- HTTP

# --------------------------------------------------------------------------- history (the tab "Historia")
# Full literal keys (the i18n guard finds the keys used in code by their literals).
HISTORY_TEXT_KEYS = {"planGone": "srv.history.planGone", "shaMismatch": "srv.history.shaMismatch", "statusNotAllowed": "srv.history.statusNotAllowed",
                     "locked": "srv.history.locked", "auditRefused": "srv.history.auditRefused",
                     "notAbandoned": "srv.history.notAbandoned"}


_history_generation = 0   # bumped by every plan-status write: the cached answer of `history_response` never outlives it


def _bump_history() -> None:
    global _history_generation
    _history_generation += 1


HISTORY_CACHE_S = 2.0   # `GET /api/history` is built at most this often for the same list of tabs (an anonymous read must not cost a walk of every plan per request)


def history_response(registry: "TabRegistry") -> dict:
    """`GET /api/history`: `{schema, truncated, count, tabs[], items[]}` over the roots of the registered tabs (never a path from the request); a tab that carries
    an exclusion (R3, `is_shut`) has no plans here. The default tab comes first. The read does NOT re-validate each tab on disk (that is for the writes): it uses
    the state of the last refresh of the registry (the list of tabs, `is_shut`), and the built answer is kept `HISTORY_CACHE_S` seconds for the same list of tabs."""
    rows = registry.summary()
    rows.sort(key=lambda row: row["id"] != registry.default_id)
    tabs, listed = [], []
    for row in rows:
        board = registry.board(row["id"])
        if board is None or registry.is_shut(row["id"]):
            continue
        listed.append(dashboard_history.TabRoot(row["id"], row["name"], Path(board.root)))
        tabs.append({"id": row["id"], "name": row["name"], "branch": row.get("branch"), "main": row.get("kind") == "main"})
    key = (_history_generation,) + tuple((tab.id, tab.name, str(tab.root), item["branch"], item["main"]) for tab, item in zip(listed, tabs))
    now = time.monotonic()
    cached = registry._history_cache
    if cached is not None and cached[0] == key and now - cached[1] < HISTORY_CACHE_S:
        return dict(cached[2])
    body = dashboard_history.collect(listed)
    answer = {"schema": 1, "truncated": body["truncated"], "count": body["count"], "tabs": tabs, "items": body["items"]}
    registry._history_cache = (key, now, answer)
    return dict(answer)


PLANS_RETRY_S = 10.0   # after a failed build in the background the next one starts no sooner (a lasting error costs one thread and one log line per this time, not per poll)
PLANS_CACHE_S = 10.0   # `GET /api/plans` keeps its answer for the same stamp of the plan files this long (a write into a file of a run does not change the stamp)
PLAN_SOURCES_CACHE_S = 10.0   # the manifest of the main checkout (`dashboard.plans`) is read at most this often


def plan_sources_of(registry: "TabRegistry") -> tuple[list, list]:
    """`(sources, problems)` of `dashboard.plans` of the project of the registry (none for a server without a project), read at most `PLAN_SOURCES_CACHE_S` apart."""
    if registry.project is None:
        return [], []
    now = time.monotonic()
    cached = registry._plan_sources_cache
    if cached is not None and now - cached[0] < PLAN_SOURCES_CACHE_S:
        return cached[1], cached[2]
    board = registry.board(registry.default_id)
    try:
        sources, problems = dashboard_token.plan_sources(registry.project, None if board is None else board.root, None if board is None else board.manifest())
    except (OSError, ValueError, LayerError, yaml.YAMLError) as error:   # never a reason to fail a read of the page
        sources, problems = [], [f"dashboard.plans: {type(error).__name__}"]
    problems = [problem for problem in problems if problem.startswith("dashboard.plans")]   # a project without a manifest, or with a broken one, is not a problem of this key
    registry._plan_sources_cache = (now, sources, problems)
    return sources, problems


def plans_state(registry: "TabRegistry") -> dict:
    """The whole answer of `GET /api/plans` with its private parts (`links`, `index`, `sources`, `problems`; see `dashboard_plans_api.collect`). Built from the roots of the
    registered tabs and the accepted plan sources only (never a path from the request); kept while the stamp of the plan files and the lists of tabs are the same and
    for at most `PLANS_CACHE_S`."""
    rows = registry.summary()
    rows.sort(key=lambda row: row["id"] != registry.default_id)
    tabs = []
    for row in rows:
        board = registry.board(row["id"])
        if board is None or registry.is_shut(row["id"]):
            continue
        tabs.append(dashboard_plans_api.TabRoot(row["id"], row["name"], Path(board.root)))
    sources, problems = plan_sources_of(registry)
    entries, hidden = registry.link_inputs()
    key = (_history_generation, dashboard_plans_api.stamp(tabs, sources), tuple((tab.id, tab.name, str(tab.root)) for tab in tabs),
           tuple((item["id"], item["name"], item["branch"], item["main"]) for item in entries), tuple((item["name"], item["reason"]) for item in hidden))
    with registry._plans_lock:
        now = time.monotonic()
        cached = registry._plans_cache
        if cached is not None and cached[0] == key and now - cached[1] < PLANS_CACHE_S:
            return cached[2]
        read = dashboard_plan_sources.read_plans(sources) if sources else {"files": [], "truncated": False, "skipped": 0}
        state = dashboard_plans_api.collect(tabs, entries, hidden, read["files"])
        state["truncated"] = bool(state["truncated"] or read["truncated"])
        state["sources"] = {source.id: source for source in sources}
        state["problems"] = list(problems)
        registry._plans_cache = (key, time.monotonic(), state)
        return state


def plans_links(registry: "TabRegistry") -> dict | None:
    """The `links` of the LAST built list of plans for `/api/status`, never waiting for a build: the answer of a request must not take the seconds that the cold list costs
    (and never waits for the lock of `plans_state`). A cold cache (nothing built yet) answers None and a stale one is used as it is; in both cases the refresh is
    started in a thread in the background (one at a time) and a later request has the new links."""
    cached = registry._plans_cache
    if cached is None or time.monotonic() - cached[1] >= PLANS_CACHE_S:
        _refresh_plans_in_background(registry)
    return None if cached is None else cached[2]["links"]


def _refresh_plans_in_background(registry: "TabRegistry") -> None:
    failed = registry._plans_failed_at
    if failed is not None and time.monotonic() - failed < PLANS_RETRY_S:
        return
    if not registry._plans_refreshing.acquire(blocking=False):
        return

    def work():
        try:
            plans_state(registry)
            registry._plans_failed_at = None
        except Exception as exc:  # noqa: BLE001 - the list is an aid; nothing here may end the thread with a trace
            registry._plans_failed_at = time.monotonic()
            log_limited(registry._logged, "plans-refresh", f"plans: {exc!r}")
        finally:
            registry._plans_refreshing.release()

    try:
        threading.Thread(target=work, name="plans-refresh", daemon=True).start()
    except RuntimeError:   # no thread to start (the process is closing)
        registry._plans_refreshing.release()


def plans_response(registry: "TabRegistry") -> dict:
    """`GET /api/plans`: `{schema, truncated, count, items[], problems[]}` (the private parts of `plans_state` left out)."""
    state = plans_state(registry)
    return {key: state[key] for key in ("schema", "truncated", "count", "items", "problems")}


def plan_document(registry: "TabRegistry", plan_id, lang: str) -> dict | None:
    """`GET /api/plan-doc?p=<id>`: the document of a plan of `dashboard.plans` (read only, through the reader of `dashboard_plan_sources`) as `Board.doc` answers it;
    None for an unknown id, a plan of a tab (those have `/api/doc`) and everything the reader refuses."""
    if not isinstance(plan_id, str) or plan_worktree_link.ID_LENGTH != len(plan_id) or re.fullmatch(r"[0-9a-f]+", plan_id) is None:
        return None
    state = plans_state(registry)
    found = state["index"].get(plan_id)
    source = state["sources"].get(found["source"]) if found and found["source"] else None
    if source is None:
        return None
    try:
        document = dashboard_plan_sources.read_document(source, found["rel"])
    except (OSError, ValueError):
        return None
    text = redact(document["text"])
    title, _fields = engine.parse_header(text)
    answer = {"path": document["path"], "title": title or document["path"], "status": engine.doc_status(text)[0], "mtime": engine._iso(document["mtime"]),
              "size": document["size"], "truncated": False, "readOnly": True, "html": render_markdown(text, document["path"], lang=lang)}
    run = plan_run_of(registry, found["worktree"], text, document["path"])
    if run is not None:
        answer["run"] = run
    return redact(answer)


def plan_run_of(registry: "TabRegistry", worktree: dict, text: str, rel: str) -> dict | None:
    """`run` of `GET /api/plan-doc`: the run of the `Przebieg:` line of the plan, read from the root of the worktree the plan is linked to (a registered, visible tab only;
    never a path from the request or from the document). None for a plan that is not linked, a worktree that is hidden or shut, a missing or unsafe run directory."""
    if not isinstance(worktree, dict) or worktree.get("state") != "linked" or worktree.get("id") not in registry.ids() or registry.is_shut(worktree["id"]):
        return None
    board = registry.board(worktree["id"])
    run_id = dashboard_plans_api.parse_source_plan({"text": text, "path": rel}).get("run")
    if board is None or not run_id:
        return None
    try:
        return plan_run.run_view(Path(board.root), run_id, text)
    except (OSError, ValueError):
        return None


def public_approvals(approvals: dict) -> dict:
    """The `approvals` of `/api/status` for a request without an `approver` session: `last` and `actions[].given` keep only `PUBLIC_APPROVAL_FIELDS`
    (never who consented, the session, or where it came from)."""
    def keep(entry):
        return {key: value for key, value in entry.items() if key in PUBLIC_APPROVAL_FIELDS} if isinstance(entry, dict) else entry

    shown = dict(approvals)
    shown["last"] = keep(shown.get("last"))
    shown["actions"] = [{**action, "given": keep(action.get("given"))} for action in shown.get("actions") or []]
    return shown


def _last_part(path):
    """The name of a directory given as a path (None for no path)."""
    parts = [part for part in re.split(r"[\\/]+", path) if part] if isinstance(path, str) else []
    return parts[-1] if parts else None


# An absolute path in a text, wherever it points: a URL stays (the first branch takes it whole), a quoted path may hold spaces, Windows and UNC
# paths may hold a few spaces in a directory name, a POSIX path starts where no relative path, closing tag or glob goes on.
_PATH_SEGMENT = r"""[^\\/\s"'`<>|:*?;]+(?:\x20[^\\/\s"'`<>|:*?;]+){0,3}(?=[\\/])"""
_PATH_LAST = r"""[^\\/\s"'`<>|:*?;,()\[\]{}=]+"""
# A Windows home directory whose name holds spaces, where the text (a line, a quotation) ends with it: no separator follows to bound the name.
_HOME_NAME = r"""[^\\/\s"'`<>|:*?;,]+"""
_WINDOWS_HOME_END = (r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/]+(?i:users)[\\/]+" + _HOME_NAME + r"(?:\x20" + _HOME_NAME + r"){1,3}"
                     + r"""(?=[ \t]*(?:["'`\r\n]|\Z))""")
# Where an absolute path begins inside a quoted argument that is not one path itself (`/p:OutDir=C:\x`, `/c /srv/x/y`).
_PATH_START_RE = re.compile(r"""(?<![A-Za-z0-9_])[A-Za-z]:[\\/](?!/)|\\\\(?=[\w.$?-]+\\)|(?<=[:=\x20])/(?!/)(?=([^/\s]+)/)""")
_ABSOLUTE_PATH_RE = re.compile(
    r"""(?P<url>(?<![A-Za-z0-9+.-])(?!file:)[A-Za-z][A-Za-z0-9+.-]+://[^\s"'`<>]*)"""
    r"""|(?P<file>(?<![A-Za-z0-9+.-])file://[^\s"'`<>]*)"""
    r"""|(?P<q>["'`])(?P<quoted>(?:/(?![/\s])|[A-Za-z]:[\\/]|\\\\(?=[\w.$?-]+\\))[^"'`\n<>]*)(?P=q)"""
    r"|(?P<windows>" + _WINDOWS_HOME_END +
    r"""|(?:(?<![A-Za-z0-9_])[A-Za-z]:(?:\\+|/(?!/))|(?<![\\\w])\\\\(?=[\w.$-]+\\))"""
    r"(?:(?:" + _PATH_SEGMENT + r")[\\/]+)*(?:" + _PATH_LAST + r")?)"
    r"""|(?:(?<![\w.~/\\<})\]%*#$\u2026-])|(?<=(?<![\w-])-[A-Za-z])|(?<=<)(?=/{1,2}[^/\s<>"'`]+/))"""
    r"""(?P<posix>/{1,2}(?![/\s])[^/\s"'`<>|:;,()\[\]{}=\\]+(?:/+[^/\s"'`<>|:;,()\[\]{}=\\]+)*/?)""")
# The routes of this server (a text that names one is not a path of the machine) and the directories whose name alone is a path of the machine.
_ROUTE_ROOTS = frozenset({"api", "_api", "_login", "_experts", "_handoff", "_identity", "assets", "events", "healthz"})
_FILE_SYSTEM_ROOTS = frozenset({"home", "Users", "root", "tmp", "etc", "var", "opt", "usr", "srv", "mnt"})


def _short_path(path: str) -> str:
    """What an anonymous reader sees of an absolute path: the name of its last part, nothing of a home directory of a user or of a bare server."""
    parts = [part for part in re.split(r"[\\/]+", path) if part and part not in ("?", ".")]
    if parts and re.fullmatch(r"[A-Za-z]:", parts[0]):
        parts = parts[1:]
    if not parts or (len(parts) <= 2 and parts[0].lower() in ("home", "users")) or (path.startswith("\\\\") and len(parts) < 2):
        return "\u2026"
    return "\u2026/" + parts[-1]


def _hide_quoted(inner: str) -> str:
    """The inside of a quotation that begins like an absolute path. It stays only when it is a bare route of the server or one word without a
    backslash, a drive or a space. A path from its start (spaces included) keeps the name of its last part. Anything else (a switch, a route
    followed by words) keeps what stands before the first path in it, filtered by the other rules; from there to its end it is one path."""
    parts = [part for part in inner.split("/") if part]
    if inner.startswith("/"):
        if not re.search(r"[\\\s]|[A-Za-z]:", inner) and (not parts or parts[0] in _ROUTE_ROOTS
                                                         or (len(parts) == 1 and parts[0] not in _FILE_SYSTEM_ROOTS)):
            return inner
        if (parts and parts[0] not in _ROUTE_ROOTS and not re.search(r"[:=\\]", parts[0])
                and (len(parts) > 1 or parts[0] in _FILE_SYSTEM_ROOTS)):
            return _short_path(inner)
    start = next((found.start() for found in _PATH_START_RE.finditer(inner) if found.group(1) not in _ROUTE_ROOTS), None)
    if start is None:
        return _ABSOLUTE_PATH_RE.sub(_hide_path, inner)
    return _ABSOLUTE_PATH_RE.sub(_hide_path, inner[:start]) + _short_path(inner[start:])


def _hide_path(found) -> str:
    if found.group("url"):
        return found.group(0)
    if found.group("file"):
        return _short_path(found.group("file")[len("file://"):])
    if found.group("quoted") is not None:
        return found.group("q") + _hide_quoted(found.group("quoted")) + found.group("q")
    if found.group("windows"):
        return _short_path(found.group("windows"))
    path = found.group("posix")
    parts = [part for part in path.split("/") if part]
    if parts[0] in _ROUTE_ROOTS or (len(parts) == 1 and parts[0] not in _FILE_SYSTEM_ROOTS):
        return path
    return _short_path(path)


def public_text_filter(roots):
    """`text -> text` for an anonymous reader of the page: an e-mail address becomes the neutral label, a path under a working copy of the
    project (`roots`) becomes the path inside it (the copy itself: its name), a path under the home directory starts with `~`, every other
    absolute path (POSIX, Windows, UNC) keeps the name of its last part only."""
    known = {}
    for root in roots:
        for form in (str(root), str(root).replace("\\", "/")):
            if len(form.rstrip("/\\")) > 1:
                known[form.rstrip("/\\")] = _last_part(form) or ""
    home = os.path.expanduser("~").rstrip("/\\")
    if len(home) > 1:
        for form in (home, home.replace("\\", "/")):
            known.setdefault(form, "~")
    pattern = (re.compile("(" + "|".join(re.escape(form) for form in sorted(known, key=len, reverse=True)) + r")(?:([/\\])|(?![\w.-]))")
               if known else None)

    def inside(found):
        if not found.group(2):
            return known[found.group(1)]
        return "~" + found.group(2) if known[found.group(1)] == "~" else ""

    def clean(text: str) -> str:
        if "/" in text or "\\" in text:
            if pattern is not None:
                text = pattern.sub(inside, text)
            text = _ABSOLUTE_PATH_RE.sub(_hide_path, text)
        return _mask_addresses(text) if "@" in text else text
    return clean


# What stands between the characters of an address in a source and is not seen on the rendered page: emphasis, code and link syntax, a
# backslash before a punctuation mark, and invisible characters.
# What Markdown takes out of a text before a reader sees it (the brackets only where they make a link), and characters that show nothing.
_NOT_SEEN = re.compile(r"\\(?=[^\w\s])|\*|`|~~|_|!?\[(?=[^\[\]]*\]\()|\]\([^()]*\)")
_INVISIBLE = frozenset("\u034f\u115f\u1160\u17b4\u17b5\u180b\u180c\u180d\u180f\u2065\u3164\uffa0" + "".join(map(chr, range(0xfe00, 0xfe10))))


def _seen(text: str, syntax: bool = True) -> tuple[str, list]:
    """`(what a reader sees, the index in `text` of each of its characters)`, for the search of addresses only; without `syntax` only the
    invisible characters go (the Markdown stays, so a link target is searched too)."""
    kept, at = [], 0
    for found in _NOT_SEEN.finditer(text) if syntax else ():
        kept.extend(range(at, found.start()))
        at = found.end()
    kept.extend(range(at, len(text)))
    if not text.isascii():
        kept = [i for i in kept if not (text[i] in _INVISIBLE or 0xe0100 <= ord(text[i]) <= 0xe01ef or unicodedata.category(text[i]) == "Cf")]
    return "".join([text[i] for i in kept]), kept


def _mask_addresses(text: str) -> str:
    """Every address becomes the neutral label: those written in `text` (also inside a link target, which the reader of the plain text sees)
    and those a reader of the rendered text would see, together with the syntax inside them. The rest of the text stays."""
    ranges = [(start + len(text[start:end]) - len(text[start:end].lstrip("*`~")), end) for start, end in address_spans(text)]
    for syntax in (True, False):
        seen, index = _seen(text, syntax)
        if len(seen) != len(text):
            ranges += [(index[start], index[end - 1] + 1) for start, end in address_spans(seen)]
    merged: list = []
    for start, end in sorted(ranges):
        if merged and start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    pieces, done = [], 0
    for start, end in merged:
        pieces += [text[done:start], proto_engine.ANONYMOUS_LABEL]
        done = end
    return "".join(pieces) + text[done:] if pieces else text


def _shows_html(rendered: str, source: object, clean) -> bool:
    """May a reader without a session get this rendered HTML? Only as it is, and only when `clean` changes nothing: neither the whole source
    it was rendered from (so no address or path in a link target, a title or an id) nor the text the HTML shows. Nothing is ever substituted
    inside HTML; a field without its source is not shown."""
    if not isinstance(source, str) or clean(source) != source:
        return False
    seen = visible_html_text(rendered)
    return clean(seen) == seen


def public_tests(tests, clean):
    """The `tests` tree of the status: every composed text through `clean`; what the tests printed (`dashboard_tests.RAW_LEAVES`: the names
    and the messages) stays as it is (shown raw to everybody, spec "what an anonymous reader sees")."""
    return dashboard_tests._restore_leaves(public_tree(tests, clean), tests)


def public_tests_response(body, clean):
    """The body of `GET /api/tests` for an anonymous reader (the rule of `public_tests`)."""
    shown = public_tree(body, clean)
    for test, original in zip(shown.get("tests", []), body.get("tests", [])):
        test.update({key: original[key] for key in dashboard_tests.RAW_LEAVES if key in original})
    if "group" in body:
        shown["group"] = body["group"]
    return shown


def public_tree(value, clean):
    """Every text of a JSON value through `clean`. A field of rendered HTML (`html`, `moreHtml`, `...Html`) stays only when there is nothing
    to hide in it (`_shows_html`): otherwise it is left out and the page shows the plain text."""
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, dict):
        shown, hidden = {}, []
        for key, item in value.items():
            if not is_html_field(key, item):
                shown[key] = public_tree(item, clean)
            elif _shows_html(item, value.get(_html_source(key)), clean):
                shown[key] = item
            else:
                hidden += _HTML_FIELD_GROUP if key in _HTML_FIELD_GROUP else (key,)
        return {key: item for key, item in shown.items() if key not in hidden}
    if isinstance(value, (list, tuple)):
        return [public_tree(item, clean) for item in value]
    return value


# The MAIN keys a reader without a session gets (spec K2, decision of 2026-11-27): of `/api/status`, `/api/tabs`, `/api/history` and of every row of
# their lists of tabs and of plans. Anything else is left out, so a new key is not public until somebody adds it here; the whole tree of keys below
# them is pinned by `tests/test_skillsync_unified_anonymous_keys.py` (`docs/dashboard-contract.md`).
PUBLIC_STATUS_KEYS = frozenset((
    "schema", "lang", "texts", "app", "project", "generatedAt", "version", "lastUpdate", "git", "plans", "planAuto", "mode", "plan", "spec", "run",
    "progress", "acts", "result", "waiting", "eta", "silence", "approvals", "delivery", "feedback", "session", "prototype", "prototypes", "docs",
    "readiness", "assumptions", "blockingQuestions", "expertQuestions", "substeps", "timing", "forecast", "estimates", "agents", "tests",
    "worktrees", "singleOrigin", "milestoneSource", "milestones", "releases", "milestoneFindings"))
PUBLIC_TABS_KEYS = frozenset(("tabs", "current", "hidden"))
PUBLIC_TAB_KEYS = frozenset(("id", "name", "path", "kind", "branch", "head", "current", "history", "lastActivity", "waiting"))
PUBLIC_HIDDEN_KEYS = frozenset(("name", "lastActivity", "reason"))
PUBLIC_HISTORY_KEYS = frozenset(("schema", "truncated", "count", "tabs", "items", "here"))
PUBLIC_HISTORY_TAB_KEYS = frozenset(("id", "name", "branch", "main"))
# A row of `plans[]` of `/api/status` and the answer and the rows of `/api/plans` (CORE-2120-KOKPIT-PLANY K4). `worktree` and `steps` have their own lists below.
PUBLIC_PLAN_KEYS = frozenset(("path", "title", "status", "spec", "run", "milestone", "card", "release", "steps", "worktree", "copies",
                              "awaits"))
PUBLIC_PLANS_KEYS = frozenset(("schema", "truncated", "count", "items", "here"))
PUBLIC_PLANS_ITEM_KEYS = PUBLIC_PLAN_KEYS | {"id", "tab", "readOnly", "sha", "mtime", "copyTabs"}
PUBLIC_WORKTREE_KEYS = frozenset(("id", "name", "branch", "state", "reason", "candidates"))
PUBLIC_STEPS_KEYS = frozenset(("done", "total"))
_ABSOLUTE_LOOKING = re.compile(r"^(?:[\\/]|[A-Za-z]:|~)")
PUBLIC_HISTORY_ITEM_KEYS = frozenset(("tab", "tabName", "path", "title", "status", "sha", "copies", "copyTabs", "abandoned", "action",
                                      "restoreTo", "mtime"))


def _allowed(row: dict, keys: frozenset) -> dict:
    return {key: value for key, value in row.items() if key in keys}


def public_tab(row):
    """One tab (`/api/tabs`, `worktrees[]`) for an anonymous reader: the allowed keys, the name of the directory instead of its path."""
    return _allowed({**row, "path": _last_part(row.get("path"))}, PUBLIC_TAB_KEYS)


def _name_only(value):
    """A name that is shown to a reader without a session (a worktree, a branch): never a text that starts like an absolute path."""
    return value if isinstance(value, str) and _ABSOLUTE_LOOKING.match(value) is None and "\\" not in value else None


def public_plan(row) -> dict:
    """One row of `plans[]` or of `/api/plans` for an anonymous reader: the allowed keys only (a row that is not an object is nothing), `worktree` and `steps` through
    their own lists, the names without a path."""
    if not isinstance(row, dict):
        return {}
    shown = _allowed(row, PUBLIC_PLANS_ITEM_KEYS)
    if isinstance(shown.get("worktree"), dict):
        worktree = _allowed(shown["worktree"], PUBLIC_WORKTREE_KEYS)
        for key in ("name", "branch"):
            if key in worktree:
                worktree[key] = _name_only(worktree[key])
        if isinstance(worktree.get("candidates"), list):
            worktree["candidates"] = [name for name in map(_name_only, worktree["candidates"]) if name]
        shown["worktree"] = worktree
    elif "worktree" in shown:
        del shown["worktree"]
    if isinstance(shown.get("steps"), dict):
        shown["steps"] = _allowed(shown["steps"], PUBLIC_STEPS_KEYS)
    elif "steps" in shown:
        del shown["steps"]
    return shown


def public_plans_response(answer: dict, clean) -> dict:
    """The body of `GET /api/plans` for an anonymous reader."""
    shown = _allowed(answer, PUBLIC_PLANS_KEYS)
    shown["items"] = [public_plan(row) for row in shown.get("items", []) if isinstance(row, dict)]
    return public_tree(shown, clean)


def public_tabs_response(answer: dict, clean) -> dict:
    """The body of `GET /api/tabs` for an anonymous reader."""
    shown = _allowed(answer, PUBLIC_TABS_KEYS)
    shown["tabs"] = [public_tab(row) for row in shown["tabs"]]
    if "hidden" in shown:
        shown["hidden"] = [_allowed(row, PUBLIC_HIDDEN_KEYS) for row in shown["hidden"]]
    return public_tree(shown, clean)


def public_history(answer: dict, clean) -> dict:
    """The body of `GET /api/history` for an anonymous reader."""
    shown = _allowed(answer, PUBLIC_HISTORY_KEYS)
    shown["tabs"] = [_allowed(row, PUBLIC_HISTORY_TAB_KEYS) for row in shown["tabs"]]
    shown["items"] = [_allowed(row, PUBLIC_HISTORY_ITEM_KEYS) for row in shown["items"]]
    return public_tree(shown, clean)


def public_status(data: dict, pseudonyms, roots) -> dict:
    """`/api/status` for a request without a signed-in session (spec Q2, K2): only the main keys of `PUBLIC_STATUS_KEYS`, no e-mail address, no
    absolute path, no link to the session of the agent. The fields that name a person or a directory have their own rule (a pseudonym, a name,
    nothing); every other text goes through `public_text_filter`."""
    shown = _allowed(data, PUBLIC_STATUS_KEYS)
    if "session" in shown:
        shown["session"] = {"url": None}   # `--session-url` is a way into the session of the agent: for a signed-in reader only
    project = dict(shown.get("project") or {})
    if project:
        project["path"] = project.get("name")
        worktree = project.get("worktree")
        if isinstance(worktree, dict):   # the chip of the working directory stays: kind and names
            project["worktree"] = {**worktree, "path": worktree.get("name"), "mainPath": _last_part(worktree.get("mainPath"))}
        shown["project"] = project
    if isinstance(shown.get("worktrees"), list):
        shown["worktrees"] = [public_tab(row) for row in shown["worktrees"]]
    if "plans" in shown:   # fail closed: a key of a row that is not on `PUBLIC_PLAN_KEYS` is left out
        shown["plans"] = [public_plan({key: value for key, value in row.items() if key in PUBLIC_PLAN_KEYS}) for row in shown["plans"] if isinstance(row, dict)] \
            if isinstance(shown["plans"], list) else []
    if isinstance(shown.get("milestoneSource"), dict):   # the header of the source: the name of the directory, as for the tabs; the branch stays
        shown["milestoneSource"] = {**shown["milestoneSource"], "path": _last_part(shown["milestoneSource"].get("path"))}
    waiting = []
    for item in shown.get("waiting") or []:
        who = item.get("who")
        if isinstance(who, dict):
            if who.get("role") is None:   # free words of a checkpoint (a name, an address): the page says only that the session waits
                item = {key: value for key, value in item.items() if key != "who"}
            else:
                item = {**item, "who": {**who, "login": None}}
        waiting.append(item)
    if "waiting" in shown:
        shown["waiting"] = waiting

    def rows(items):
        out = []
        for row in items or []:
            addressees = row.get("addressees")
            if isinstance(addressees, list):
                row = {**row, "addressees": [pseudonyms.of(login) for login in addressees if isinstance(login, str) and login]}
            out.append(row)
        return out

    questions = shown.get("expertQuestions")
    if isinstance(questions, dict):
        questions = {**questions, "items": rows(questions.get("items")), "runs": rows(questions.get("runs"))}
        if isinstance(questions.get("current"), dict):
            questions["current"] = {**questions["current"], "items": rows(questions["current"].get("items"))}
        shown["expertQuestions"] = questions
    clean = public_text_filter(roots)
    tests = shown.pop("tests", None)
    answer = public_tree(shown, clean)
    if tests is not None:
        answer["tests"] = public_tests(tests, clean) if isinstance(tests, dict) else public_tree(tests, clean)
    return answer


class _ActionRefused(PrototypeServerError):
    """Raised under the lock of a prototype right before a write: the tab or the session no longer allows it, or the audit cannot be written."""

    def __init__(self, status: int, code: str, key: str):
        super().__init__(status, code)
        self.key = key


def prototype_action(route: str) -> "tuple[str | None, str] | None":
    """`(slug, action)` of a route of an action on prototypes (`slug` None for the whole project), None for any other route."""
    if route == PROJECT_ACCEPT_ROUTE:
        return None, "project/accept"
    found = PROTOTYPE_ACTION_ROUTE.fullmatch(route)
    return None if found is None else (found.group(1), found.group(2))


def _tab_prototypes(app, board: "Board", writable: bool = True) -> tuple[str, bool]:
    """`(directory of the prototypes, may its sources be written)` of the working copy of one tab; the rule of `prototype serve`: a restore
    needs a git working copy. A manifest that cannot be read is 404. A tab whose prototypes are not the ones the origin of the prototypes
    shows is 409 `prototypes_not_served`: nobody could have looked at what the action would change (until the page can show them)."""
    from .. import prototype as proto_cli
    try:
        found = os.path.realpath(proto_cli._settings(board.root, board.manifest())["root"])
    except (proto_cli.PrototypeError, LayerError, OSError, ValueError, yaml.YAMLError) as error:
        raise PrototypeServerError(404, "not_found", "prototypes not available") from error
    if found != app.root:
        raise PrototypeServerError(409, "prototypes_not_served", "the origin of the prototypes shows another directory")
    return found, writable and proto_cli._in_git_worktree(found)   # `writable=False`: the caller only asks about the directory (no `git` run)


def _cid_of_another_request(operation: dict, action: str, request: dict) -> bool:
    """Was the stored operation found by the `cid` made for something else than this request: another type, thread or screens, another
    screen, source or reason of a restore? (The `version` of an `accept` is not stored; its screen hash is.)"""
    payload = operation.get("payload") if isinstance(operation.get("payload"), dict) else {}
    if action == "restore":
        return operation.get("type") != "restore" or any(payload.get(key) != request.get(key) for key in ("screen", "from", "reason"))
    if operation.get("type") != action or operation.get("threadId") != request.get("threadId"):
        return True
    if action == "accept":
        return payload.get("scope") != "screen" or payload.get("screens") != request.get("screens")
    if action == "unaccept":
        asked, stored = request.get("screens"), payload.get("screens")
        return not (isinstance(asked, list) and isinstance(stored, list) and set(map(str, asked)) == set(map(str, stored)))
    return False


def _project_cid_conflict(app, root: str, login: str, cid: str, versions: dict) -> bool:
    """Does the `cid` belong, in some prototype, to anything else than the acceptance of the project at the version this request names?"""
    for slug, directory in proto_engine.enumerate_prototype_dirs(root):
        try:
            found = app.store(slug, directory).snapshot().find_cid(login, cid)
        except PrototypeServerError:   # an unreadable journal: the engine reports it
            continue
        if found is None:
            continue
        payload = found.get("payload") if isinstance(found.get("payload"), dict) else {}
        screens = payload.get("screens")
        if (found.get("type") != "accept" or payload.get("scope") != "project" or not isinstance(screens, dict)
                or proto_engine.prototype_version(screens) != versions.get(slug)):
            return True
    return False


def prototype_action_request(app, board: "Board", slug: str | None, action: str, body: dict, gate: dict, guard, intent, lang: str) -> tuple[int, dict]:
    """`POST /api/prototypes/<slug>/accept|unaccept|restore|resolve|delete` and `POST /api/project/accept` after the gate: the operation of
    the engine (its whole pipeline: dedup, role, schema, references, writing marker, version and hashes) in the prototypes of the tab, as the
    person of the session. Body (beside `tab`): `accept` `{cid, screens: {sN: hash}, version}` (the hash and the version the person was
    shown), `unaccept` `{cid, screens: [sN]}`, `restore` `{cid, screen, from, reason, version}`, `resolve` and `delete` `{cid, threadId}`,
    `project/accept` `{cid, versions: {slug: version}}`. Right before every write, under the lock of that prototype: `guard()` (the session
    and the tab as they are now), then `intent` (the audit line, fail closed). 200 `{ok: true, ...}`; a refusal `{error, code}`."""
    request = {key: value for key, value in body.items() if key != "tab"}
    details = {"word": "prototype-" + action.replace("/", "-"), "path": slug}
    refused: list[_ActionRefused] = []

    def before_write(written_slug: str | None = None, version: str | None = None) -> None:
        if written_slug is not None:   # the whole project: one audit line for each prototype that is written
            details.update(path=written_slug, sha=version)
        if not guard():
            refused.append(_ActionRefused(409, "tabChanged", "srv.http.tabChanged"))
        elif not intent(details):
            refused.append(_ActionRefused(503, "audit_unavailable", "srv.http.auditUnavailable"))
        if refused:
            raise refused[0]

    try:
        root, writable = _tab_prototypes(app, board)
        if action == "project/accept":
            cid, versions = proto_engine.validate_project_accept_request(request)
            if _project_cid_conflict(app, root, gate["user"]["login"], cid, versions):
                return 409, {"error": i18n.t(lang, "srv.http.protoRefused"), "code": "cid_conflict"}
            _status, result = proto_engine.accept_project(app, gate["user"]["login"], cid, versions, root=root, before_write=before_write,
                                                          role=proto_engine.primary_role(gate["user"]))
        elif action == "restore":
            details.update(screen=request.get("screen"), sha=request.get("version"))
            _status, result = app.restore_screen(gate["session"], gate["user"], slug, request, root=root, allow_source=writable,
                                                 before_write=before_write)
            written = [item for item in result.get("operations") or [] if item.get("type") == "restore"]
            if "operations" in result and (not written or _cid_of_another_request(written[0], action, request)):   # an earlier operation of this `cid`
                return 409, {"error": i18n.t(lang, "srv.http.protoRefused"), "code": "cid_conflict"}
        else:
            rest = {key: value for key, value in request.items() if key != "cid"}
            if action in ("accept", "unaccept"):
                screens = rest.get("screens")
                details.update(screen=",".join(sorted(map(str, screens))) if isinstance(screens, (dict, list)) else None, sha=rest.get("version"))
                operation = {"type": action, "payload": {"scope": "screen", **rest} if action == "accept" else rest}   # the engine refuses another scope
            else:
                if set(rest) - {"threadId"}:
                    return 400, {"error": i18n.t(lang, "srv.http.badRequest"), "code": "invalid_request"}
                details.update(thread=rest.get("threadId"))
                operation = {"type": action, "threadId": rest.get("threadId"), "payload": {"reason": "author"} if action == "resolve" else {}}
            if "cid" in request:
                operation["cid"] = request["cid"]
            done = app.browser_operation(gate["user"], slug, operation, root=root, before_write=before_write)
            written = done.existing if done.existing is not None else done.operations[0]
            if _cid_of_another_request(written, action, rest):
                return 409, {"error": i18n.t(lang, "srv.http.protoRefused"), "code": "cid_conflict"}   # the `cid` belongs to another operation
            result = {"operation": written, "total": done.total, "prefix": done.prefix}
    except PrototypeServerError as error:
        shown = {key: error.details[key] for key in ("slug", "since", "expiresAt", "writing", "stale", "accepted", "pending", "recovery")
                 if key in error.details}
        status, code = error.status, error.code
        if refused:
            key = refused[0].key
        elif code == "forbidden":
            status, code, key = 403, "forbidden_role", "srv.http.protoForbiddenRole"
        else:
            key = ("srv.http.protoStale" if code == "stale_view" else "srv.http.protoOtherTab" if code == "prototypes_not_served"
                   else "srv.http.protoNotFound" if status == 404 else "srv.http.protoRefused")
        # the message of the engine about a writing agent is in the language of the project and says until when
        message = error.message if code == "writing_in_progress" else i18n.t(lang, key)
        log(f"prototype {slug or 'project'} ({action}): refused {code}")
        if shown.get("accepted") or shown.get("recovery"):   # something was written before the refusal: the page must see it
            board.check_once()
        return status, {"error": message, "code": code, **shown}
    log(f"prototype {slug or 'project'}: {action} (account {gate['who']['by']})")
    board.check_once()   # the tab's page sees the change (SSE `change`)
    return 200, {"ok": True, **result}


class _ScreenHeading(HTMLParser):
    """The text of the first `h1`/`h2`/`h3` of a screen section (the name a person knows the screen by)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.tag = None
        self.done = False

    def handle_starttag(self, tag, attrs):
        if not self.done and self.tag is None and tag in ("h1", "h2", "h3"):
            self.tag = tag

    def handle_endtag(self, tag):
        if tag == self.tag:
            self.tag, self.done = None, True

    def handle_data(self, data):
        if self.tag is not None:
            self.parts.append(data)


def _shown_text(value, limit: int = engine.PROTOTYPE_TITLE_LIMIT) -> str:
    """One line of text written by an agent or a person, secrets masked, cut; the page draws it as text only."""
    text = " ".join(engine.redact(str(value or "")).split()).encode("utf-8", "replace").decode("utf-8")
    return engine.cut_whole(text, limit)


def _screen_headings(directory: str) -> dict:
    """`{screen id: heading}` of `index.html`."""
    source = proto_engine.read_index_html(directory)
    found = {}
    for screen, record in proto_engine.section_spans(source)["screens"].items():
        if record["end"] is None:
            continue
        parser = _ScreenHeading()
        parser.feed(source[record["start"]:record["end"]])
        parser.close()
        found[screen] = _shown_text("".join(parser.parts))
    return found


def _prototype_listing_view(app, root: str) -> dict:
    """`GET /api/prototypes`: the version of every prototype as the person is shown it before accepting the whole project."""
    keys = ("slug", "title", "iteration", "screens", "problems", "open", "awaiting", "version", "format", "writing", "error")
    rows = [{key: entry[key] for key in keys if key in entry} for entry in proto_engine.project_listing(app)]
    for row in rows:
        row["title"] = _shown_text(row.get("title"))
    return {"schema": 1, "prototypes": rows}


def _prototype_detail_view(app, root: str, writable: bool, slug: str, login: str, role: str, pseudonyms) -> dict:
    """`GET /api/prototypes/<slug>`: the screens with the hashes and the version an `accept` or a `restore` must name (K22: what the person is
    shown, never a value of `/api/status`), the threads that can be decided, and what THIS session may do (the engine checks it again at the
    write). The authors are the pseudonyms of the accounts."""
    directory, state = app.prototype_dir(slug, root)
    privileged = role in proto_engine.PRIVILEGED_ROLES
    view = {"schema": 1, "slug": slug, "title": _shown_text(proto_engine._prototype_title(directory, slug)),
            "format": 1 if state == "v1" else 2,
            "can": {"accept": privileged, "restore": privileged and writable, "project": privileged},
            "sourceWrites": writable, "writing": proto_engine.public_writing(directory, proto_engine.clock_ms(app.clock)),
            "version": None, "iteration": None, "screens": [], "problems": [], "iterations": [], "threads": [], "threadsMore": 0}
    if state == "v1":
        return view
    hashes = app.prototype_hashes(directory)
    snapshot = app.store(slug, directory).snapshot()
    fold = snapshot.fold
    accepted = proto_engine.acceptance_state(fold, hashes["screens"], hashes.get("aliases"))
    headings = _screen_headings(directory)
    for screen, digest in hashes["screens"].items():
        entry = accepted.get(screen)
        stored = fold["acceptance"].get(screen) or {}
        by = stored.get("by")
        # the author of an acceptance the agent wrote down (`via: cli` / `chat`, `by: agent`) is its `who`, as in the fold (CORE-2101-ACCEPTWORD)
        author = stored.get("who") if stored.get("via") in proto_engine.ACCEPT_WHO_VIA and stored.get("who") else by
        view["screens"].append({
            "id": screen, "title": headings.get(screen, ""), "hash": digest,
            "state": "pending" if entry is None else "accepted" if entry["valid"] else "stale",
            "acceptedBy": pseudonyms.of(author) if entry is not None and author else None,
            "acceptedVia": stored.get("via") if entry is not None and stored.get("via") in proto_engine.ACCEPT_VIA else None,
            "acceptedAt": entry["at"] if entry is not None else None,
            "canUnaccept": entry is not None and (role == "developer" or (role == "acceptor" and stored.get("who") == login))})
    view.update(version=hashes["version"], iteration=fold["currentIteration"],
                problems=[{"screen": item["screen"], "problem": item["problem"]} for item in proto_engine.unique_problems(hashes["ambiguous"])],
                iterations=[item["number"] for item in proto_engine.iterations_listing(directory, snapshot.operations) if item["exists"]])
    open_first = sorted(fold["threads"], key=lambda thread: thread["status"] not in proto_engine.OPEN_STATUSES)
    for thread in open_first[:PROTOTYPE_THREADS_LIMIT]:
        live = [message for message in thread["messages"] if not message["retracted"]]
        view["threads"].append({
            "id": thread["id"], "screen": thread.get("screen"), "status": thread["status"],
            "author": pseudonyms.of(thread["by"]) if thread.get("by") else None, "at": thread.get("at"),
            "text": _shown_text(live[0]["text"]) if live else "", "messages": len(live),
            "canResolve": thread["status"] != "closed" and (role == "developer" or thread.get("by") == login),
            "canDelete": role == "developer"})
    view["threadsMore"] = max(0, len(open_first) - PROTOTYPE_THREADS_LIMIT)
    return view


def plan_status_request(board: "Board", tab_id: str, body: dict, guard, via: dict | None, lang: str, intent=None, who: dict | None = None) -> tuple[int, dict]:
    """`POST /api/plan-status` after the session gate: `{tab, path, sha, action}` of the tab it names. The write is `dashboard_history.change_status`
    under the consent lock of that tab's board, with the same re-validation (`guard`) as every other write. `who` (as in `Board.approve`): the account of
    the session, the `by` of the rows of `plan-status.jsonl` (None, a caller without a session: the user of the system). Answers `(code, {..})`; a refusal
    carries `code`."""
    def refuse(http: int, code: str, key: str) -> tuple[int, dict]:
        return http, {"error": i18n.t(lang, key), "code": code}
    if not board.approvals:
        return refuse(403, "approvalsOff", "srv.http.approvalsOff")
    refused_intent = []

    def checked() -> bool:
        """The guard of the change; its last call comes under the file lock right before the first write, so `intent` runs there."""
        if guard is not None and not guard():
            return False
        calls.append(True)
        if len(calls) == 2 and intent is not None and not intent({"word": action, "path": rel, "sha": sha}):
            refused_intent.append(True)
            return False
        return True

    calls: list[bool] = []
    tab, rel, sha, action = body.get("tab"), body.get("path"), body.get("sha"), body.get("action")
    if not (isinstance(tab, str) and isinstance(rel, str) and isinstance(sha, str) and isinstance(action, str)) or action not in dashboard_history.ACTIONS:
        return refuse(400, "badRequest", "srv.http.badRequest")
    if tab != tab_id:   # the tab of the request is the one of the body (the handler resolved it); a difference is a bad request, not a second tab
        return refuse(400, "badRequest", "srv.http.badRequest")
    try:
        with board._approve_lock:
            result = dashboard_history.change_status(board.root, rel, action, sha, tab_id, via=via, by=(who or {}).get("by"),
                                                     guard=checked if intent is not None else guard)
    except dashboard_history.HistoryError as error:
        if refused_intent:
            return refuse(503, "audit_unavailable", "srv.http.auditUnavailable")
        if error.code == "tabChanged":
            return refuse(409, "tabChanged", "srv.http.tabChanged")
        if error.code == "badRequest":
            return refuse(400, "badRequest", "srv.http.badRequest")
        if error.code in HISTORY_TEXT_KEYS:
            log(f"plan-status {action} {rel[:120]!r}: refused {error.code}")
            return refuse(error.http, error.code, HISTORY_TEXT_KEYS[error.code])
        log(f"plan-status {action} {rel[:120]!r}: error {error.detail}")
        return refuse(500, "serverError", "srv.http.serverError")
    if result["auditFailed"]:
        log(f"plan-status {result['from']}->{result['to']} {rel}: change made, audit “done” not written")
    else:
        log(f"plan-status {result['from']}->{result['to']} {rel} (sha {result['sha'][:10]})")
    _bump_history()   # a read within the TTL must see the new status and sha (after the audit failure too: the change was made)
    board.check_once()   # the tab's page sees the change (SSE `change`)
    return 200, {"ok": True, **result}


class Handler(SessionRoutesMixin, LingeringCloseMixin, BaseHTTPRequestHandler):
    server_version = f"dashboard/{__version__}"
    board: Board  # the board of the default tab, set in make_server (every route without `tab` and the language of every refusal)
    tabs: TabRegistry  # the tabs of the server, set in make_server
    verbose = False
    # Role of the socket: "page" is the one socket of the default mode (everybody reads, a session with `approver` consents), "read" has no write
    # route at all, "approve" is the consent socket of the two-socket mode, "both" is the single-port server of 1.5.0. Set by `make_server`.
    role = ports.ROLE_BOTH
    allow_proxy_headers = False
    own_port = 0
    peer_port = None
    # Socket timeout of every connection (`StreamRequestHandler.setup`): a client that opens a connection and sends no
    # request (or stops in the middle of it) is closed after 30 s instead of holding a thread. SSE only writes.
    timeout = 30

    def log_message(self, fmt: str, *args) -> None:  # noqa: N802 (stdlib API)
        if self.verbose:
            text = re.sub(r"\?\S*", "", fmt % args, count=1)   # never the query of a request line (a handover challenge, a link token)
            log(f"{self.address_string()} {text}")

    def _common_headers(self) -> None:
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")

    def _html_policy(self) -> str:
        """The CSP of an HTML answer of the page: `CSP`, plus the ONE origin its frames may load — the origin of the prototypes (`'none'` when it
        cannot be known), `'self'` with `--single-origin`. A server without a prototype origin adds nothing."""
        app = self.app
        if app is not None and getattr(app, "single_origin", False):
            return CSP + "; frame-src 'self'"
        origins = getattr(app, "origins", None)
        if origins is None:
            return CSP
        source = origins.prototype(self)
        return CSP + "; frame-src " + (source if source and ports.csp_source(source) else "'none'")

    def _with_frame_notice(self, body: bytes) -> bytes:
        """The page asked for under an address no CSP source can name says so, instead of a prototype frame that silently stays empty."""
        origins = getattr(self.app, "origins", None)
        if origins is None or not origins.frame_unavailable(self):
            return body
        text = i18n.t(self.board.lang(), "srv.http.frameUnavailable", url=f"http://127.0.0.1:{origins.page_ports[0]}/")
        notice = '<style>{}</style><div role="status" class="ss-frame-notice" data-frame-unavailable>{}</div>'.format(FRAME_NOTICE_CSS, html.escape(text)).encode("utf-8")
        return re.sub(rb"<body\b[^>]*>", lambda found: found.group(0) + notice, body, count=1)

    def _with_banner(self, body: bytes) -> bytes:
        """`--single-origin`: the permanent red banner at the start of every HTML page of the status page."""
        if not getattr(self.app, "single_origin", False):
            return body
        banner = '<style>{}</style><div role="alert" class="ss-single-origin" data-single-origin>{}</div>'.format(
            SINGLE_ORIGIN_CSS, html.escape(i18n.t(self.board.lang(), "srv.http.singleOriginBanner"))).encode("utf-8")
        return re.sub(rb"<body\b[^>]*>", lambda found: found.group(0) + banner, body, count=1)

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        if body and ctype.startswith("text/html"):
            body = self._with_banner(body)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self._common_headers()
        if ctype.startswith("text/html"):
            self.send_header("Content-Security-Policy", self._html_policy())
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code: int, data: dict) -> None:
        self._send(code, json.dumps(guard_html(data), ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    # --- the session routes of the page origin (the mixin of the prototype engine: one implementation of sessions, roles, CSRF and login limits)

    @property
    def app(self):
        """The `PrototypeApp` of the server (accounts, sessions, limits), None for a server made without one (no session routes then)."""
        return getattr(self.server, "proto_app", None)

    def _pa_send(self, status, body=b"", content_type=None, headers=None, cache="no-store") -> None:
        """The answer of a mixin route in the way of this page: its common headers (no-store, DENY, no-referrer) and, for HTML, its CSP
        unless the route names one (the login page does, with the hash of its script)."""
        if body and content_type and content_type.startswith("text/html"):
            body = self._with_banner(body)
        self.send_response(status)
        if content_type:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._common_headers()
        own_policy = False
        for key, value in (headers or {}).items():
            for item in value if isinstance(value, (list, tuple)) else [value]:
                self.send_header(key, item)
            own_policy = own_policy or key.lower() == "content-security-policy"
        if content_type and content_type.startswith("text/html") and not own_policy:
            self.send_header("Content-Security-Policy", self._html_policy())
        self.end_headers()
        if self.command != "HEAD" and body:
            self.wfile.write(body)

    def _login_page_headers(self, page: str):
        """The login page has one inline script and its style blocks: the CSP of this page lets exactly those apply (by their hashes), nothing
        else inline."""
        found = re.search(r"<script>(.*?)</script>", page, re.S)
        if found is None:
            return None
        digest = base64.b64encode(hashlib.sha256(found.group(1).encode("utf-8")).digest()).decode("ascii")
        styles = " ".join(_style_hash(block) for block in re.findall(r"<style>(.*?)</style>", page, re.S))
        policy = CSP.replace("script-src 'self'", f"script-src 'sha256-{digest}'")
        return {"Content-Security-Policy": policy.replace(STYLE_SRC, f"{STYLE_SRC} {styles}" if styles else STYLE_SRC)}

    def _session_server(self, session, user):
        """`server` of `/_api/v1/session` on the page: plus, for the session's OWN account, `passwordMin` (the minimum of a new password of the stored
        account, which a login-link session does not show among its roles) and `passwordSignIn` (the account may consent, this session may not: a
        session of a login link or a handover needs a sign-in with the password for that; never with `--single-origin`)."""
        if dashboard_sessions.is_identity_session(session):   # no account in `users.json`, no password: nothing is read from that file
            info = super()._session_server(None, None)
            info["passwordChange"] = False
            info["passwordSignIn"] = False
            if user is not None and proto_engine.APPROVER in self.app.effective_roles(user, session):
                info["alerts"] = list(self.app.alerts)
            self._identity_info(info, session)
            return info
        info = super()._session_server(session, user)
        if session is not None and user is not None:
            record = self.app.users.get(session.login) or user
            approver = proto_engine.APPROVER in proto_engine.roles_of(record)
            info["passwordMin"] = proto_engine.MIN_PASSWORD_APPROVER if approver else proto_engine.MIN_PASSWORD
            # only where a password sign-in would give the consents: not with `--single-origin`, where no session has `approver`
            info["passwordSignIn"] = approver and self._origin_kind() == "page" and proto_engine.APPROVER not in self.app.effective_roles(user, session)
        self._identity_info(info, session)
        return info

    def _identity_info(self, info: dict, session) -> None:
        """`server.identity` of `/_api/v1/session` (CORE-NOPASS A2b), only where an identity session could be honoured on this request
        (`_identity_possible`; never without the owner identity on this machine, so a server of an unpaired machine answers as before):
        `paired` (a browser is paired on this machine), `here` (this address is the one of the identity, so the page may make a session),
        `url` (that address), `loggedOut` (the browser holds the signed-out state). For an identity session also `owner: true`, the number of
        pairings, their last use and the number of identity sessions (`identity show` gives the same)."""
        if not self._identity_possible():
            return
        if self._context() == "cert":   # the listener of the team: the page learns that it is on it (no owner, no pairing, no address of an identity)
            info["identity"] = {"cert": True}
            return
        store = self._identity_sessions()
        if store is None:
            return
        state = store.pairings.state()
        port = self.server.server_address[1]
        block = {"paired": state.status == "paired", "here": self._identity_host_ok(), "url": f"http://{proto_engine.IDENTITY_HOST}:{port}/",
                 "loggedOut": self._identity_logged_out()}
        if dashboard_sessions.is_identity_session(session):
            counts = store.pairings.session_counts()
            used = [item.last_used for item in state.pairings if item.last_used is not None]
            block.update(owner=True, pairings=state.count, sessions=sum(counts.values()),
                         lastUsed=proto_engine.format_at(int(max(used) * 1000)) if used else None)
        info["identity"] = block

    def _local_only_refused(self) -> bool:
        """`--local-only`: a peer outside the loopback gets 403 on every route (the socket, not a header, decides)."""
        app = self.app
        if app is None or not app.config.local_only:
            return False
        if proto_engine.link_is_loopback_peer(self.client_address[0] if self.client_address else None):
            return False
        self.close_connection = True
        try:
            self._json(403, {"error": i18n.t(self.board.lang(), "srv.http.localOnly"), "code": "local_only"})
        except OSError:
            pass
        return True

    def _serve_session(self, route: str) -> bool:
        """The routes of the page origin for login and session (not on the read socket, not without a `PrototypeApp`): True when `route` was
        one of them and the answer is sent."""
        if route not in SESSION_ROUTES or self.role == ports.ROLE_READ or self.app is None:
            return False
        try:
            return self._session_route(self.command, route, urlparse(self.path).query)
        except PrototypeServerError as error:
            self._pa_error(error)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except OverflowError:
            self._json(400, {"error": "invalid_request"})
        except Exception as exc:  # noqa: BLE001 - a route must not take the server down; the text of the error stays in the log
            log(f"error {route}: {exc!r}")
            try:
                self._json(500, {"error": "internal_error"})
            except OSError:
                self.close_connection = True
        return True

    # --- the owner identity (CORE-NOPASS): `GET|POST /_identity/pair`, `POST /_identity/session`

    def _identity_refuse(self, status: int, code: str, key: str, **params) -> None:
        """The one shape of a refusal of an identity route: `{error, code}`, the connection closed (a refused body is not read)."""
        self.close_connection = True
        self._json(status, {"error": i18n.t(self.board.lang(), key, **params), "code": code})

    def _identity_host_ok(self) -> bool:
        """Exactly one `Host` that is `skillsync.localhost` with the port of THIS socket (no other `*.localhost`, no other port)."""
        values = self.headers.get_all("Host") or []
        port = self.server.server_address[1]
        if len(values) != 1:
            return False
        value = values[0].strip().lower()
        return value == f"{proto_engine.IDENTITY_HOST}:{port}" or (port == 80 and value == proto_engine.IDENTITY_HOST)

    def _identity_request_ok(self) -> bool:
        """A `POST` of the pairing page of this origin: JSON, `X-Status-Board: 1`, `Origin` equal to `Host`, `Sec-Fetch-Site: same-origin`
        (the origin of the prototypes is same-site: `SameSite` alone would let its scripts through)."""
        headers = self.headers
        return (headers.get("X-Status-Board") == "1"
                and (headers.get("Content-Type") or "").split(";", 1)[0].strip().lower() == "application/json"
                and ports.origin_matches(headers.get_all("Origin"), headers.get("Host"), secure=self._context() == "cert")
                and (headers.get("Sec-Fetch-Site") or "").strip().lower() == "same-origin")

    def _serve_identity(self, route: str) -> bool:
        """Every path under `/_identity/` (never delegated to the prototype engine): True when it was answered. The routes exist only on a
        socket of the page that carries sessions (not the read socket, not the origin of the prototypes), never with `--single-origin`, only
        under `Host` `skillsync.localhost:<port of this socket>` and only in the context `local` (a loopback peer, no header of an
        intermediary)."""
        if route != "/_identity" and not route.startswith("/_identity/"):
            return False
        if self._context() == "cert":
            return self._serve_cert_identity(route)
        try:
            app = self.app
            if getattr(getattr(app, "config", None), "trust_proxy", False):   # behind a proxy the routes do not exist
                self._identity_refuse(404, "not_found", "srv.http.noPage")
            elif app is not None and self.role != ports.ROLE_READ and getattr(app, "single_origin", False):   # the page is the prototypes' origin
                self._identity_refuse(403, "identity_single_origin", "identity.srv.singleOrigin")
            elif app is None or self.role == ports.ROLE_READ or self._origin_kind() != "page":
                self._identity_refuse(404, "not_found", "srv.http.noPage")
            elif not self._identity_host_ok():
                self._identity_refuse(403, "identity_host", "identity.srv.host", url=f"http://{proto_engine.IDENTITY_HOST}:{self.server.server_address[1]}/")
            elif self._context() != "local":
                self._identity_refuse(403, "identity_context", "identity.srv.context")
            elif route == "/_identity/pair":
                if self.command in ("GET", "HEAD"):
                    self._identity_pair_page()
                elif self.command == "POST":
                    self._identity_pair()
                else:
                    self.close_connection = True
                    self._pa_send(405, headers={"Allow": "GET, HEAD, POST"})
            elif route == "/_identity/session":
                if self.command == "POST":
                    self._identity_session()
                else:
                    self.close_connection = True
                    self._pa_send(405, headers={"Allow": "POST"})
            else:
                self._identity_refuse(404, "not_found", "srv.http.noPage")
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as exc:  # noqa: BLE001 - a route must not take the server down; only the type is logged (a body may hold a token)
            log(f"error {route}: {type(exc).__name__}")
            try:
                self._identity_refuse(500, "internal_error", "srv.http.serverError")
            except OSError:
                self.close_connection = True
        return True

    def _identity_page_html(self) -> str:
        """The pairing page: it reads the token from the fragment (never sent to the server, so never in a log), removes it from the address
        bar, sends it with a `POST` and shows the answer. Its texts are data attributes; its one script and style are allowed by their hashes."""
        lang = self.board.lang()
        text = lambda key: html.escape(i18n.t(lang, key), quote=True)   # noqa: E731
        return ('<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                '<title>{title}</title><style>{style}</style></head><body><main id="pair" data-working="{working}" data-done="{done}" '
                'data-missing="{missing}" data-failed="{failed}"><h1>{title}</h1><p id="state" role="status"></p>'
                '<p><a id="open" href="/" hidden>{open}</a></p></main><script>{script}</script></body></html>').format(
            lang=html.escape(lang, quote=True), title=text("identity.page.title"), working=text("identity.page.working"),
            done=text("identity.page.done"), missing=text("identity.page.missing"), failed=text("identity.page.failed"),
            open=text("identity.page.open"), style=IDENTITY_PAGE_CSS, script=IDENTITY_PAGE_JS)

    def _identity_pair_page(self) -> None:
        page = self._identity_page_html()
        self._pa_send(200, page.encode("utf-8"), "text/html; charset=utf-8", self._login_page_headers(page))

    def _identity_limiter(self):
        from . import identity
        return vars(self.app).setdefault("identity_pair_limiter", identity.PairLimiter())

    def _identity_audit(self, store, event: str, **fields) -> None:
        """A line of the audit of the identity directory (never a token); a failure is logged, the event happened."""
        if store is None or not store.audit(event, source=self._source(), port=self.server.server_address[1], **fields):
            log(f"identity audit not written ({event})")

    def _identity_limited(self, store, limiter, cert: bool = False) -> None:
        """The refusal of the locked window, audited at most once per window. `cert`: the limit of the certificate sign-in (its own event, code
        and text: there is nothing to pair)."""
        audit, suppressed = limiter.note_blocked()
        event, code, key = (("identity_cert_refused", "cert_limited", "identity.srv.certLimited") if cert
                            else ("identity_pair_refused", "pair_limited", "identity.srv.limited"))
        if audit:
            self._identity_audit(store, event, code=code, **({"suppressed": suppressed} if suppressed else {}))
        return self._identity_refuse(429, code, key)

    def _identity_body(self) -> dict | None:
        """The JSON object of a small body (at most `IDENTITY_MAX_BODY` bytes, one time limit for the whole of it), None for anything else."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if not 0 < length <= IDENTITY_MAX_BODY:
            return None
        raw = self._read_consent_body(length)
        if raw is None or len(raw) < length:
            return None
        try:
            body = proto_engine.strict_json_loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, RecursionError):
            return None
        return body if isinstance(body, dict) else None

    def _identity_pair(self) -> None:
        """`POST /_identity/pair` `{token}`: a token of `skillsync identity pair` for THIS server, once, before it expires, at most
        `PAIR_MAX_FAILURES` wrong ones per window; it sets the owner credential. Every wrong token has the same answer (no oracle)."""
        from . import identity
        if not self._identity_request_ok():
            return self._identity_refuse(403, "identity_request", "identity.srv.request")
        if not self._identity_ready():   # `identity pair` gives a token only to a server that holds [::1]; the route says it too
            return self._identity_refuse(503, "identity_ipv6", "identity.srv.ipv6", port=self.server.server_address[1])
        limiter = self._identity_limiter()
        try:
            store = identity.default_store()
        except RuntimeError:   # SKILLSYNC_FORBID_REAL_CONFIG without SKILLSYNC_CONFIG
            return self._identity_refuse(503, "identity_store", "identity.srv.store")
        if limiter.blocked():
            return self._identity_limited(store, limiter)
        body = self._identity_body()
        if body is None:
            self.close_connection = True
            return self._json(400, {"error": i18n.t(self.board.lang(), "srv.http.badRequest"), "code": "badRequest"})
        server_id = getattr(self.tabs, "server_id", None) if self.tabs is not None else None
        if store.count() >= identity.MAX_PAIRINGS:   # before the token is used: a full store must not burn it
            return self._identity_refuse(409, "too_many_pairings", "identity.srv.tooMany")
        try:
            taken = isinstance(server_id, str) and store.consume_pair_token(body.get("token"), server_id)
        except identity.IdentityError as error:
            log(f"identity store: {error.code}")
            return self._identity_refuse(503, "identity_store", "identity.srv.store")
        if not taken:
            limited = limiter.fail()
            if limited is None:   # others filled the window while this body was on its way
                return self._identity_limited(store, limiter)
            self._identity_audit(store, "identity_pair_refused", code="pair_limited" if limited else "pair_refused")
            return self._identity_refuse(403, "pair_refused", "identity.srv.refused")
        try:
            pairing, secret = store.add_pairing()
        except identity.IdentityError as error:
            log(f"identity store: {error.code}")
            self._identity_audit(store, "identity_pair_failed", code=error.code)
            if error.code == "too-many-pairings":   # filled by another pairing between the look and the write
                return self._identity_refuse(409, "too_many_pairings", "identity.srv.tooMany")
            return self._identity_refuse(503, "identity_store", "identity.srv.store")
        limiter.reset()
        self._identity_audit(store, "identity_paired", pairing=pairing.id)
        cookie = (f"{identity.CREDENTIAL_COOKIE}={secret}; HttpOnly; SameSite=Strict; Path={identity.CREDENTIAL_PATH}; "
                  f"Max-Age={identity.CREDENTIAL_MAX_AGE}")
        body = json.dumps({"paired": True, "pairing": pairing.id, "message": i18n.t(self.board.lang(), "identity.srv.paired")},
                          ensure_ascii=False).encode("utf-8")
        self._pa_send(200, body, "application/json; charset=utf-8", {"Set-Cookie": cookie})

    def _identity_credentials(self) -> list[str]:
        """Every value of the cookie `CREDENTIAL_COOKIE` the request carries (two of them, e.g. one another server set with another path,
        give no credential: fail closed)."""
        from . import identity
        found = []
        for line in self.headers.get_all("Cookie") or []:
            for part in line.split(";"):
                key, sep, value = part.strip().partition("=")
                if sep and key == identity.CREDENTIAL_COOKIE:
                    found.append(value.strip().strip('"'))
        return found

    def _identity_session(self) -> None:
        """`POST /_identity/session` `{}` (the page by itself: on load and before the idle limit) or `{"resume": true}` (a click of the person):
        the request of the page of this origin with a valid owner credential, on a server that holds [::1]; then `_identity_session_start`.
        In the signed-out state of the browser only a click makes a session (and ends that state); the page by itself gets 401
        `identity_logged_out`."""
        if not self._identity_request_ok():
            return self._identity_refuse(403, "identity_request", "identity.srv.request")
        if not self._identity_ready():
            return self._identity_refuse(503, "identity_ipv6", "identity.srv.ipv6", port=self.server.server_address[1])
        found = self._identity_credentials()
        if len(found) > 1:
            return self._identity_refuse(401, "identity_cookie_duplicate", "identity.srv.duplicate")
        body = self._identity_body() if (self.headers.get("Content-Length") or "0").strip() not in ("", "0") else {}
        if body is None or not isinstance(body.get("resume", False), bool):
            self.close_connection = True
            return self._json(400, {"error": i18n.t(self.board.lang(), "srv.http.badRequest"), "code": "badRequest"})
        resume = body.get("resume") is True
        if self._identity_logged_out() and not resume:
            return self._identity_refuse(401, "identity_logged_out", "identity.srv.loggedOut")
        secret = found[0] if found and found[0] else None
        store = self._identity_sessions()
        pairing = store.pairings.use(secret) if store is not None and secret is not None else None
        if pairing is None:
            return self._identity_refuse(401, "identity_unpaired", "identity.srv.unpaired")
        try:
            status, data, headers = self._identity_session_start(store, pairing)
        except PrototypeServerError:   # the session could not be stored, or the one it replaces could not be ended
            return self._identity_refuse(503, "identity_store", "identity.srv.store")
        if resume and self._cookie_values(IDENTITY_LOGGED_OUT_COOKIE):   # a forged one of the same path goes too (it counted for nothing)
            headers = {"Set-Cookie": [headers["Set-Cookie"], self._identity_logged_out_cookie(False)]}
        self.close_connection = True
        self._pa_send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", headers)

    # --- the identity of a team member (CORE-NOPASS B3c): `POST /_identity/cert-session` on the TLS listener only

    def _serve_cert_identity(self, route: str) -> bool:
        """The routes under `/_identity/` of the TLS listener (context `cert`): only `POST /_identity/cert-session`, on a socket of the page
        with sessions, never with `--single-origin` or behind a proxy. True: answered."""
        try:
            app = self.app
            if (route != "/_identity/cert-session" or app is None or self.role == ports.ROLE_READ or self._origin_kind() != "page"
                    or getattr(app, "single_origin", False) or getattr(app.config, "trust_proxy", False)):
                self._identity_refuse(404, "not_found", "srv.http.noPage")
            elif self.command != "POST":
                self.close_connection = True
                self._pa_send(405, headers={"Allow": "POST"})
            else:
                self._identity_cert_session()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except PrototypeServerError:   # the session could not be stored or the previous one not ended: the store, not a fault of the code
            try:
                self._identity_refuse(503, "identity_store", "identity.srv.store")
            except OSError:
                self.close_connection = True
        except Exception as exc:  # noqa: BLE001 - a route must not take the server down; only the type is logged
            log(f"error {route}: {type(exc).__name__}")
            try:
                self._identity_refuse(500, "internal_error", "srv.http.serverError")
            except OSError:
                self.close_connection = True
        return True

    def _team_registry(self) -> dict:
        """The team registry read NOW from the approved revision of the organisation layer (`registry.read_registry`; at every call, so a removed
        member is out at the next request). The layer is THE organisation layer of the SERVED project (the layers this server resolved at its
        start; never those of the working directory of the process): exactly one, else no registry. The git calls on this path have a short limit
        (`registry.REQUEST_GIT_TIMEOUT`: the consent gate waits for them). `server.registry_provider` is the seam of the tests. Anything but
        `approved` carries no members."""
        provider = getattr(self.server, "registry_provider", None)
        if provider is not None:
            return provider()
        from . import registry
        layer_set = getattr(self.server, "layer_set", None)
        layer, problem = registry._org_layer(None, project=None if layer_set is not None else self.board.root, layer_set=layer_set)
        if problem:
            return {"state": "missing", "reason": problem["code"], "members": []}
        return registry.read_registry(layer.root, layer.path, timeout=registry.REQUEST_GIT_TIMEOUT)

    def _team_on(self) -> bool:
        """The team identity is still on for this project (the manifest and the machine config both say so); `server.team_check` is the seam."""
        check = getattr(self.server, "team_check", None)
        if check is not None:
            return bool(check())
        try:
            return dashboard_listen.team_enabled(self.board.manifest())[0]
        except Exception:  # noqa: BLE001 - asked on the request path: unreadable counts as off
            return False

    def _cert_member_state(self):
        """`(member, decided)`: `decided` is True when the approved registry was read and answered (a member, or a certificate that is NOT in it);
        False when nothing could be decided (no certificate, team off, a registry that is not `approved`: dirty, no git, a timeout). An undecided
        answer never ends a session: a registry that cannot be read refuses the request, it does not delete anybody's session."""
        from . import registry
        fingerprint = getattr(self, "client_fingerprint", None)
        if not fingerprint or not self._team_on():
            return None, False
        found = self._team_registry()
        if not isinstance(found, dict) or found.get("state") != "approved":
            return None, False
        return registry.find_member(found, fingerprint), True

    def _cert_limiters(self, fingerprint: str) -> list:
        """The failure limiters of a certificate sign-in: one per certificate (5 refusals within the window) and one per client address (30,
        counting only certificates that are not in the registry and checked only for them: several members may share a NAT). The table is bounded: an unblocked entry is dropped when it grows."""
        from . import identity as identity_module
        table = vars(self.app).setdefault("identity_cert_limiters", {})
        lock = vars(self.app).setdefault("identity_cert_limiters_lock", threading.Lock())
        peer = str((getattr(self, "client_address", None) or ("",))[0])
        with lock:
            excess = len(table) - 2048
            if excess > 0:   # the oldest unblocked entries go, no more than the excess: the counters of the others stay
                for key in [key for key, item in table.items() if not item.blocked()][:excess]:
                    del table[key]
            return [table.setdefault(("fp", fingerprint), identity_module.PairLimiter()),
                    table.setdefault(("ip", peer), identity_module.PairLimiter(limit=CERT_ADDRESS_FAILURES))]

    def _identity_cert_session(self) -> None:
        """`POST /_identity/cert-session` `{}`: the certificate of this connection (the SHA-256 of its DER, from the handshake) is in the approved
        registry of the team -> an identity session `cert` of that member (renewed when the request carries a live one of the same certificate)."""
        if not self._identity_request_ok():
            return self._identity_refuse(403, "identity_request", "identity.srv.request")
        fingerprint = getattr(self, "client_fingerprint", None)
        if not fingerprint:
            return self._identity_refuse(401, "cert_required", "identity.srv.certRequired")
        store = self._identity_sessions()
        if store is None:
            return self._identity_refuse(503, "identity_store", "identity.srv.store")
        limiters = self._cert_limiters(fingerprint)   # the certificate of the request only: a request without one never gets here
        if limiters[0].blocked():   # the limit of THIS certificate
            return self._identity_limited(store.pairings, limiters[0], cert=True)
        if (self.headers.get("Content-Length") or "0").strip() not in ("", "0") and self._identity_body() is None:
            return self._identity_refuse(400, "identity_request", "identity.srv.request")
        member, decided = self._cert_member_state()   # one read of the registry per request (the memo of the TLS handler)
        if not decided:
            return self._identity_refuse(403, "registry_unavailable", "identity.srv.registryUnavailable")
        if member is None:
            if limiters[1].blocked():   # the limit of the address applies to certificates that are NOT in the registry only: a member behind the same NAT is never locked out
                return self._identity_limited(store.pairings, limiters[1], cert=True)
            for limiter in limiters:
                limiter.fail()
            self._identity_audit(store.pairings, "identity_cert_refused", code="not_a_member", fingerprint=fingerprint[:12])
            return self._identity_refuse(403, "not_a_member", "identity.srv.notMember")
        current = self._identity_lookup()
        session = None
        if current is not None and current[0].source == "cert" and current[0].fingerprint == fingerprint:
            session = store.renew(current[0])
        elif current is not None:
            try:
                store.drop(current[0])
            except proto_engine.SessionFilesError as error:
                log(f"identity session not ended ({error})")
                raise PrototypeServerError(503, "logout_failed", "the previous session could not be ended; try again") from None
        if session is None:
            session = store.create(dashboard_sessions.CERT_PAIRING, "cert", fingerprint=fingerprint)
            self._identity_audit(store.pairings, "identity_cert_session", member=member["name"], fingerprint=fingerprint[:12])
        user = dashboard_sessions.cert_user(member)
        self._login = user["login"]
        body = {"user": self.app.user_payload(user, session), "csrf": session.csrf, "server": self._session_server(session, user)}
        self.close_connection = True
        self._pa_send(200, json.dumps(body, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8",
                      {"Set-Cookie": self._identity_cookie(store, session)})

    def _cert_lookup(self):
        """`(session, account of the member)` of the `cert` session of this request, else None. At EVERY request: the page of this listener, a
        cookie of this server, a session that belongs to the certificate of THIS connection (another or no certificate: the session ends), and
        that certificate still in the approved registry with the team on (removed = the session ends now). The roles are those of the registry now."""
        app = self.app
        if app is None or self.role == ports.ROLE_READ or self._origin_kind() != "page":
            return None
        if getattr(app, "single_origin", False) or getattr(app.config, "trust_proxy", False):
            return None
        sites = self.headers.get_all("Sec-Fetch-Site") or []
        if len(sites) > 1 or (sites and sites[0].strip().lower() not in IDENTITY_FETCH_SITES):
            return None
        server_id = getattr(self.tabs, "server_id", None) if self.tabs is not None else None
        if not isinstance(server_id, str):
            return None
        store = self._identity_sessions()
        if store is None or store.server_id != server_id:
            return None
        values = self._cookie_values(store.cert_cookie_name)
        if len(values) != 1:
            return None
        session = store.lookup(values[0])
        if session is None or session.source != "cert":
            return None
        if getattr(self, "client_fingerprint", None) != session.fingerprint:   # another certificate or none: the session is over
            self._cert_drop(store, session)
            return None
        member, decided = self._cert_member_state()
        if member is None:
            if decided:   # the approved registry does not list the certificate (any more): the session is over
                self._cert_drop(store, session)
            return None   # undecided (dirty, no git, a timeout, team off): refused now, the session is not deleted
        return session, dashboard_sessions.cert_user(member)

    def _cert_drop(self, store, session) -> None:
        try:
            store.drop(session)
        except proto_engine.SessionFilesError as error:
            log(f"identity session not ended ({error})")

    def _identity_session_start(self, store, pairing) -> tuple[int, dict, dict]:
        """`(status, body, headers)` of `POST /_identity/session` that passed every check with the credential of `pairing`: the identity
        session of this browser on this server, renewed when the request carries a live one of the same pairing, else a new one (a live one
        of another pairing ends first). The body has the shape of a sign-in (`user`, `csrf`, `server`); the cookie is the one of this server."""
        current = self._identity_lookup()
        session = None
        if current is not None and current[0].pairing == pairing.id:
            session = store.renew(current[0])
        elif current is not None:
            try:
                store.drop(current[0])
            except proto_engine.SessionFilesError as error:
                log(f"identity session not ended ({error})")
                raise PrototypeServerError(503, "logout_failed", "the previous session could not be ended; try again") from None
        if session is None:
            session = store.create(pairing.id)
            self._identity_audit(store.pairings, "identity_session", pairing=pairing.id)
        user = dashboard_sessions.identity_user()
        self._login = user["login"]
        body = {"user": self.app.user_payload(user, session), "csrf": session.csrf, "server": self._session_server(session, user)}
        return 200, body, {"Set-Cookie": self._identity_cookie(store, session)}

    # --- the identity sessions at every request (CORE-NOPASS A2a)

    def _identity_sessions(self):
        """The identity session store of this server (one per app, made at its first use, with the `serverId` of this process), None without a
        server id or without an identity directory (`SKILLSYNC_FORBID_REAL_CONFIG` without `SKILLSYNC_CONFIG`)."""
        app = self.app
        if app is None:
            return None
        store = vars(app).get("identity_sessions")
        if store is not None:
            return store
        server_id = getattr(self.tabs, "server_id", None) if self.tabs is not None else None
        if not isinstance(server_id, str):
            return None
        from . import identity
        try:
            made = dashboard_sessions.IdentitySessionStore(identity.default_store(), server_id, clock=getattr(app, "clock", None), log=log)
        except (RuntimeError, ValueError):
            return None
        with _IDENTITY_STORE_LOCK:
            store = vars(app).get("identity_sessions")
            if store is None:
                made.sweep()
                store = vars(app).setdefault("identity_sessions", made)
        return store

    def _cookie_values(self, name: str) -> list[str]:
        """Every value of the cookie `name` in the request (every `Cookie` line)."""
        found = []
        for line in self.headers.get_all("Cookie") or []:
            for part in line.split(";"):
                key, sep, value = part.strip().partition("=")
                if sep and key == name:
                    found.append(value.strip().strip('"'))
        return found

    def _identity_ready(self) -> bool:
        """This process holds [::1] on the ports of all its sockets (`serve` sets `identity_ipv6` after the bind, only on a machine where the
        owner identity is on): without it a browser that opens `skillsync.localhost` on [::1] could reach another program, so no identity
        session is made or honoured (a server started before the pairing holds nothing until its restart)."""
        return getattr(self.app, "identity_ipv6", False) is True

    def _identity_possible(self) -> bool:
        """Could an identity session be honoured on this request, whatever its cookies: the server holds [::1], the socket of the page (not the
        read socket, not the origin of the prototypes), no `--single-origin`, no trusted proxy, the context `local` (a loopback peer, no header
        of an intermediary, a loopback `Host`; TLS and `--allow-remote-approvals` never widen it)."""
        app = self.app
        if app is not None and self._context() == "cert":   # the listener of the team: no [::1] needed, the certificate is the proof
            return (self.role != ports.ROLE_READ and self._origin_kind() == "page" and not getattr(app, "single_origin", False)
                    and not getattr(app.config, "trust_proxy", False))
        if app is None or self.role == ports.ROLE_READ or self._origin_kind() != "page" or not self._identity_ready():
            return False
        if getattr(app, "single_origin", False) or getattr(app.config, "trust_proxy", False):
            return False
        return self._context() == "local"

    def _identity_logged_out(self) -> bool:
        """The browser holds the signed-out state of the owner identity: a cookie `IDENTITY_LOGGED_OUT_COOKIE` whose value this machine made
        (`IdentityStore.logged_out_marker_ok`); a forged or malformed value, whatever its path, counts as none."""
        values = self._cookie_values(IDENTITY_LOGGED_OUT_COOKIE)
        if not values:
            return False
        store = self._identity_sessions()
        return store is not None and any(store.pairings.logged_out_marker_ok(value) for value in values)

    def _identity_logged_out_cookie(self, on: bool) -> str | None:
        """The `Set-Cookie` of the signed-out state (`on`) or of its end; None when the marker cannot be made (no key: a warning, the
        logout itself still ends the sessions)."""
        value, age = ("", 0)
        if on:
            store = self._identity_sessions()
            value = store.pairings.logged_out_marker() if store is not None else None
            if value is None:
                log("WARNING: the signed-out state of the owner identity could not be set (no key in the identity store)")
                return None
            age = IDENTITY_LOGGED_OUT_MAX_AGE
        return f"{IDENTITY_LOGGED_OUT_COOKIE}={value}; HttpOnly; SameSite=Strict; Path=/; Max-Age={age}"

    def _identity_lookup(self):
        """`(session, synthetic account)` of the identity session of this request, else None. Checked at EVERY request, reads too:
        `_identity_possible` (the server holds [::1], the socket of the page, no `--single-origin`, no trusted proxy, the context `local`),
        `Sec-Fetch-Site` empty, `none` or `same-origin`, no signed-out state in the browser, exactly one cookie of this server, and in the store:
        a live session of this process whose pairing still exists. In the context `cert` (the TLS listener): `_cert_lookup`."""
        if self._context() == "cert":
            return self._cert_lookup()
        if not self._identity_possible():
            return None
        sites = self.headers.get_all("Sec-Fetch-Site") or []
        if len(sites) > 1 or (sites and sites[0].strip().lower() not in IDENTITY_FETCH_SITES):
            return None
        if self._identity_logged_out():
            return None   # signed out in this browser (on any port): nothing until a deliberate sign-in
        server_id = getattr(self.tabs, "server_id", None) if self.tabs is not None else None
        if not isinstance(server_id, str):
            return None
        values = self._cookie_values(dashboard_sessions.identity_cookie_name(server_id))
        if len(values) != 1:
            return None   # none, or two (fail closed)
        store = self._identity_sessions()
        if store is None or store.server_id != server_id:
            return None
        session = store.lookup(values[0])
        if session is None or session.source != "owner":   # a session of a certificate is never the owner of this computer: its cookie is the `__Host-` one of the TLS listener only
            return None
        return session, dashboard_sessions.identity_user()

    def _identity_cookie(self, store, session, expire: bool = False) -> str:
        """The cookie of an identity session: `Path=/`, `HttpOnly`, `SameSite=Strict`, the life that is left of its absolute limit."""
        value, age = ("", 0) if expire else (session.token, store.max_age(session))
        if session.source == "cert":   # `__Host-`: Secure, Path=/, no Domain
            return f"{store.cert_cookie_name}={value}; Secure; HttpOnly; SameSite=Strict; Path=/; Max-Age={age}"
        return f"{store.cookie_name}={value}; HttpOnly; SameSite=Strict; Path=/; Max-Age={age}"

    def _session(self):
        """The session of this request: a session of the project (a password, a login link, a handover) first, else the identity session. On the
        listener of the team (context `cert`) only the session of the certificate counts: a cookie of a password session of the project gives nothing there."""
        if self._context() == "cert":
            found = self._identity_lookup()
            return found if found is not None else (None, None)
        session, user = super()._session()
        if session is not None and user is not None:
            return session, user
        found = self._identity_lookup()
        return found if found is not None else (session, user)

    def _cookie(self, token, expire=False, session=None):
        if dashboard_sessions.is_identity_session(session):   # `GET /_api/v1/session` sends the cookie again: the identity one, never the project's
            store = self._identity_sessions()
            if store is not None:
                return self._identity_cookie(store, session, expire)
        return super()._cookie(token, expire, session)

    def _drop_old_session(self, old_session):
        """A sign-in (a password, a login link) replaces an identity session too: it ends first (503 when its file stays)."""
        if not dashboard_sessions.is_identity_session(old_session):
            return super()._drop_old_session(old_session)
        store = self._identity_sessions()
        try:
            if store is not None:
                store.drop(old_session)
        except proto_engine.SessionFilesError as error:
            self.app.log(proto_engine.tr("proto.srv.log.logoutFailed", reason=str(error)))
            raise PrototypeServerError(503, "logout_failed", "the previous session could not be ended; try again") from None

    def _session_api(self, method, path, session, user):
        """The session API of the mixin; for an identity session (it has no account in `users.json`): the logout ends it (and the sessions
        handed over from it) in the identity store and sets the signed-out state of the browser, a new password is refused; the handover to
        the origin of the prototypes is the one of the mixin (the session there has neither `approver` nor `developer`, `ProtoOriginHandler`)."""
        if not dashboard_sessions.is_identity_session(session):
            return super()._session_api(method, path, session, user)
        prefix = proto_engine._API_PREFIX
        if path == prefix + "/logout":
            self._require_method(method, ("POST",))
            self._post_checks(session, user, allow_must_change=True, read_body=False, body_seconds=proto_engine.LOGIN_BODY_SECONDS)
            store = self._identity_sessions()
            self.app.handoffs.drop_session(session)
            try:
                if store is not None:
                    store.drop(session)
            except proto_engine.SessionFilesError as error:
                self.app.log(proto_engine.tr("proto.srv.log.logoutFailed", reason=str(error)))
                raise PrototypeServerError(503, "logout_failed", "the session could not be ended; try again") from None
            self._login = session.login
            if store is not None:
                self._identity_audit(store.pairings, "identity_logout", pairing=session.pairing)
            cookies = [self._identity_cookie(store, session, expire=True)] if store is not None else []
            marker = None if session.source == "cert" else self._identity_logged_out_cookie(True)   # the signed-out state is the owner's; a certificate signs in again by itself
            if marker is None and session.source != "cert":   # the page would sign in again by itself: the sessions are ended, but the logout is not reported as done
                raise PrototypeServerError(503, "logout_failed", "the signed-out state could not be set; check the identity store")
            self._pa_empty(204, {"Set-Cookie": cookies + ([marker] if marker is not None else [])})
            return True
        if path == prefix + "/password":
            self._require_method(method, ("POST",))
            self.close_connection = True
            raise PrototypeServerError(403, "password_change_unavailable", "this session has no password: it comes from the pairing of this computer")
        return super()._session_api(method, path, session, user)

    def _logout_cookies(self, session):
        """A logout of a session of the project (a password, a login link) on a server that holds [::1]: the browser may hold an identity
        session too (the password one came first), so it ends as well and the browser gets the signed-out state: no silent sign-in as the
        owner after a logout. Nothing on a server without the owner identity (the answer stays as before)."""
        if not self._identity_possible():
            return []
        cookies = []
        found = self._identity_lookup()
        store = self._identity_sessions()
        if found is not None and store is not None:
            self.app.handoffs.drop_session(found[0])
            try:
                store.drop(found[0])
            except proto_engine.SessionFilesError as error:   # the password session has ended; this one ends at its idle limit
                log(f"identity session not ended at a logout ({error})")
            self._identity_audit(store.pairings, "identity_logout", pairing=found[0].pairing)
            cookies.append(self._identity_cookie(store, found[0], expire=True))
        marker = self._identity_logged_out_cookie(True)
        return cookies + ([marker] if marker is not None else [])

    def _worker_refused(self) -> bool:
        """`--single-origin`: the page is the origin of the prototypes, so no request for a service worker is answered on any of its routes."""
        if not getattr(self.app, "single_origin", False) or self.headers.get("Service-Worker") is None:
            return False
        self.close_connection = True
        try:
            self._json(403, {"error": proto_engine.tr("proto.srv.http.serviceWorker", language=self.board.lang()), "code": "service_worker_refused"})
        except OSError:
            pass
        return True

    def _host_refused(self) -> bool:
        """Every endpoint: a `Host` outside loopback, `--approve-host` and `--read-host` (DNS rebinding, an unlisted
        tunnel or LAN name) gets 403 without any content; the refusal goes to the verbose log only. Passing this check is
        enough for reads; a write also needs `_approve_allowed` (loopback or `--approve-host`)."""
        host = request_host(self.headers.get("Host"))
        if self._host_allowed(host):
            return False
        if self.verbose:
            log(f"refused {self.command} {urlparse(self.path).path[:120]!r}: Host not on the list ({host[:80]!r})")
        try:
            self._json(403, {"error": host_refused_message(self.role, self.headers.get("Host"), self.board.lang()), "code": "host_refused"})
        except OSError:
            pass
        return True

    def _host_allowed(self, host: str) -> bool:
        """May this `Host` open the page on this socket? Single-port: loopback, `--approve-host`, `--read-host` (as in 1.5.0). Two-port
        sockets add the IP literals of this machine (a phone opens `http://<IP>:<port>/` without being listed; a literal cannot come
        from DNS rebinding) and, on the read socket only, the machine's own host name (`ports.own_names`, text match, no DNS) and differ by role: the read socket accepts `--read-host` (also `'*'`), the consent socket never does."""
        board = self.board
        if self.role == ports.ROLE_BOTH:
            public = _origin_host_of(getattr(self.app, "public_url", None))   # only a name `--public-url` gave
            return host in board.approve_hosts or host in board.read_hosts or (public is not None and host == public)
        if host in board.approve_hosts or ports.is_local_ip(host):
            return True
        if self.role == ports.ROLE_PAGE:   # the one socket: the names of a viewer or a proxy (`--read-host`, `--public-url`) and the machine's own
            app = self.app
            public = _origin_host_of(getattr(app, "public_url", None) or app.config.page_url) if app is not None else None
            return host in board.read_hosts or host in ports.own_names() or (public is not None and host == public)   # `'*'` opens the read socket only
        return self.role == ports.ROLE_READ and (host in board.read_hosts or "*" in board.read_hosts or host in ports.own_names())

    def _delegate_prototype(self, route: str) -> bool:
        """`--single-origin`: a path that is not the page's goes to the dispatch of the prototype engine (the same `PrototypeApp`, no copy of
        its code): the engine's handler works on the streams and headers of this request. True when it answered."""
        app = self.app
        if (app is None or self.role == ports.ROLE_READ or not getattr(app, "single_origin", False)
                or route in PAGE_ROUTES or route.startswith(PAGE_PREFIXES)):
            return False
        handler = proto_engine.PrototypeRequestHandler.__new__(proto_engine.PrototypeRequestHandler)
        handler.__dict__.update(self.__dict__)
        handler._dispatch(self.command)
        self.close_connection = handler.close_connection
        return True

    def _canonical_redirect(self, route: str) -> bool:
        """A document of the page asked for under another name than the flags give is sent to the canonical origin (not on the read socket)."""
        origins = getattr(self.app, "origins", None)
        if origins is None or self.role == ports.ROLE_READ or route not in DOCUMENT_ROUTES:
            return False
        canonical = origins.redirect(self)
        if canonical is None:
            return False
        query = urlparse(self.path).query
        self._pa_send(302, headers={"Location": canonical + route + ("?" + query if query else ""), "Set-Cookie": origins.redirect_marker(self)})
        return True

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def _tab_board(self, query: dict) -> "Board | None":
        """The board of `?tab=<id>` (the default tab without it); None for an id outside `ID_PATTERN`, an unknown or a removed tab."""
        raw = (query.get("tab") or [None])[0]
        board = self.board if raw is None else (self.tabs.board(raw) if dashboard_worktrees.ID_PATTERN.fullmatch(raw) else None)
        if board is not None and self.tabs.is_shut(self.tabs.default_id if raw is None else raw):   # the start directory got an exclusion: no reads, as for an unknown tab
            return None
        if board is not None:
            board.touch()   # asked for: the observer keeps the signature of this tab fresh for a while
            board.catch_up()
        return board

    def _status_answer(self, query: dict) -> tuple[int, dict]:
        """`(code, answer)` of `/api/status`, built in one `secrets_scope`: the environment secrets are read once per request. The one place of
        the server that opens it; nothing here writes to the socket."""
        with secrets_scope():
            if "p" in query and "tab" not in query and "plan" not in query:
                query = self._plan_page_query(query)   # `?p=<id>` (the address of the page): the tab and the path of that plan
            tab_board = self._tab_board(query)
            if tab_board is None:
                return 404, {"error": i18n.t(self.board.lang(), "srv.http.unknownTab"), "code": "unknownTab"}
            data = tab_board.status((query.get("plan") or [None])[0])
            here, viewer = self._approvals_role()
            approver = self._approver_view()
            if not (approver and here) and isinstance(data.get("feedback"), dict):   # the drafts' content only for a session with `approver` that may consent now: the rest gets `{draft, state}` (the answer is built per request, no cache)
                data["feedback"] = feedback.read_form(data["feedback"])
            data["approvals"] = dict(data["approvals"]) if approver else public_approvals(data["approvals"])
            data["approvals"]["here"] = here
            data["approvals"]["viewer"] = viewer
            if len(self.tabs.ids()) > 1:   # a project server with several tabs: the list for the tab bar (a server of one tab answers as before)
                data["worktrees"] = self.tabs.worktrees()
                self._link_plans(data, (query.get("tab") or [None])[0] or self.tabs.default_id)
            if self.role != ports.ROLE_BOTH:   # the role is the socket, never the header
                data["approvals"]["role"] = self.role
            data["approvals"]["tokenRequired"] = False   # there is no token any more (the field stays for the renderers of earlier versions)
            session = self._session_summary()
            if getattr(self.app, "single_origin", False):
                data["singleOrigin"] = True   # no consents from the page; the page shows its banner
            if session is not None:   # only for a signed-in request: the account of THIS session, never another one (added to the `session.url` object of the contract)
                data["session"] = {**(data.get("session") if isinstance(data.get("session"), dict) else {}), **session}
            masked = test_events.mask_setting(tab_board.manifest())
            data = engine.finalize_show(data, masked)   # secrets masked except the raw `tests` (decision 6); the milestone fields by `milestone_cli.mask`
            if not self._signed_in():   # a signed-in account sees what `dashboard show` shows its operator
                own = {**data["session"], "url": None} if session is not None else None   # not the link to the session of the agent
                data = public_status(data, self._pseudonyms(), self._public_roots())
                if not masked and isinstance(data.get("tests"), dict):   # the page warns this reader: the results are as the tests printed them
                    data["tests"] = {**data["tests"], "publicRaw": True}
                self._public_titles(tab_board, data)
                if own is not None:   # the account of THIS request (one that must change its password): its own data
                    data["session"] = own
            if isinstance(data.get("prototype"), dict):   # after the redaction: the origin is a fact of THIS request, not a text of the project
                data["prototype"] = {**data["prototype"], **self._prototype_facts(tab_board)}
            return 200, data

    def do_GET(self) -> None:  # noqa: N802
        if self._local_only_refused() or self._host_refused() or self._worker_refused():
            return None
        url = urlparse(self.path)
        query = parse_qs(url.query)
        route = url.path
        if (self._canonical_redirect(route) or self._serve_identity(route) or self._serve_session(route)
                or self._delegate_prototype(route)):
            return None
        try:
            viewed = PROTOTYPE_VIEW_ROUTE.fullmatch(route)
            if viewed is not None:
                return self._prototype_view(viewed.group(1), query)
            if route == "/api/status":
                code, data = self._status_answer(query)
                return self._json(code, data)   # written after the scope of the answer is closed: a slow client does not keep the secrets
            tab_board = None
            if route in TAB_ROUTES:
                tab_board = self._tab_board(query)
                if tab_board is None:
                    return self._json(404, {"error": i18n.t(self.board.lang(), "srv.http.unknownTab"), "code": "unknownTab"})
            if route in ("/", "/index.html"):
                return self._asset("index.html")
            if route.startswith("/assets/"):
                return self._asset(route[len("/assets/"):])
            if route == "/api/tests":   # read-only on BOTH sockets, like /api/status (the same rule: no write route anywhere near it)
                one = lambda name: (query.get(name) or [None])[0]
                try:
                    body = dashboard_tests.tests_response(tab_board.root, one("run"), one("step"), one("attempt") or "0", one("group"), one("limit") or 500, one("offset") or 0)
                except (ValueError, TypeError):
                    body = None
                if body is None:
                    return self._json(404, {"error": i18n.t(tab_board.lang(), "srv.http.noTestRun")})
                body = dashboard_tests.finalize_response(body, test_events.mask_setting(tab_board.manifest()))
                if not self._signed_in():
                    body = public_tests_response(body, public_text_filter(self._public_roots()))
                return self._json(200, body)
            if route == "/api/doc":
                doc = tab_board.doc((query.get("path") or [None])[0])   # resolved under the root of THIS tab only
                if doc is None:
                    return self._json(404, {"error": i18n.t(tab_board.lang(), "srv.http.docUnavailable")})
                return self._json(200, doc)
            if route == "/api/tabs":   # the tabs without any token; the same on every socket that may read
                answer = {"tabs": self.tabs.summary(), "current": self.tabs.default_id}
                hidden = self.tabs.hidden_summary()
                if hidden is not None:
                    answer["hidden"] = hidden
                if not self._signed_in():
                    answer = public_tabs_response(answer, public_text_filter(self._public_roots()))
                return self._json(200, answer)
            if route == "/api/history":   # the finished plans of every tab (lazy: only when the page asks), read from the roots of the registered tabs
                data = history_response(self.tabs)
                data["here"] = self._approvals_role()[0]
                if not self._signed_in():
                    data = public_history(data, public_text_filter(self._public_roots()))
                return self._json(200, data)
            if route == "/api/plans":   # the plans of every tab and of `dashboard.plans`, each with its worktree (lazy: only when the page asks)
                data = plans_response(self.tabs)
                data["here"] = self._approvals_role()[0]
                if not self._signed_in():
                    data = public_plans_response(data, public_text_filter(self._public_roots()))
                return self._json(200, data)
            if route == "/api/plan-doc":   # the document of a plan of `dashboard.plans`: read only, by the id of the plan
                doc = plan_document(self.tabs, (query.get("p") or [None])[0], self.board.lang())
                if doc is None:
                    return self._json(404, {"error": i18n.t(self.board.lang(), "srv.http.docUnavailable"), "code": "unavailable"})
                if not self._signed_in():
                    doc = public_tree(doc, public_text_filter(self._public_roots()))
                return self._json(200, doc)
            if route == "/events":
                if self.command == "HEAD":  # headers only; takes no SSE slot and opens no stream
                    return self._send(200, b"", "text/event-stream; charset=utf-8")
                return self._events(tab_board)
            if route == "/api/descriptions":
                return self._json(200, load_descriptions(self.board.descriptions, self.board.lang()))
            if route == "/healthz":
                answer = {"ok": True, "version": self.board.version}
                if self.tabs is not None:   # random per process, not a secret (never derived from a token): `dashboard url` and the append of `dashboard serve` tell this server from a stranger on the port
                    answer["serverId"] = self.tabs.server_id
                return self._json(200, answer)
            return self._json(404, {"error": i18n.t(self.board.lang(), "srv.http.noPage")})
        except (BrokenPipeError, ConnectionResetError):
            return None
        except Exception as exc:
            log(f"error {route}: {exc!r}")
            try:
                return self._json(500, {"error": i18n.t(self.board.lang(), "srv.http.serverError")})
            except OSError:
                return None

    def _plan_page_query(self, query: dict) -> dict:
        """`query` of `/api/status?p=<id>`: the id of a plan of the list (`/api/plans`) becomes `tab` (the worktree of the plan, else the tab that holds its file) and
        `plan` (its path). An unknown id, a plan of `dashboard.plans` and a plan of a worktree the registry hides change nothing: the status answers as without it."""
        wanted = (query.get("p") or [None])[0]
        if not isinstance(wanted, str) or re.fullmatch(r"[0-9a-f]{12}", wanted) is None:
            return query
        try:
            found = plans_state(self.tabs)["index"].get(wanted)
        except Exception as exc:  # noqa: BLE001 - the list is an aid: the status stays answerable
            log(f"plans: {exc!r}")
            return query
        if not found or found["tab"] is None:
            return query
        worktree = found["worktree"]
        holds = found.get("copyTabs")   # the worktree of the link may hold no copy of the plan: then the status shows the tab that does, never another plan
        tab = worktree["id"] if worktree["state"] == "linked" and worktree["id"] in self.tabs.ids() and (holds is None or worktree["id"] in holds) else found["tab"]
        return {**query, "tab": [tab], "plan": [found["rel"]]}

    def _link_plans(self, data: dict, tab_id: str) -> None:
        """`plans[].worktree` of the status of a server with several tabs: the link of every plan of the tab `tab_id`, from the list that was built last (`plans_links`:
        the request never builds it; a plan without a link in it, and every plan while the list is cold, has no `worktree`)."""
        try:
            links = plans_links(self.tabs)
        except Exception as exc:  # noqa: BLE001 - the list is an aid: the status stays answerable
            log(f"plans: {exc!r}")
            return
        if links is not None and isinstance(data.get("plans"), list):   # new row objects: the lists of a status the board keeps are never changed
            data["plans"] = [{**row, "worktree": dict(links[(tab_id, row.get("path"))])} if (tab_id, row.get("path")) in links else row for row in data["plans"]]

    def _public_titles(self, board: "Board", data: dict) -> None:
        """The titles of `prototypes[]` for an anonymous reader, again from the whole title: the filter first, the cut after it (a title cut
        first could keep a piece of a path or of an address). The whole title is masked again before that: it comes from the memory of the server,
        which may be older than a secret, and after the second layer of `finalize_show`."""
        clean = public_text_filter(self._public_roots())
        rows = []
        for row in data.get("prototypes") or []:
            whole = (board.prototype_overview(row.get("slug")) or {}).get("title") if row.get("title") else None
            rows.append({**row, "title": engine.shown_title(redact(whole), clean)} if whole else row)
        if "prototypes" in data:
            data["prototypes"] = rows

    def _prototype_facts(self, board: "Board") -> dict:
        """The fields of `prototype` in `/api/status` that depend on the request; empty for a server without a prototype engine. `url`: the origin
        of the prototypes as THIS request sees it (None when it cannot be known: no link, no frame, no handover); `served`: the origin shows
        the prototypes of this tab; `frame`: the page may show a prototype in a frame (two origins that a CSP source can name)."""
        app = self.app
        if app is None:
            return {}
        single = bool(getattr(app, "single_origin", False))
        if single:   # one origin: the prototypes live where the page is
            found = proto_engine.origin_authority(self.headers.get("Host"))
            scheme = "https" if self._context() == "tls" else "http"
            url = None if found is None else f"{scheme}://{found[0]}" + (f":{found[1]}" if found[1] is not None else "")
        else:
            origins = getattr(app, "origins", None)
            if origins is None:
                return {}
            url = origins.prototype(self)
        try:
            _tab_prototypes(app, board, writable=False)
            served = True
        except PrototypeServerError:
            served = False
        return {"url": url, "served": served, "frame": bool(url and served and not single and ports.csp_source(url))}

    def _prototype_view(self, slug: str | None, query: dict) -> None:
        """`GET /api/prototypes[/<slug>]`: only a signed-in session of the page (an anonymous reader reads the prototypes on their origin,
        redacted by the engine); nothing is written and nothing here is an authorization: every action passes the gate of the writes."""
        app = self.app
        lang = self.board.lang()
        refuse = lambda status, code, key: self._json(status, {"error": i18n.t(lang, key), "code": code})   # noqa: E731
        if app is None or self.role == ports.ROLE_READ:
            return refuse(404, "not_found", "srv.http.noPage")
        session, user = self._session()
        if session is None or user is None:
            expired = bool(self._cookie_token())
            return refuse(401, "session_expired" if expired else "login_required", "srv.http.sessionExpired" if expired else "srv.http.loginRequired")
        if user["mustChange"]:
            return refuse(403, "password_change_required", "srv.http.passwordChangeRequired")
        board = self._tab_board(query)
        if board is None:
            return refuse(404, "unknownTab", "srv.http.unknownTab")
        try:
            root, writable = _tab_prototypes(app, board, writable=slug is not None)
            if slug is None:
                return self._json(200, _prototype_listing_view(app, root))
            role = proto_engine.primary_role(app.restrict_user(session, user))
            return self._json(200, _prototype_detail_view(app, root, writable, slug, user["login"], role, self._pseudonyms()))
        except PrototypeServerError as error:
            key = ("srv.http.protoOtherTab" if error.code == "prototypes_not_served"
                   else "srv.http.protoNotFound" if error.status == 404 else "srv.http.protoRefused")
            return refuse(error.status, error.code, key)
        except OSError as error:   # a file of the prototype that cannot be read now
            log(f"prototype view {slug or 'project'}: {type(error).__name__}")
            return refuse(404, "not_found", "srv.http.protoNotFound")

    def _approvals_role(self) -> tuple[bool, bool]:
        """`(here, viewer)` of this request: `here` = this request could give a consent (the consents are on and it comes locally or through TLS),
        `viewer` = it could not (read only). The right itself is the session with `approver` (`session` of `/api/status`); the one place that decides
        the two flags of `/api/status`."""
        if self.role == ports.ROLE_READ:
            return False, True
        here = bool(self.board.approvals) and self._consent_context_ok()
        return here, not here

    def _session_summary(self) -> dict | None:
        """`{account, roles, mode}` of the signed-in session of this request (`mode`: `password`, `link`, `handoff` or the source of an identity
        session, `owner`: how the session began), None for an
        anonymous one or a server without accounts. The roles are the effective ones (a session of a login link or a handover has no `approver`)."""
        app = self.app
        if app is None or self.role == ports.ROLE_READ:
            return None
        session, user = self._session()
        if session is None or user is None:
            return None
        return {"account": proto_engine.account_of(user), "roles": list(app.effective_roles(user, session)),
                "mode": session.via if session.via in ("link", "handoff") or dashboard_sessions.is_identity_session(session) else "password"}

    def _signed_in(self) -> bool:
        """Does this request see the full status: a session of an account that need not change its password (never on the read socket)?"""
        app = self.app
        if app is None or self.role == ports.ROLE_READ:
            return False
        session, user = self._session()
        return bool(session is not None and user is not None and not user["mustChange"])

    def _pseudonyms(self):
        app = self.app
        try:
            records = app.users.users() if app is not None else []
        except proto_engine.UserError:   # a damaged users file: nobody has an account name, the page stays up
            records = []
        return proto_engine.Pseudonyms(records)

    def _public_roots(self) -> list[str]:
        """The directories of the working copies of the tabs and of the main one: the paths an anonymous reader sees as relative."""
        roots = [str(board.root) for board in self.tabs.boards()]
        main = self.tabs.main_root()
        return roots + ([str(main)] if main is not None else [])

    def _approver_view(self) -> bool:
        """Is this request one of a signed-in account with the effective role `approver` that need not change its password? Only such a request sees who
        consented, and (together with the context of the consents) the content of the feedback drafts."""
        app = self.app
        if app is None or self.role == ports.ROLE_READ:
            return False
        session, user = self._session()
        return bool(session is not None and user is not None and not user["mustChange"] and proto_engine.APPROVER in app.effective_roles(user, session))

    # --- consents: a session with the role `approver` (no token, no second password)

    def _consent_context_ok(self) -> bool:
        """Consents come only locally (a loopback peer, no proxy header, a loopback `Host`) or through TLS (a trusted proxy that forwards HTTPS); the
        explicit `--allow-remote-approvals` lifts that for a trusted network."""
        app = self.app
        if app is None or self._origin_kind() != "page":
            return False
        return self._context() in ("local", "tls", "cert") or bool(getattr(app, "allow_remote_approvals", False))

    def _origin_is_configured(self, origin: str | None) -> bool:
        """With `--public-url` a consent that does not come directly (loopback, no intermediary) names exactly that origin."""
        origins = getattr(self.app, "origins", None)
        if origins is None or origins.public_url is None or origins.direct(self):
            return True
        found = urlparse((origin or "").strip().lower())
        expected = urlparse(origins.public_url)
        return found.scheme == expected.scheme and ports.host_key(found.netloc, found.scheme) == ports.origin_key(origins.public_url)

    def _consent_audit(self, event: str, user=None, **fields) -> None:
        """One line of `run/audit.jsonl`: `event`, `account` (the pseudonym, when the session is known), `source`, never a password, a token or a body.
        A refusal repeated within a second from the same source with the same code, route and tab is folded into a `suppressed` count of the next line (a flood of
        anonymous POSTs must not become a flood of fsyncs). What the client may write freely does not split the fold: every tab id the server does not know is one,
        and the actions on prototypes that do not exist count by the action alone."""
        app = self.app
        if app is None:
            return
        source = self._source()
        account = proto_engine.account_of(user) if user is not None else None
        if event == "consent_refused":
            route, tab = fields.get("route"), fields.get("tab")
            action = prototype_action(route or "")
            if action is not None and (action[0] is None or os.path.isdir(os.path.join(app.root, action[0]))):
                action = None   # a prototype that is there (or the route of the whole project) keeps a line of its own
            if tab is not None and tab not in self.tabs.ids():
                tab = ""
            key = (source, fields.get("code"), account, route if action is None else (action[1],), tab)
            now = _consent_fold_clock()
            with _CONSENT_AUDIT_LOCK:
                # on the app, not in a table keyed by `id(app)`: a new app may get the address of a freed one, and must not get its counts
                table = vars(app).setdefault("consent_audit_seen", {})   # key -> (time of the last written refusal, folded since)
                last, folded = table.get(key, (None, 0))
                if last is not None and now - last < 1.0:
                    table[key] = (last, folded + 1)
                    return
                if len(table) > 1024:
                    table.clear()
                table[key] = (now, 0)
            if folded:
                fields["suppressed"] = folded
        if account:
            fields["account"] = account
        app.audit_event(event, source=source, **fields)

    def _consent_refuse(self, status: int, code: str, key: str, lang: str, user=None, route: str = "") -> None:
        """The one shape of every refusal of a consent: `{error, code}` with a fixed text of the catalogue; audited; nothing was written."""
        self._consent_audit("consent_refused", user, code=code, http=status, route=route)
        self.close_connection = True   # the body of a refused POST is not read
        self._json(status, {"error": i18n.t(lang, key), "code": code})

    def _consent_gate(self, route: str, lang: str, roles: tuple | None = None):
        """The session gate of `POST /api/approve|feedback-approve|plan-status` and of the actions on prototypes (`prototype_action`).
        Order: where the request comes from (local or TLS) -> the request
        itself (`X-Status-Board`, JSON, the exact `Origin` — `https` through TLS —, `Sec-Fetch-Site: same-origin`) -> the session (401 `login_required`
        without a cookie, `session_expired` for a cookie that no longer opens one) -> CSRF -> the role `approver` (a login-link or handover session never
        has it) -> `password_change_required` -> `approvals_disabled`. Returns `{session, user, who}` or None after a refusal (sent and audited). A refusal
        says only which step failed, never whether an account or a role exists. `roles` (the actions on a prototype): one of these effective roles
        instead of `approver`, `()` = any account (the matrix of the engine decides about the operation); the roles must then stay the same until
        the write."""
        app = self.app
        refuse = lambda status, code, key, user=None: self._consent_refuse(status, code, key, lang, user, route)   # noqa: E731
        if app is None:
            return refuse(401, "login_required", "srv.http.loginRequired")
        if getattr(app, "single_origin", False):
            return refuse(403, "approvals_disabled", "srv.http.singleOriginConsents")
        if not self._consent_context_ok():
            return refuse(403, "consent_context", "srv.http.consentContext")
        headers = self.headers
        if (headers.get("X-Status-Board") != "1" or not (headers.get("Content-Type") or "").split(";", 1)[0].strip().lower() == "application/json"
                or not ports.origin_matches(headers.get_all("Origin"), headers.get("Host"), secure=self._context() in ("tls", "cert"))
                or (headers.get("Sec-Fetch-Site") or "").strip().lower() != "same-origin"
                or not self._origin_is_configured(headers.get("Origin"))):
            return refuse(403, "consent_refused", "srv.http.consentRefused")
        session, user = self._session()
        if session is None or user is None:
            expired = bool(self._cookie_token())
            return refuse(401, "session_expired" if expired else "login_required", "srv.http.sessionExpired" if expired else "srv.http.loginRequired")
        csrf = headers.get("X-Skillsync-CSRF") or ""
        if not hmac.compare_digest(csrf.encode("utf-8", "replace"), session.csrf.encode("ascii")):
            return refuse(403, "consent_refused", "srv.http.consentRefused", user)
        app.sessions.touch(session)   # a write with a valid CSRF token is the activity that keeps an approver session alive
        problem = self._role_problem(session, user, roles)
        if problem is not None:
            return refuse(*problem, user)
        digest = hashlib.sha256(session.token.encode("utf-8")).hexdigest()[:8]
        role = proto_engine.APPROVER if roles is None else proto_engine.primary_role(user)
        who = {"by": proto_engine.account_of(user), "role": role, "session": digest}
        if dashboard_sessions.is_identity_session(session):
            who["identity"] = session.source   # how the identity was proven (`owner`): the field `identity` of `approvals.jsonl`
        return {"session": session, "user": user, "roles": roles, "held": frozenset(app.effective_roles(user, session)), "who": who}

    def _role_problem(self, session, user, roles: tuple | None = None) -> tuple[int, str, str] | None:
        """`(status, code, text key)` when the account of the session may not consent now (role, password to change, consents off), else None.
        `roles` as in `_consent_gate`."""
        if roles is None:
            if proto_engine.APPROVER not in self.app.effective_roles(user, session):
                return 403, "forbidden_role", "srv.http.forbiddenRole"
        elif roles and not set(roles) & set(self.app.effective_roles(user, session)):
            return 403, "forbidden_role", "srv.http.protoForbiddenRole"
        if user["mustChange"]:
            return 403, "password_change_required", "srv.http.passwordChangeRequired"
        if not self.board.approvals:
            return 403, "approvals_disabled", "srv.http.approvalsOff"
        return None

    def _consent_recheck(self, gate: dict) -> tuple[int, str, str] | None:
        """The checks of the gate that can change while the body is read or a lock is waited for, made again right before a write: the context, THE SAME
        session (a logout, a password change, an expiry end it), the effective role, the password to change."""
        if not self._consent_context_ok():
            return 403, "consent_context", "srv.http.consentContext"
        session, user = self._session()
        if session is not gate["session"] or user is None:
            return 401, "session_expired", "srv.http.sessionExpired"
        if gate["roles"] is not None and frozenset(self.app.effective_roles(user, session)) != gate["held"]:   # the engine decides on the roles of the gate
            return 403, "forbidden_role", "srv.http.protoForbiddenRole"
        return self._role_problem(session, user, gate["roles"])

    def _consent_audit_written(self, gate: dict, route: str, tab_id: str, details: dict) -> bool:
        """The `consent_intent` line of `run/audit.jsonl`, written BEFORE the consent itself: False when it cannot be written (then no consent is
        written). The `consent` line follows only after a write that happened (`_consent_audit_done`)."""
        app = self.app
        record = {"at": proto_engine.format_at(proto_engine.clock_ms(app.clock)), "event": "consent_intent",
                  **self._consent_fields(gate, route, tab_id, details)}
        try:
            if app.ensure_audit() is not None:
                return False
            proto_engine.link_audit_append(app.audit_dir, record, app.config.lock_timeout)
        except Exception as error:  # noqa: BLE001 - fail closed whatever went wrong with the audit
            log(f"consent audit not written ({type(error).__name__}): consent rejected")
            return False
        return True

    def _consent_fields(self, gate: dict, route: str, tab_id: str, details: dict) -> dict:
        fields = {"account": gate["who"]["by"], "source": self._source(), "route": route, "tab": tab_id, "session": gate["who"]["session"]}
        fields.update({key: str(value)[:300] for key, value in details.items() if value})
        if getattr(gate["session"], "fingerprint", None):
            fields["fingerprint"] = gate["session"].fingerprint[:12]   # which certificate consented (the member is `account`)
        return fields

    def _consent_audit_done(self, gate: dict, route: str, tab_id: str, intents: list, code: int, data: dict) -> None:
        """The `consent` lines of the writes that happened: every announced one of an answer 200 (none for a consent that was there
        `already`); of a refusal that wrote a part, the prototypes it names as `accepted` (a whole project) and the first announced write when it
        reports a `recovery`. A line that cannot be written is counted and logged (`audit_event`): the write is done and is not undone; its
        `consent_intent` line stays."""
        if code == 200:
            done = [] if data.get("already") else intents
        else:
            done = [item for index, item in enumerate(intents)
                    if item.get("path") in (data.get("accepted") or []) or (index == 0 and data.get("recovery"))]
        for details in done:
            self.app.audit_event("consent", **self._consent_fields(gate, route, tab_id, details))

    def _read_consent_body(self, length: int) -> bytes | None:
        """The body of a consent with ONE time limit for the whole of it (`BODY_DEADLINE_S`; a client that sends a byte at a time does not extend it);
        None when it did not arrive in time."""
        deadline = time.monotonic() + BODY_DEADLINE_S
        data = bytearray()
        previous = self.connection.gettimeout()
        try:
            while len(data) < length:
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self.connection.settimeout(left)
                chunk = self.rfile.read1(length - len(data))
                if not chunk:
                    break
                data.extend(chunk)
        except (socket.timeout, TimeoutError):
            return None
        finally:
            self.connection.settimeout(previous)
        return bytes(data)

    def do_POST(self) -> None:  # noqa: N802
        if self._local_only_refused() or self._host_refused() or self._worker_refused():
            return None
        route = urlparse(self.path).path
        if self._serve_identity(route) or self._serve_session(route) or self._delegate_prototype(route):
            return None
        gate = None
        seen = {"tab": None}   # the tab of the request, for the audit of a refusal after the gate

        def answer(code: int, data: dict):
            """Every answer after the gate: a refusal is audited with its code, route and tab."""
            if code != 200:
                self._consent_audit("consent_refused", gate["user"], code=str(data.get("code") or "")[:40], http=code, route=route, tab=seen["tab"])
            return self._json(code, data)

        def refusal(code: int, name: str, key: str):
            return answer(code, {"error": i18n.t(lang, key), "code": name})

        try:
            lang = self.board.lang()
            action = prototype_action(route)
            if route not in ("/api/approve", "/api/feedback-approve", "/api/plan-status") and action is None:
                return self._json(404, {"error": i18n.t(lang, "srv.http.noPage")})
            gate = self._consent_gate(route, lang, None if action is None else PROTOTYPE_ACTION_ROLES[action[1]])
            if gate is None:
                return None
            who = gate["who"]
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= (MAX_BODY if action is None else proto_engine.MAX_BODY):   # `versions` of a whole project is longer than a consent
                self.close_connection = True
                return refusal(400, "badLength", "srv.http.badLength")
            raw = self._read_consent_body(length)
            if raw is None:
                self.close_connection = True
                return refusal(408, "body_timeout", "srv.http.bodyTimeout")
            if len(raw) < length:   # the connection ended before the announced body: never decided on a part of a request
                self.close_connection = True
                return refusal(400, "badLength", "srv.http.badLength")
            body = proto_engine.strict_json_loads(raw.decode("utf-8"))   # no NaN or Infinity
            if not isinstance(body, dict):
                return refusal(400, "badRequest", "srv.http.badRequest")
            if "tab" not in body and len(self.tabs.ids()) > 1:   # with several tabs the consent names its tab: never the default one by silence
                return refusal(400, "badRequest", "srv.http.badRequest")
            tab_id = body.get("tab", self.tabs.default_id)   # the tab is chosen by the body (the ids are public); the right to consent is the session
            if not isinstance(tab_id, str):
                return refusal(400, "badRequest", "srv.http.badRequest")
            seen["tab"] = tab_id[:40]
            verdict, board = self.tabs.lookup(tab_id)
            if verdict == "gone":
                reason = self.tabs.gone_reason(tab_id)
                key = "srv.http.tabGoneInactive" if reason == "inactive" else "srv.http.tabGoneLimit" if reason == "limit" else "srv.http.tabGone"
                return answer(410, {"error": i18n.t(lang, key, limit=dashboard_worktrees.MAX_VISIBLE), "code": "tabGone", "reason": reason})
            if board is None:
                return refusal(404, "unknownTab", "srv.http.unknownTab")
            refused: list[tuple] = []   # the refusal of the session found right before the write (it replaces the answer of the write)

            def still_allowed() -> bool:
                problem = self._consent_recheck(gate)
                if problem is not None:
                    refused.append(problem)
                return problem is None

            def guard() -> bool:   # under the consent lock, before the write: the session as it is NOW, then the tab
                return still_allowed() and self.tabs.board(tab_id) is board and self.tabs.revalidate_for_write(tab_id)

            intents: list[dict] = []   # what was announced to the audit, for the `consent` lines after the write

            def intent(details: dict) -> bool:   # right before the write: the audit line (fail closed), then the session once more
                if not self._consent_audit_written(gate, route, tab_id, details):
                    return False
                intents.append(dict(details))
                return still_allowed()

            via = self._via() if self.role in (ports.ROLE_APPROVE, ports.ROLE_PAGE) else None
            if action is not None:
                code, data = prototype_action_request(self.app, board, *action, body, gate, guard, intent, lang)
            elif route == "/api/plan-status":
                code, data = plan_status_request(board, tab_id, body, guard, via, lang, intent=intent, who=who)
            elif route == "/api/feedback-approve":
                draft, sha = body.get("draft"), body.get("sha")
                if not (isinstance(draft, str) and FEEDBACK_DRAFT_RE.fullmatch(draft) and isinstance(sha, str) and FEEDBACK_SHA_RE.fullmatch(sha)):
                    return refusal(400, "badRequest", "srv.http.badRequest")
                code, data = board.feedback_approve(draft, sha, via, guard=guard, tab=tab_id, session_root=self.tabs.main_root(), who=who, intent=intent)
            else:
                shown = None
                if body.get("kind") in ("cp", "ready"):   # the consent is for the branch, the target, the base and the delivery mode the page showed
                    shown = {key: body.get(key) for key in ("branch", "target", "mode", "base")}
                    if not all(key in body and (body[key] is None or isinstance(body[key], str)) for key in shown):
                        return refusal(400, "badRequest", "srv.http.badRequest")
                code, data = board.approve(body.get("kind"), body.get("path"), body.get("sha"), body.get("plan"), via,
                                           body.get("planState"), guard=guard, worktree=self.tabs.worktree_name(tab_id), who=who, intent=intent,
                                           shown=shown)
                if code == 200 and via and not ports.is_loopback_bind(str(via.get("peer", ""))):
                    log(f"consent from the network: {via['peer']} (port {via['port']}, Host {via['host']})")
            self._consent_audit_done(gate, route, tab_id, intents, code, data)
            if refused and code != 200:
                status, name, key = refused[0]
                partial = {item: data[item] for item in ("accepted", "pending", "recovery") if item in data}   # what was written already
                return answer(status, {"error": i18n.t(lang, key), "code": name, **partial})
            return answer(code, data)
        except (BrokenPipeError, ConnectionResetError):
            return None
        except (ValueError, UnicodeDecodeError, RecursionError):
            data = {"error": i18n.t(self.board.lang(), "srv.http.badRequest")}
            return self._json(400, data) if gate is None else answer(400, {**data, "code": "badRequest"})
        except Exception as exc:
            log(f"error {route}: {exc!r}")
            data = {"error": i18n.t(self.board.lang(), "srv.http.serverError")}
            return self._json(500, data) if gate is None else answer(500, {**data, "code": "serverError"})

    def _via(self) -> dict:
        """Where a consent came from, for `approvals.jsonl`: this socket's port, the Host asked for, and the peer address of the
        connection itself (never a header: `X-Forwarded-For` cannot change it)."""
        return {"port": self.own_port, "host": request_host(self.headers.get("Host"))[:80], "peer": str(self.client_address[0])[:64]}

    def _asset(self, name: str) -> None:
        """Only allowlisted names found in the skill's `assets/` of the active layers (no paths, no traversal)."""
        path = self.board.assets.get(name) if ASSET_NAME_RE.fullmatch(name) else None
        if path is None or path.is_symlink() or not path.is_file():
            return self._json(404, {"error": i18n.t(self.board.lang(), "srv.http.noAsset")})
        with open(path, "rb") as fh:
            body = fh.read(MAX_ASSET_BYTES)
        if name == "index.html":
            body = self._with_frame_notice(page_with_language(body, self.board.lang()))
        self._send(200, body, ASSET_TYPES[path.suffix])

    def _events(self, board: Board) -> None:
        owner = board.sse_owner   # the limits are the server's, whichever tab the stream is of
        with owner.cond:
            limit = SSE_ROLE_LIMITS.get(self.role)
            if owner.sse_clients >= MAX_SSE_CLIENTS or (limit is not None and owner.sse_by_role.get(self.role, 0) >= limit):
                return self._json(503, {"error": i18n.t(board.lang(), "srv.http.tooManyBrowsers")})
            owner.sse_clients += 1
            board.sse_local += 1
            if limit is not None:
                owner.sse_by_role[self.role] = owner.sse_by_role.get(self.role, 0) + 1
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self._common_headers()
            self.end_headers()
            seen = board.version
            self._sse("hello", {"version": seen, "heartbeat": board.heartbeat}, retry=3000)
            while not board.stop.is_set():
                with board.cond:
                    board.cond.wait_for(lambda: board.version != seen or board.stop.is_set(), timeout=board.heartbeat)
                    current = board.version
                if board.stop.is_set():
                    break
                if current != seen:
                    seen = current
                    self._sse("change", {"version": current})
                else:
                    self._sse("ping", {"version": current, "t": int(time.time())})
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            pass
        finally:
            with owner.cond:
                owner.sse_clients -= 1
                board.sse_local -= 1
                if self.role in SSE_ROLE_LIMITS:
                    owner.sse_by_role[self.role] = owner.sse_by_role.get(self.role, 0) - 1
            self.close_connection = True

    def _sse(self, event: str, data: dict, retry: int | None = None) -> None:
        payload = ""
        if retry:
            payload += f"retry: {retry}\n"
        payload += f"event: {event}\ndata: {json.dumps(data)}\n\n"
        self.wfile.write(payload.encode("utf-8"))
        self.wfile.flush()


def _version_tuple(version: str) -> tuple[int, ...]:
    parts = []
    for piece in str(version).split(".")[:2]:
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def exclusive_option():
    """`SO_EXCLUSIVEADDRUSE` on Windows, None elsewhere."""
    return getattr(socket, "SO_EXCLUSIVEADDRUSE", None) if os.name == "nt" else None


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"
    # Listen backlog: the default of 5 resets bursts of parallel clients (the same value as the prototype server).
    request_queue_size = 128

    def __init__(self, address, handler, exclusive: bool = False, proto_app=None):
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        self.exclusive = exclusive
        self.proto_app = proto_app   # the `PrototypeApp` shared by the sockets of this project (accounts, sessions, limits); None = no session routes
        self.app = proto_app   # the name the prototype engine looks for (`--single-origin` hands it requests of this server)
        proto_engine.retry_listen(lambda: ThreadingHTTPServer.__init__(self, address, handler))

    def server_activate(self):
        proto_engine.activate_listening(super().server_activate)

    def server_bind(self):
        # Windows lets a second process bind 127.0.0.1:<port> although 0.0.0.0:<port> is taken (the narrower address wins) and then receive
        # the connections of this machine: the two-port sockets ask for the address exclusively. Other systems: nothing (SO_REUSEADDR as before).
        option = exclusive_option() if self.exclusive else None
        if option is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, option, 1)
        proto_engine.listen_on_both_protocols(self.socket, self.server_address)
        # Skip `socket.getfqdn` of HTTPServer.server_bind (slow DNS on some hosts).
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port

    def handle_error(self, request, client_address):
        log_request_error(client_address)


def port_problem(port: int) -> str | None:
    if port in FORBIDDEN_PORTS or not PORT_MIN <= port <= PORT_MAX:
        return f"Port {port} is outside the allowed range {PORT_MIN}–{PORT_MAX} (forbidden: 4444–4448, 9222, 9333)."
    return None


def validate_port(port: int) -> None:
    problem = port_problem(port)
    if problem:
        raise SystemExit(problem)


class ReadHandler(Handler):
    """The read socket: GET/HEAD as the page needs them, and NO other route. Every other method (POST, PUT, DELETE, PATCH, OPTIONS) is a
    plain 404 before any other logic (also before the `Host` check), whatever the headers or the token."""
    role = ports.ROLE_READ

    def _no_route(self) -> None:
        self._json(404, {"error": i18n.t(self.board.lang(), "srv.http.noPage")})

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = do_CONNECT = _no_route  # noqa: N815

    def send_error(self, code, message=None, explain=None):   # any other method (unknown verbs) is the same plain 404 as a write route
        if code == 501:
            self._json(404, {"error": i18n.t(self.board.lang(), "srv.http.noPage")})
            return
        super().send_error(code, message, explain)


def make_server(board_or_registry: "Board | TabRegistry", host: str, port: int, verbose: bool = False, role: str = ports.ROLE_BOTH,
                allow_proxy_headers: bool = False, peer_port: int | None = None, proto_app=None, exclusive: bool | None = None,
                handler_base: type | None = None, server_class: type | None = None) -> Server:
    """A server over one `Board` (wrapped in a registry of one tab, shared by every socket made for that board) or over a `TabRegistry`.
    `exclusive` (Windows: `SO_EXCLUSIVEADDRUSE`): by default every socket but the one of the single-port mode; True on a machine with the
    owner identity (`identity_wanted`), also in the single-port mode. `handler_base` / `server_class`: the classes of the TLS listener (`tls.py`)."""
    validate_port(port)
    if isinstance(board_or_registry, TabRegistry):
        registry = board_or_registry
    elif isinstance(board_or_registry, Board):
        if board_or_registry._tabs is None:
            board_or_registry._tabs = TabRegistry(board_or_registry)
        registry = board_or_registry._tabs
    else:   # a stand-in that only has to be bound to a socket (no request is served from it)
        registry = None
    board = registry.board(registry.default_id) if registry is not None else board_or_registry
    handler = type("BoundHandler", (handler_base or (ReadHandler if role == ports.ROLE_READ else Handler),), {"board": board, "tabs": registry, "verbose": verbose, "role": role, "own_port": port,
                                                "allow_proxy_headers": allow_proxy_headers, "peer_port": peer_port})
    server = (server_class or Server)((host, port), handler, exclusive=role != ports.ROLE_BOTH if exclusive is None else exclusive, proto_app=proto_app)
    server.log_requests = verbose   # the request log of the engine, when it answers on this socket (`--single-origin`)
    return server


def open_loopback_companion(server: "Server", port: int, make) -> "Server | None":
    """The second socket of a page socket whose address has no local sign-in (`ports.loopback_companion`): `make(address)` on 127.0.0.1 and the
    same port, None when the socket needs none. Raises OSError when somebody else holds that port."""
    local = ports.loopback_companion(server.server_address[0])
    if local is None:
        return None
    if ports.port_taken(local, port):
        raise oserrors.own_error(errno.EADDRINUSE, f"Address already in use: {local}:{port}, loopback socket beside {server.server_address[0]}")
    try:
        return make(local)
    except OSError as error:
        raise oserrors.own_error(error.errno, f"{oserrors.describe(error)}: {local}:{port}, loopback socket beside {server.server_address[0]}") from error


# --------------------------------------------------------------------------- the owner identity: [::1] (CORE-NOPASS A2b)

def identity_wanted(args) -> bool:
    """Is the owner identity on for this start: on this machine (`identity.IdentityStore.active`: a pairing, or the marker of the first
    `identity pair`) and possible for this server (never with `--single-origin` or `--trust-proxy`, where no identity route exists)? Only
    then does the server take [::1] (and, on Windows, every socket exclusively); otherwise it starts exactly as before. Never raises."""
    if getattr(args, "single_origin", False) or getattr(args, "trust_proxy", False):
        return False
    try:
        from . import identity   # lazy: a machine without the identity never needs it
        return identity.default_store().active()
    except (RuntimeError, OSError, ValueError):   # `SKILLSYNC_FORBID_REAL_CONFIG` without `SKILLSYNC_CONFIG`
        return False


IPV6_LOOPBACK = "::1"


def hold_ipv6_loopback(listeners) -> tuple[list, str | None]:
    """`listeners`: `[(port, binds, make)]`, the addresses this process listens on at `port` and `make(address)`, a bound server of that
    port (not serving yet). For every port that no own socket covers on [::1] (one bound to `::` takes both protocols, one to `::1`), a
    socket on [::1], exclusive on Windows. `(servers, None)`, or `([], reason)` when one of them cannot be had (another program holds [::1]
    at that port, or there is no IPv6 loopback): then none is kept, and the server gives no identity session."""
    made = []
    for port, binds, make in listeners:
        if any(bind in ("::", IPV6_LOOPBACK) for bind in binds):
            continue
        try:
            if ports.port_taken(IPV6_LOOPBACK, port):
                raise oserrors.own_error(errno.EADDRINUSE, "Address already in use")
            made.append(make(IPV6_LOOPBACK))
        except OSError as error:
            for server in made:
                server.server_close()
            return [], f"[::1]:{port} ({oserrors.describe(error)})"
    return made, None


def _proto_ipv6(server, address: str):
    """The origin of the prototypes on [::1] beside `server` (the same port, `Host` list and log); `_identity_start` chains it as the last
    companion of `server` (it then starts and stops with it)."""
    listener = PrototypeOriginServer((address, server.port), ProtoOriginHandler, server.app, origin_kind="proto")
    listener.host_refusal, listener.log_requests = server.host_refusal, server.log_requests
    listener.beside = server
    return listener


def _proto_listener(server):
    """`(port, binds, make)` of the origin of the prototypes for `hold_ipv6_loopback`."""
    binds, item = [], server
    while item is not None:
        binds.append(item.server_address[0])
        item = item.companion
    return server.port, binds, lambda address: _proto_ipv6(server, address)


def _identity_start(proto_app, wanted: bool, listeners, lang: str) -> list:
    """After the bind of every socket: take [::1] where the owner identity is on; sets `proto_app.identity_ipv6` (True = identity sessions
    may be made) and returns the page sockets made on [::1] (the one of the prototypes is chained to its server)."""
    if not wanted or proto_app is None:
        return []
    made, problem = hold_ipv6_loopback(listeners)
    proto_app.identity_ipv6 = problem is None
    if problem is not None:
        log("WARNING: " + i18n.t(lang, "srv.serve.identityIpv6", where=problem))
    for listener in made:
        if isinstance(listener, PrototypeOriginServer):
            last = listener.beside
            while last.companion is not None:
                last = last.companion
            last.companion = listener
    return [server for server in made if isinstance(server, Server)]


def _identity_state(proto_app, wanted: bool):
    """`identity_ipv6` of the state file: None (the identity is off for this start), else whether the server holds [::1]."""
    return bool(getattr(proto_app, "identity_ipv6", False)) if wanted and proto_app is not None else None


def _canonical(proto_app, wanted: bool) -> bool:
    """The start prints `http://skillsync.localhost:<port>/`: a browser is paired and this server holds [::1]."""
    return bool(wanted and getattr(proto_app, "identity_ipv6", False) and dashboard_token.owner_paired())


def _log_identity_mode(args, proto_app, wanted: bool, binds, lang: str) -> None:
    """The line of a start that says which identity mode is active and what weakens it (`identity.mode_notes`); nothing on a machine
    without the owner identity. `binds`: the addresses of the sockets that carry the session routes."""
    try:
        from . import identity   # lazy, like `identity_wanted`
        notes = identity.mode_notes(identity.default_store(), single_origin=bool(getattr(args, "single_origin", False)),
                                    trust_proxy=bool(getattr(args, "trust_proxy", False)),
                                    held=not wanted or getattr(proto_app, "identity_ipv6", False) is True,
                                    network=any(not ports.is_loopback_bind(bind) for bind in binds))
    except (RuntimeError, OSError, ValueError):   # `SKILLSYNC_FORBID_REAL_CONFIG` without `SKILLSYNC_CONFIG`
        return
    for level, key, params in notes:
        log(("WARNING: " if level == "warning" else "") + i18n.t(lang, key, **params))


def _start_listeners(servers, name: str) -> None:
    for server in servers:
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.5}, name=name, daemon=True).start()


# --------------------------------------------------------------------------- CLI

def _stop_on_sigterm(_signum, _frame):
    raise KeyboardInterrupt


def _install_stop_handlers(cleanup_done=None, previous=None):
    """The stop signals of the foreground server, main thread only: `SIGTERM` as before, and on Windows also CTRL_BREAK (`SIGBREAK`, see
    `stopsignal`) and, when `cleanup_done` (a `threading.Event`) is given, the closing of the console window; Linux and macOS register nothing else.
    The handlers that were replaced are added to `previous` (a list of `(signal number, handler)`), for `_restore_stop_handlers`.
    Returns the registration of the console handler (or None); the server ends with `stopsignal.cleanup_finished(registration, cleanup_done)`."""
    previous = [] if previous is None else previous
    if threading.current_thread() is threading.main_thread():
        previous.append((signal.SIGTERM, signal.signal(signal.SIGTERM, _stop_on_sigterm)))
    replaced_break = stopsignal.install_sigbreak()
    if replaced_break is not None and hasattr(signal, 'SIGBREAK'):   # only Windows has the number
        previous.append((signal.SIGBREAK, replaced_break[0]))
    return stopsignal.install_console_close(cleanup_done) if cleanup_done is not None else None


def _restore_stop_handlers(previous) -> None:
    """Give the stop signals back after the server: a process that goes on must not keep the server's handlers."""
    for number, handler in previous:
        signal.signal(number, handler if handler is not None else signal.SIG_DFL)   # None = a handler set outside Python


def _tab_prototype_port(path) -> int | None:
    """`prototype.port` of the manifest of the directory `path` (a tab of a project server), None when it has none or cannot be read: such a tab
    has no prototype to probe."""
    try:
        manifest = read_project(path)[1]
        from ..prototype import resolve_prototype_settings  # lazy: the prototype module is large
        settings = resolve_prototype_settings((manifest or {}).get("prototype"), path)
    except (OSError, ValueError, TypeError, yaml.YAMLError):
        return None
    return None if any(error.startswith("prototype.port") for error in settings["errors"]) else settings["port"]


def build_proto_app(root: Path, manifest: dict, board: "Board", args):
    """The `PrototypeApp` of the page origin: accounts from `.skillsync/prototype/users.json` of the project, `origin_kind='page'` (the only
    origin where a session carries `approver`) and the options of the serve command (`--allow-plain-login`, `--local-only`,
    `--trust-proxy` with `--proxy-address`, `--secure-cookies`, `--public-url`, `--prototype-url`; an option the command does not have counts
    as off). One app for every socket of the server. Its sessions last (`dashboard_sessions`: on disk beside the users file, no expiry, one
    identifier per project); with `--single-origin` they are the in-memory sessions of the engine. A missing users file or prototype directory is no error here (anonymous read works
    without accounts); a refused configuration (no list of proxies for `--trust-proxy`, a damaged or duplicated users file) raises `ValueError`."""
    from .. import prototype as proto_cli   # the command module imports this one lazily; here too, at the moment of use
    repo = Path(root).resolve()
    single = bool(getattr(args, "single_origin", False))
    if single:
        refuse_single_origin_flags(args, "en")   # a refusal is the BLOCKED reason of the JSON: English
    try:
        settings = proto_cli._settings(repo, manifest)
    except proto_cli.PrototypeError as error:
        raise ValueError(str(error)) from error
    users = proto_cli.users_file_path(repo, None)
    # the lasting sessions (not with `--single-origin`: there the sessions and their limits stay those of the engine, in memory): one store
    # and one identifier per project, so one sign-in works on every server and port of the status page of this project
    session_files = None if single else proto_engine.SessionFiles(proto_engine.session_files_dir(users))
    language_kw = {} if board.lang() == i18n.DEFAULT_LANGUAGE else {"language": board.lang()}
    # with `--single-origin` there is no second origin: the app is the prototype origin (no `approver` rights, no handover) on the page socket
    config = proto_engine.ServerConfig(
        settings["root"], users, secure_cookies=getattr(args, "secure_cookies", False), trust_proxy=getattr(args, "trust_proxy", False),
        allow_plain_login=getattr(args, "allow_plain_login", False), local_only=getattr(args, "local_only", False),
        trusted_proxies=proto_engine.split_roles(getattr(args, "proxy_address", None)), origin_kind="proto" if single else "page",
        page_url=None if single else getattr(args, "public_url", None), prototype_url=None if single else getattr(args, "prototype_url", None),
        login_to_view=False, source_writes=False, recover=False, language=board.lang(), log=_MaskedStderr(), runtime_dir=proto_engine.link_run_dir_of(repo),
        redact_anonymous=True,   # the reading is open to the network: a request without a session gets pseudonyms and a white list of fields
        chat_offers=repo / proto_cli.CHAT_OFFERS_DIR,   # the page of a prototype shows its chat acceptance offer to a session (never to an anonymous reader)
        server_id=None if session_files is None else dashboard_sessions.project_server_id(session_files.directory),
        gallery=lambda: proto_cli.gallery_html(settings["root"], repo, clock=config.clock, public=True, **language_kw))
    public = proto_engine._clean_origin(getattr(args, "public_url", None))
    for flag, given, cleaned in (("--public-url", getattr(args, "public_url", None), public),
                                 ("--prototype-url", getattr(args, "prototype_url", None), public if single else config.prototype_url)):
        if given is not None and cleaned is None:   # the engine would silently ignore it
            raise ValueError(f"{flag}: give the origin only, e.g. https://name:port (no path, query or credentials).")
    proto_engine.set_language("en")   # the errors are the BLOCKED reason of the JSON: English whatever the language of the page
    try:
        errors, _warnings = proto_engine.startup_checks(config)
        absent = {proto_engine.tr("proto.srv.start.rootMissing", path=config.root), proto_engine.tr("proto.srv.start.usersMissing", path=config.users)}
        errors = [text for text in errors if text not in absent]
        approver_here = proto_engine.tr("proto.srv.start.approverElsewhere") in _warnings   # only an app that is the prototype origin
    finally:
        proto_engine.set_language(config.language)
    if errors:
        raise ValueError("; ".join(errors))
    if config.allow_plain_login:
        log("WARNING: " + proto_engine.tr("proto.srv.warn.plainLogin"))
    app = proto_engine.PrototypeApp(config)
    if session_files is not None:
        app.sessions = dashboard_sessions.PersistentSessionStore(session_files, app.server_id, clock=config.clock, log=log)
        app.sessions.sweep(app.users)
    app.public_url = public
    app.single_origin = single   # the engine then records and undoes no acceptance (`PrototypeApp.refuse_single_origin`)
    if single:
        log(i18n.t(board.lang(), "srv.serve.singleOrigin"))
        if approver_here:
            log("WARNING: " + proto_engine.tr("proto.srv.start.approverElsewhere", language=board.lang()))
    app.allow_remote_approvals = bool(getattr(args, "allow_remote_approvals", False))   # consents from a remote peer without TLS: off unless asked for
    if app.allow_remote_approvals:
        log("WARNING: --allow-remote-approvals: consents from a remote peer without TLS; an approver session is created only locally or through TLS, so this rarely makes sense; use it on a trusted network.")
    return app


def refuse_single_origin_flags(args, lang: str) -> None:
    """The flags that make no sense on one origin: BLOCKED (`ValueError`) with their names."""
    given = [flag for flag, dest in (("--allow-remote-approvals", "allow_remote_approvals"), ("--prototype-port", "prototype_port"),
                                     ("--prototype-url", "prototype_url"), ("--read-port", "read_port"), ("--approve-port", "approve_port"))
             if getattr(args, dest, None) not in (None, False)]
    if given:
        raise ValueError(i18n.t(lang, "srv.serve.singleOriginFlags", flags=", ".join(given)))


class ProtoOriginHandler(proto_engine.PrototypeRequestHandler):
    """The handler of the origin of the prototypes of the status page: the one of the engine, plus the sessions of the owner identity handed
    over from the page (CORE-NOPASS A2b). Such a session (`dashboard_sessions`, a child of the identity session of the page) has the
    narrowed roles of every handed-over session (no `approver`, no `developer`: `PrototypeApp.effective_roles`), its own cookie, and is
    honoured only while the server holds [::1], with no `--single-origin` and no trusted proxy, in the context `local` and while its page
    session lives (an `unpair` of any process or the end of the page session ends it). The journals of the prototypes name it `id:owner`."""

    def _identity_child_store(self):
        app = self.app
        if (getattr(app, "identity_ipv6", False) is not True or getattr(app, "single_origin", False)
                or getattr(app.config, "trust_proxy", False) or self._origin_kind() != "proto" or self._context() != "local"):
            return None
        return vars(app).get("identity_sessions")

    def _identity_child(self):
        store = self._identity_child_store()
        if store is None:
            return None
        values = []
        for line in self.headers.get_all("Cookie") or []:
            for part in line.split(";"):
                key, sep, value = part.strip().partition("=")
                if sep and key == store.child_cookie_name:
                    values.append(value.strip().strip('"'))
        session = store.lookup(values[0], kind="proto") if len(values) == 1 else None
        return (session, self.app.restrict_user(session, dashboard_sessions.identity_user())) if session is not None else None

    def _session(self):
        session, user = super()._session()
        if session is not None and user is not None:
            return session, user
        found = self._identity_child()
        return found if found is not None else (session, user)

    def _cookie(self, token, expire=False, session=None):
        store = vars(self.app).get("identity_sessions")
        if dashboard_sessions.is_identity_session(session) and store is not None:
            value, age = ("", 0) if expire else (session.token, store.max_age(session))
            return f"{store.child_cookie_name}={value}; HttpOnly; SameSite=Strict; Path=/; Max-Age={age}"
        return super()._cookie(token, expire, session)

    def _handoff_session(self, entry):
        parent = entry["session"]
        if not dashboard_sessions.is_identity_session(parent):
            return super()._handoff_session(entry)
        store = self._identity_child_store()
        if store is None:
            return None
        try:
            child = store.create_child(parent)
        except PrototypeServerError:
            return None
        return (child, dashboard_sessions.identity_user()) if child is not None else None

    def _session_api(self, method, path, session, user):
        if not dashboard_sessions.is_identity_session(session):
            return super()._session_api(method, path, session, user)
        prefix = proto_engine._API_PREFIX
        if path == prefix + "/logout":
            self._require_method(method, ("POST",))
            self._post_checks(session, user, allow_must_change=True, read_body=False, body_seconds=proto_engine.LOGIN_BODY_SECONDS)
            store = vars(self.app).get("identity_sessions")
            try:
                if store is not None:
                    store.drop(session)
            except proto_engine.SessionFilesError as error:
                self.app.log(proto_engine.tr("proto.srv.log.logoutFailed", reason=str(error)))
                raise PrototypeServerError(503, "logout_failed", "the session could not be ended; try again") from None
            self._login = session.login
            self._pa_empty(204, {"Set-Cookie": self._cookie("", expire=True, session=session)})
            return True
        if path == prefix + "/password":
            self._require_method(method, ("POST",))
            self.close_connection = True
            raise PrototypeServerError(403, "password_change_unavailable", "this session has no password: it comes from the pairing of this computer")
        return super()._session_api(method, path, session, user)


class PrototypeOriginServer(proto_engine.PrototypeHTTPServer):
    """The socket of the prototype origin: the server of the engine, bound as exclusively as the sockets of the page (Windows)."""

    companion = None          # the same origin on 127.0.0.1, beside a socket of another address (`open_loopback_companion`)
    companion_thread = None

    def server_bind(self):
        option = exclusive_option()
        if option is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, option, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        log_request_error(client_address)

    def server_close(self):
        """Only the socket: the app (and its login link, which belongs to the page) is shared and closed by the server command."""
        ThreadingHTTPServer.server_close(self)


def prototype_port_candidates(explicit: int | None, base: int, taken) -> list[int]:
    """The ports to try for the prototype origin: the one of `--prototype-port`, else `base` (page port + 2) and the next ones of the allowed
    range, around its end. Never a port of the page, a forbidden one or the consent port of the earlier versions (their addresses and saved
    sign-in links point there); the automatic choice also skips the default port of the page (a browser keeps storage per origin: another
    project's page must not inherit what a prototype left there)."""
    if explicit is not None:
        refused = explicit in taken or explicit in FORBIDDEN_PORTS or explicit == dashboard_token.LEGACY_CONSENT_PORT
        return [] if refused else [explicit]
    first = base if PORT_MIN <= base <= PORT_MAX else PORT_MIN
    return [port for port in [*range(first, PORT_MAX + 1), *range(PORT_MIN, first)]
            if port not in taken and port not in FORBIDDEN_PORTS and port not in (dashboard_token.LEGACY_CONSENT_PORT, ports.DEFAULT_READ_PORT)]


def _check_distinct_origins(public: str | None, flag: str | None, page_ports, port: int, lang: str, extra_pages=()) -> None:
    """The two origins must differ (one origin only with `--single-origin`); a likely cross-site pair is a warning."""
    effective = flag
    if effective is None and public is not None and public.startswith("http://"):
        found = ports.authority(urlparse(public).netloc)
        effective = f"http://{found[0]}:{port}" if found else None
    if effective is None:
        if public is not None:
            log(i18n.t(lang, "srv.serve.prototypeUrlMissing"))
        return
    pages = [public, *extra_pages] + [f"http://{name}:{page}" for page in page_ports for name in ("127.0.0.1", "localhost", "[::1]", proto_engine.IDENTITY_HOST)]
    if ports.origin_key(effective) in {ports.origin_key(item) for item in pages if item}:
        raise ValueError(i18n.t("en", "srv.serve.sameOrigin", origin=effective))   # the BLOCKED reason of the JSON: English
    if public is not None and ports.likely_cross_site(public, effective):
        log(i18n.t(lang, "srv.serve.crossSite", page=public, prototypes=effective))


def open_prototype_origin(app, board: "Board", args, bind: str, base_port: int, page_ports, single_port: bool,
                          ipv6: bool = False, extra_pages=()) -> PrototypeOriginServer:
    """The second socket of the process: the prototype origin over the SAME `PrototypeApp` as the page (bound, not serving yet). `bind` is the
    address of the page, and the prototypes listen on it too (an anonymous reader gets the redacted view of the engine). Sets
    `app.origins` and points the probe of `board` at it. `single_port` (`--port N`): the `Host` rule of that mode (loopback and the listed
    names only). `ipv6` (the owner identity is on, `identity_wanted`): the automatic choice also skips a port whose [::1] another program
    holds (this server could not hold [::1] there, and the whole identity would be off). Raises ValueError (BLOCKED) when no port can be had
    or the origins are not two."""
    lang = board.lang()
    explicit = getattr(args, "prototype_port", None)
    server = None
    candidates = prototype_port_candidates(explicit, base_port + 2, set(page_ports))
    probe_ipv6 = ipv6 and explicit is None and bind not in ("::", IPV6_LOOPBACK)   # a socket on `::` holds [::1] itself
    for port in candidates:
        if ports.port_taken(bind, port) or (probe_ipv6 and ports.port_taken(IPV6_LOOPBACK, port)):
            continue
        try:
            server = PrototypeOriginServer((bind, port), ProtoOriginHandler, app, origin_kind="proto")
        except OSError:
            continue
        try:   # the handover from a page on the loopback needs the prototypes there too, on the same port
            server.companion = open_loopback_companion(server, server.port, lambda address: PrototypeOriginServer(
                (address, server.port), ProtoOriginHandler, app, origin_kind="proto"))
            break
        except OSError:
            server.server_close()
            server = None
    if server is None:
        key = "srv.serve.prototypePortTaken" if explicit is not None else "srv.serve.noPrototypePort"
        wanted = explicit if explicit is not None else base_port + 2
        owner = dashboard_token.port_owner(wanted)
        raise ValueError(i18n.t("en", key, port=wanted, bind=bind) + (" " + i18n.t("en", "srv.serve.portOwner", port=wanted, owner=owner) if owner else ""))   # the BLOCKED reason of the JSON: English
    public, flag = app.public_url, app.config.prototype_url
    try:
        _check_distinct_origins(public, flag, page_ports, server.port, lang, extra_pages)   # `extra_pages`: the https origins of the TLS listener
    except ValueError:
        server.server_close()
        raise
    app.origins = ports.Origins(public, flag, page_ports, server.port)
    # the engine asks the config only WHETHER there are two origins; which ones a request sees is `app.origins`
    app.config.page_url = public or f"http://127.0.0.1:{page_ports[0]}"
    app.config.prototype_url = flag or f"http://127.0.0.1:{server.port}"

    def host_refusal(header: str | None) -> str | None:
        """The list of the prototype origin: loopback and the listed names of the page, the name of `--prototype-url` (without it that of
        `--public-url`); beside `--port` nothing else, otherwise also the IP literals and the own name of this machine (never `*`)."""
        name = request_host(header)
        if name and name != "*":
            if name in board.approve_hosts or name in board.read_hosts or name == _origin_host_of(flag or public):
                return None
            if not single_port and (ports.is_local_ip(name) or name in ports.own_names()):
                return None
        shown = re.sub(r"[^A-Za-z0-9._:-]", "?", name)[:64] or i18n.t(lang, "srv.http.hostNone")
        return i18n.t(lang, "srv.http.hostProto", shown=shown)

    for listener in filter(None, (server, server.companion)):
        listener.host_refusal = host_refusal
        listener.log_requests = bool(getattr(args, "verbose", False))
    board.prototype_port, board.probe_prototype = server.port, True
    board.prototype_host, board._proto = dashboard_token.bind_name(bind), (0.0, False)
    # logged by `_start_prototype_origin`, under the caller's `try`: Ctrl+C during the start lines must stop the server cleanly
    server.start_message = i18n.t(lang, "srv.serve.prototypeOrigin",
                                  url=flag or f"http://{_url_host(dashboard_token.address_host(bind, board.approve_hosts))}:{server.port}/",
                                  bind=bind or "0.0.0.0", port=server.port)
    if server.companion is not None:
        server.start_message += "\n" + i18n.t(lang, "srv.serve.loopbackBeside", local=ports.LOOPBACK_BIND, port=server.port,
                                              url=f"http://{_url_host(bind)}:{server.port}/")
    wanted = base_port + 2
    if explicit is None and server.port != wanted and wanted in candidates:   # page + 2 was taken: say by whom, the address differs from the usual one
        owner = dashboard_token.port_owner(wanted, lang=lang) or i18n.t(lang, "srv.serve.otherProcess")
        server.start_message += "\n" + i18n.t(lang, "srv.serve.prototypePortMoved", wanted=wanted, owner=owner, port=server.port)
    return server


def _url_host(host: str) -> str:
    return f"[{host}]" if ":" in host else host


def _start_prototype_origin(server) -> threading.Thread | None:
    if server is None:
        return None
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.5}, name="serve-prototypes", daemon=True)
    thread.start()
    if server.companion is not None:
        server.companion_thread = _start_prototype_origin(server.companion)
    return thread


def _log_prototype_origin(server) -> None:
    if server is not None:
        log(server.start_message)


def _stop_prototype_origin(server, thread) -> None:
    if server is None:
        return
    if thread is not None:   # `shutdown` of a server that never served would wait for ever
        server.shutdown()
    server.server_close()
    _stop_prototype_origin(server.companion, server.companion_thread)


def _enable_login_link(app, server: "Server | None") -> None:
    """After the bind: the state file and the audit of the sign-ins (`run/audit.jsonl`) for the socket that carries the session routes."""
    if app is None or server is None or app.state_file is not None or not Path(app.config.users).is_file():   # a project without accounts gets no run directory
        return
    address = server.server_address
    app.enable_login_link(types.SimpleNamespace(server_address=address, port=address[1]))
    for warning in app.warnings:
        log(f"WARNING: {warning}")
    app.warnings.clear()


def _prototype_port(args, manifest, root=".") -> int:
    """Port of the prototype server: `--prototype-port`, else `prototype.port` of the manifest, else 5130."""
    flag = getattr(args, "prototype_port", None)
    if flag is not None:
        if isinstance(flag, bool) or not 1024 <= flag <= 65535:
            raise ValueError(f"--prototype-port {flag}: give a port 1024–65535.")
        return flag
    from ..prototype import resolve_prototype_settings  # lazy: the prototype module is large
    settings = resolve_prototype_settings((manifest or {}).get("prototype"), root)
    port_errors = [error for error in settings["errors"] if error.startswith("prototype.port")]
    if port_errors:
        raise ValueError(port_errors[0])
    return settings["port"] or engine.PROTOTYPE_PORT


class PinWatcher:
    """The pins of a project server (CORE-1180 M-3): `run_once` reads `<serverId>-pins/` and turns each valid pin into a tab; the `Observer` of the
    server calls `poll` every `INTERVAL` seconds (no thread of its own). The reader (`dashboard_token.read_pins`) checks the file; here the path gets the full R2 and R3
    check (`dashboard_worktrees.list_entries`, `is_excluded`; a pin skips R1 only), so a pin can only name a real worktree of this project. At the
    limit of 16 tabs a pin evicts the least active tab that is not pinned; with nothing to evict it is refused. A refused pin file is removed."""

    INTERVAL = 0.2

    def __init__(self, registry: "TabRegistry", project, root: Path, manifest: dict | None, stop: threading.Event):
        self.registry = registry
        self.project = project
        self.root = root
        self.manifest = manifest
        self.stop = stop
        self._seen: dict[str, tuple] = {}
        self._stamp: tuple | None = None   # what the last `poll` saw in the directory (names, size, mtime): an unchanged directory is not read again

    def _directory_stamp(self) -> tuple:
        """One `scandir` of the pin directory (the one listing per tick; no file is opened): `((name, size, mtime_ns, inode), ...)`, `()` when there is none."""
        try:
            directory = dashboard_token.pins_dir(self.registry.server_id)
            with os.scandir(directory) as scan:
                return tuple(sorted((item.name, info.st_size, info.st_mtime_ns, info.st_ino) for item in scan for info in (item.stat(follow_symlinks=False),)))
        except (OSError, ValueError):
            return ()

    def poll(self, force: bool = False) -> bool:
        """What the observer calls each tick: `run_once` only when the directory differs from the last look (or `force`: the periodic full pass, which
        also retries a pin that could not be applied); True when the list of the tabs changed."""
        stamp = self._directory_stamp()
        if not force and stamp == self._stamp:
            return False
        self._stamp = stamp
        return self.run_once()

    def _refuse(self, pin: dict, why: str) -> None:
        log(f"WARNING: pin of tab {pin['id']} rejected ({why})")
        try:
            os.unlink(pin["file"])
        except OSError:
            pass

    def _apply_plan(self, board: "Board", plan: str | None) -> None:
        if plan and engine.resolve_doc(board.root, plan) is not None:   # the plan of the tab (`--plan` of the command): only a document of THIS tab
            board.default_plan = plan

    def run_once(self) -> bool:
        """One pass over the pins; True when the list of the tabs changed."""
        changed = False
        for pin in dashboard_token.read_pins(self.registry.server_id, self.project.main_path):
            marker = (pin["at"], pin["plan"], pin["file"])
            if self._seen.get(pin["id"]) == marker and self.registry.pin_file(pin["id"]) == pin["file"]:
                continue
            self._seen[pin["id"]] = marker
            changed = self._accept(pin) or changed
        return changed

    def _accept(self, pin: dict) -> bool:
        registry, tab = self.registry, pin["id"]
        key = dashboard_worktrees.normalize_key(pin["path"])
        entry = next((e for e in dashboard_worktrees.list_entries(self.project) if e.id == tab and dashboard_worktrees.normalize_key(e.path) == key), None)
        if entry is None:
            self._refuse(pin, "it is neither the main directory nor a worktree of this project with a valid back link")
            return False
        if entry.kind != "main":
            try:
                settings = dashboard_token.worktree_settings(self.project, self.root, self.manifest)
            except ValueError as exc:   # fail closed: the exclusion list cannot be read, so nothing is added
                log(f"WARNING: dashboard.worktrees unreadable, pin {tab} rejected: {exc}")
                self._refuse(pin, "dashboard.worktrees.exclude cannot be read")
                return False
            if dashboard_worktrees.is_excluded(entry.path, manifest_exclude=settings["exclude"], main_path=self.project.main_path):
                self._refuse(pin, "the worktree is excluded")
                return False
            entry = dashboard_worktrees.with_attach_activity(entry, settings["mode"])   # the activity `discover` gives at the next refresh
        board = registry.board(tab)
        if board is not None and dashboard_worktrees.normalize_key(board.root) == key:
            registry.pin(tab, pin["file"])   # already a tab: the pin keeps it and may bring a plan
            self._apply_plan(board, pin["plan"])
            return False
        victim = None
        if len(registry.ids()) >= dashboard_worktrees.MAX_VISIBLE:
            victim = registry.evictable()
            if victim is None:
                self._refuse(pin, f"limit of {dashboard_worktrees.MAX_VISIBLE} pinned tabs")
                return False
        try:   # first the new tab; the victim goes only when it stands (a failure leaves the registry as it was)
            board = registry._new_board(entry.path)
            self._apply_plan(board, pin["plan"])
            registry.register(entry, board, notify=victim is None)   # with a victim the listeners hear of the swap once, below
        except (ValueError, OSError) as exc:
            self._refuse(pin, str(exc))
            return False
        registry.pin(tab, pin["file"])
        if victim is not None:
            registry.deregister(victim, notify=False, reason="limit")
            registry._changed()   # the state file is written after the swap (also when the victim was gone already): never 17 tabs in it
        return True


def log_limited(table: dict, key: str, text: str, max_keys: int = 64) -> None:
    """`log(text)` at most once a minute per `key` (`table`: key -> time of its last line, at most `max_keys` keys; the oldest half goes when full)."""
    now = time.monotonic()
    last = table.get(key)
    if last is None or now - last >= 60:
        if len(table) >= max_keys:
            for old in sorted(table, key=table.get)[:max_keys // 2]:
                del table[old]
        table[key] = now
        log(text)


class Observer:
    """The ONE background thread of a server (CORE-1180 M-4): it replaces `Board.watch_loop` per tab and the thread of the pins. Each `tick`:

    - pins: one `scandir` of the pin directory (`PinWatcher.poll`); a changed directory is read and the new tabs appear at once;
    - the list of the project (every `REGISTRY_INTERVAL` seconds, project servers only): `discover` with the exclusion, `inactive_days` and `mode`
      of the MAIN manifest, then `TabRegistry.reconcile` (new worktrees become tabs, a vanished one goes after two refreshes); the pins are read in full then too;
    - the signature of the boards: only of a WATCHED board (a client of its SSE or a request for it in the last `WATCH_GRACE_S` seconds; a server
      nobody looks at computes none, and the next request does it itself, `Board.catch_up`), each at the `poll` of the board; a changed signature is a
      `change` event of that tab. The other tabs have the light summary the refresh keeps (`worktrees[]`: HEAD, last activity).

    No tick starts a process: HEAD and the refs come from `.git` files (`Board.watched_paths` through `git_locations`), the feedback store from `commondir`
    (`Board._feedback_store`), the list from `<commondir>/worktrees`. An error never ends the thread (logged once a minute); the thread ends with `stop`.
    Tests drive it without the thread: `tick(now)` with their own clock values (`run_once` is the same call); `stats` counts what a tick did."""

    REGISTRY_INTERVAL = 2.0
    WATCH_GRACE_S = 30.0
    SLOW_TICK_S = 5.0   # a pass that takes longer than this (the clock of the observer) is logged
    MAX_LOGGED = 64

    def __init__(self, registry: "TabRegistry", stop: threading.Event, *, project=None, root: Path | None = None, manifest: dict | None = None,
                 pins: "PinWatcher | None" = None, clock=time.monotonic):
        self.registry = registry
        registry.set_clock(clock)
        self.stop = stop
        self.project = project
        self.root = root
        self.manifest = manifest
        self.pins = pins
        self.clock = clock
        default = registry.board(registry.default_id)
        poll = default.poll if default is not None else 1.0
        self.interval = PinWatcher.INTERVAL if pins is not None else poll   # the pins are looked at five times a second, a server without them at the pace of its boards
        self.stats = {"ticks": 0, "refreshes": 0, "checks": 0, "errors": 0}
        self._next_refresh = clock() + self.REGISTRY_INTERVAL   # the start has just made the list
        self._logged: dict[str, float] = {}   # key -> time of its last log line (at most `MAX_LOGGED` keys)
        self._thread: threading.Thread | None = None

    # --- the thread
    def start(self) -> "Observer":
        self._thread = threading.Thread(target=self._loop, name="observer", daemon=True)
        self._thread.start()
        return self

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _loop(self) -> None:
        while not self.stop.wait(self.interval):   # `stop` is the stop event of the server (set once, when the server ends)
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001 - the observer must not die
                self._error("observer", exc)

    def _error(self, key: str, exc: BaseException) -> None:
        self.stats["errors"] += 1
        self._log_limited(key, f"observer: {exc!r}")

    def _log_limited(self, key: str, text: str) -> None:
        """A lasting condition is logged once a minute per key, not five times a second; the table of keys stays small (one key per broken board would grow)."""
        log_limited(self._logged, key, text, self.MAX_LOGGED)

    # --- one pass
    def watched(self, board: "Board", now: float) -> bool:
        """Does anybody look at this board: a stream of its SSE or a request in the last `WATCH_GRACE_S` seconds."""
        if board.sse_local > 0:
            return True
        return board.last_request is not None and now - board.last_request < self.WATCH_GRACE_S

    def tick(self, now: float | None = None) -> dict:
        """One pass (see the class); returns `{"tabs": bool, "changed": [roots of the boards whose signature moved]}`. Never raises for a bad tab."""
        began = self.clock()
        now = began if now is None else now
        self.stats["ticks"] += 1
        tabs_changed = False
        due = self.project is not None and now >= self._next_refresh
        if self.pins is not None:
            try:
                tabs_changed = self.pins.poll(force=due) or tabs_changed
            except Exception as exc:  # noqa: BLE001
                self._error("pins", exc)
        if due:
            started = self.clock()
            try:
                tabs_changed = self.refresh() or tabs_changed
            except Exception as exc:  # noqa: BLE001
                self._error("registry", exc)
            # The next refresh is one interval after this one ENDED: a refresh longer than the interval must not make the next pass refresh again at once
            # (the time it took is the distance of the clock before and after, so a test that hands `now` in by hand moves by the same amount).
            self._next_refresh = now + max(0.0, self.clock() - started) + self.REGISTRY_INTERVAL
        changed = []
        for board in self.registry.boards():
            if board.stop.is_set() or now < board.next_check or not self.watched(board, now):
                continue
            board.next_check = now + board.poll
            self.stats["checks"] += 1
            try:
                if board.check_once():
                    changed.append(str(board.root))
            except Exception as exc:  # noqa: BLE001 - one broken tab does not stop the others
                self._error(f"board:{board.root}", exc)
        took = self.clock() - began
        if took > self.SLOW_TICK_S:
            self._log_limited("slow-tick", f"observer: one pass took {took:.1f} s (threshold {self.SLOW_TICK_S:.0f} s)")
        return {"tabs": tabs_changed, "changed": changed}

    run_once = tick

    def refresh(self) -> bool:
        """The list of the project now: `discover` (exclusion, `inactive_days` and `mode` of the main manifest, the pinned tabs kept) and `reconcile`. An unreadable
        `dashboard.worktrees` changes nothing (fail closed for the additions, nothing is dropped for a typo)."""
        if self.project is None:
            return False
        self.stats["refreshes"] += 1
        try:
            settings = dashboard_token.worktree_settings(self.project, self.root, self.manifest)
        except ValueError as exc:
            self._error("settings", exc)
            self.registry.refresh_waiting()   # the flags come from the files of the tabs, not from the settings
            return False
        found = dashboard_worktrees.discover(self.project, pinned=self.registry.pinned_paths(), manifest_exclude=settings["exclude"],
                                             inactive_days=settings["inactive_days"], mode=settings["mode"])
        changed = self.registry.reconcile(found)
        self.registry.resync()   # a state file write that failed earlier is repeated now
        self.registry.refresh_waiting()
        return changed


def _prepare_registry(board: "Board", serve_plan, manifest: dict | None) -> tuple["TabRegistry", Path]:
    """The registry of the server over the `board` of the directory it was started in, and the root the state files are named after. A project server
    (`serve_plan.kind == "project"`) gets a tab for the main checkout and each worktree that passes R2 and R3 and is attached (R1 in the `auto` mode;
    the start directory is pinned); a standalone
    server has the one tab of its directory, as before."""
    project = serve_plan.project if serve_plan.kind == "project" else None
    registry = TabRegistry(board, project=project)
    board._tabs = registry   # `make_server` reuses it: both sockets of the two-port mode share one registry
    state_root = board.root
    if project is None:
        return registry, state_root
    if project.main_path and os.path.isdir(project.main_path):
        state_root = Path(project.main_path)   # one state file name per project, whichever directory started the server
    try:
        settings = dashboard_token.worktree_settings(project, board.root, manifest)
    except ValueError as exc:   # fail closed: without the exclusion list no other directory becomes a tab (the start directory stays)
        log(f"WARNING: dashboard.worktrees unreadable ({exc}); the server starts with the tab of this directory only")
        registry.pin(registry.default_id)
        return registry, state_root
    try:
        found = dashboard_worktrees.discover(project, pinned=[str(board.root)], manifest_exclude=settings["exclude"],
                                             inactive_days=settings["inactive_days"], mode=settings["mode"],
                                             warn=lambda message: log(f"WARNING: {message}"))
        for entry in found.tabs:
            registry.register(entry)
    except Exception as exc:  # noqa: BLE001 - a broken neighbour must not stop the server: it starts with the tabs it has
        log(f"WARNING: tab registry: {exc!r}")
    registry.pin(registry.default_id)
    return registry, state_root


def _start_observer(registry: "TabRegistry", board: "Board", serve_plan, manifest: dict | None) -> "Observer":
    """The one thread of the server: the observer (with the pins and the refresh of the list for a project server)."""
    if serve_plan.kind != "project":
        return Observer(registry, board.stop).start()
    pins = PinWatcher(registry, serve_plan.project, board.root, manifest, board.stop)
    return Observer(registry, board.stop, project=serve_plan.project, root=board.root, manifest=manifest, pins=pins).start()


def _stop_observer(observer: "Observer | None") -> None:
    """The server ends (`board.stop` is set): the observer's thread ends with it; wait for it so no thread outlives the server."""
    if observer is not None:
        observer.join(3.0)
        if observer.alive():
            log("WARNING: the observer did not end within 3 s after the server stopped")


def _state_kwargs(registry: "TabRegistry", serve_plan, proto_server=None) -> dict:
    return {"prototype_port": None if proto_server is None else proto_server.port, "server_id": registry.server_id, "kind": serve_plan.kind, "common_dir": serve_plan.project.common_dir if serve_plan.project else None,
            "tabs": registry.tabs_state(), "terminal": dashboard_token.terminal_info()}


def _tab_url(registry: "TabRegistry", serve_plan, port: int, host: str) -> str:
    """The address the start prints for the default tab: a project server names the tab (`/?tab=<id>`); a standalone one is the plain address."""
    if serve_plan.kind == "project":
        return dashboard_token.tab_address(port, registry.default_id, host)
    return dashboard_token.address(port, host)


def _follow_tabs(registry: "TabRegistry", state_root: Path, written: list[int]) -> None:
    """Keep `tabs[]` of every state file of this server equal to the registry (a pin made a tab)."""
    def refresh() -> None:
        tabs = registry.tabs_state()
        done = True
        for port in list(written):
            done = bool(dashboard_token.refresh_tabs(state_root, port, tabs, pid=os.getpid())) and done
        registry.mark_synced(tabs if done else False)
    registry.add_listener(refresh)
    refresh()


def _announce(serve_plan, registry: "TabRegistry") -> None:
    """Messages of the start (stderr): the notes of the plan, and for a project server where it runs and what closing it does."""
    for key, params in serve_plan.notes:
        log(i18n.t(serve_plan.lang, key, **params))
    if serve_plan.kind == "project":
        log(i18n.t(serve_plan.lang, "srv.serve.startProject", pid=os.getpid(), terminal=dashboard_token._terminal_text(dashboard_token.terminal_info())))


def serve_command(args) -> int:
    """`skillsync dashboard serve`: foreground server (Ctrl+C or SIGTERM stops); BLOCKED (exit 2) when it may not start.
    `--read-port` / `--approve-port`: the two-port mode (`_serve_ports`); otherwise the single-port mode of 1.5.0, unchanged."""
    try:
        language = i18n.server_language(getattr(args, "language", None))   # the flag and the key of the machine, once
    except ValueError as error:   # a bad flag: BLOCKED with a code, the line on stderr English (no language is settled), like `url`/`stop`/`--detach`
        return dashboard_token.blocked_report(args, "invalid_language", "srv.blocked.raw", "en", text=dashboard_token.raw_text(error))
    try:
        settings, lang = None, language.of(None)
        if getattr(args, "port", None) is None or getattr(args, "page_port", None) is not None:
            _root, manifest = read_project(args.path)
            lang = language.of(manifest)
        else:   # `--port N`: the manifest is not needed for the ports, but the language of the human lines is read from it all the same
            try:
                lang = language.of(read_project(args.path)[1])
            except Exception:  # noqa: BLE001 - an unreadable project is reported by the start itself; the language stays the default
                pass
        if getattr(args, "port", None) is None:   # the `dashboard:` setting only matters for the two-port mode
            unknown = dashboard_listen.blocking_unknown_keys(manifest)
            if unknown:
                raise ValueError(unknown)
            settings = dashboard_listen.settings(manifest)
        mode = ports.resolve(args, port_problem, settings, "en")   # the refusals are the BLOCKED reason of the JSON: English
        ignored = dashboard_listen.approve_bind_sources(manifest) if mode is not None and mode["page"] else []
    except (LayerError, TypeError, yaml.YAMLError) as error:
        return emit({"status": "BLOCKED", "reason": " ".join(str(error).split())[:500]})
    except ValueError as error:
        return emit({"status": "BLOCKED", "reason": " ".join(str(error).split())[:500]})
    serve_plan = dashboard_token.plan_serve(args, language=language)   # a running project server of this git project and no flag of settings: add a tab, open no socket
    if serve_plan.mode == "append":
        code = dashboard_token.append_command(args, serve_plan)
        if code is not None:
            return code
        serve_plan = dashboard_token.plan_serve(args, language=language)   # the server stopped between the two looks: decide again (it starts one)
    if serve_plan.legacy:
        first = serve_plan.legacy[0]
        return dashboard_token.blocked_report(args, "legacy_server", "srv.serve.legacy", serve_plan.lang, port=first["port"], pid=first["pid"])
    if mode is not None:
        if ignored:   # not silently: the setting was written for the consents socket, which the default mode does not have
            log(i18n.t(lang, "srv.serve.approveBindIgnored", sources=", ".join(ignored)))
        return _serve_ports(args, mode, serve_plan)
    if getattr(args, "port", None) is None:   # the single-port defaults (the parser leaves them unset to tell the modes apart)
        args.port = DEFAULT_PORT
    if getattr(args, "host", None) is None:   # only "not given": an explicit `--host ''` keeps meaning every interface, as in 1.5.0
        args.host = "127.0.0.1"
    try:
        root, manifest, layerset = load_layer_project(args.path, args.layers)
        problem = port_problem(args.port)
        if problem:
            raise ValueError(problem)
        if args.session_url and not session_url_ok(args.session_url):
            raise ValueError("--session-url: only an https address without credentials.")
        plan = args.plan.replace(os.sep, "/").removeprefix("./") if args.plan else None
        if plan and engine.resolve_doc(root, plan) is None:
            raise ValueError(f"Plan {args.plan} does not exist or lies outside the allowed document directories.")
        for flag, names in (("--approve-host", args.approve_host), ("--read-host", getattr(args, "read_host", None) or ())):
            for name in names:
                if not name.strip() or any(c in name for c in ":[]/") or any(c.isspace() for c in name.strip()):
                    raise ValueError(f"{flag} {name!r}: give the host name only, without a port, brackets, slashes or spaces.")
        assets, descriptions = skill_assets(layerset)
        if "index.html" not in assets:
            raise ValueError(f"No page: no active layer has skills/{SKILL}/assets/index.html "
                             f"(layers: {', '.join(layerset.ids) or 'none'}).")
        single = bool(getattr(args, "single_origin", False))
        board = Board(root, plan, poll=max(0.2, args.poll), approvals=not args.no_approvals and not single,
                      prototype_port=_prototype_port(args, manifest, root),
                      session_url=args.session_url, approve_hosts=tuple(args.approve_host),
                      read_hosts=tuple(getattr(args, "read_host", None) or ()), assets=assets,
                      descriptions=descriptions, manifest=manifest, language=language)
        registry, state_root = _prepare_registry(board, serve_plan, manifest)
        proto_app = build_proto_app(root, manifest, board, args)
        wanted = identity_wanted(args)
        exclusive = True if wanted else None   # the owner identity: every socket exclusive on Windows, also in the single-port mode
        server = make_server(board, args.host, args.port, args.verbose, proto_app=proto_app, exclusive=exclusive)
        proto_server = beside = None
        try:
            beside = open_loopback_companion(server, args.port,
                                             lambda address: make_server(board, address, args.port, args.verbose, proto_app=proto_app,
                                                                         exclusive=exclusive))
        except OSError:
            server.server_close()
            raise
        if single:
            board.prototype_port, board.probe_prototype = server.server_address[1], True
            board.prototype_host = dashboard_token.bind_name(args.host)
        else:
            try:
                proto_server = open_prototype_origin(proto_app, board, args, args.host, args.port, (args.port,), single_port=True, ipv6=wanted)
            except ValueError:
                server.server_close()
                if beside is not None:
                    beside.server_close()
                raise
        registry.claim_prototype_origin(board.prototype_port)
        listeners = [(args.port, [server.server_address[0]] + ([beside.server_address[0]] if beside is not None else []),
                      lambda address: make_server(board, address, args.port, args.verbose, proto_app=proto_app, exclusive=True))]
        holders = _identity_start(proto_app, wanted, listeners + ([_proto_listener(proto_server)] if proto_server is not None else []),
                                  board.lang())
        _enable_login_link(proto_app, beside or server)   # a login link is followed on the loopback
    except OSError as error:
        owner = dashboard_token.port_owner(args.port)
        held = f"; port {args.port} is held by {owner}" if owner else ""
        return emit({"status": "BLOCKED", "reason": f"cannot listen on {args.host}:{args.port} "
                                                    f"({oserrors.describe(error)}){held}"})
    except (LayerError, ValueError, TypeError, yaml.YAMLError) as error:
        return emit({"status": "BLOCKED", "reason": " ".join(str(error).split())[:500]})
    host, port = server.server_address[:2]
    url = f"http://{'[%s]' % host if ':' in host else host}:{port}/"
    cleanup_done, console_close = threading.Event(), None
    replaced: list = []   # the stop signal handlers this server replaced
    written: list[int] = []
    observer = None
    proto_thread = None
    beside_started = holders_started = False
    try:
        # Everything from the SIGTERM handler to `serve_forever` is under the `try` (SIGINT in the start window stops cleanly).
        console_close = _install_stop_handlers(cleanup_done, replaced)
        proto_thread = _start_prototype_origin(proto_server)
        _log_prototype_origin(proto_server)
        _start_listeners(holders, "serve-ipv6")
        holders_started = True
        canonical = _canonical(proto_app, wanted)
        log(f"project {board.root} → {_tab_url(registry, serve_plan, port, proto_engine.IDENTITY_HOST) if canonical else url}  (Ctrl+C stops)")
        if beside is not None:
            threading.Thread(target=beside.serve_forever, kwargs={"poll_interval": 0.5}, name="serve-loopback", daemon=True).start()
            beside_started = True
            log(i18n.t(board.lang(), "srv.serve.loopbackBeside", local=ports.LOOPBACK_BIND, port=port, url=url))
            log(f"  on this machine: {_tab_url(registry, serve_plan, port, ports.LOOPBACK_BIND)}")
        token_host = dashboard_token.bind_name(host)   # where the server really listens (a wildcard bind: loopback): the probe of `dashboard url`
        if board.approvals:
            shown_host = proto_engine.IDENTITY_HOST if canonical else dashboard_token.address_host(host, board.approve_hosts)   # a name the page signs in under
            log(f"consents (buttons on the page): sign in with an account that has the role approver at {_tab_url(registry, serve_plan, port, shown_host)} "
                f"(locally or through TLS; without signing in the page is read only; account: `{approver_account_command(board.root)}`)")
            for name in sorted(board.approve_hosts - LOOPBACK_HOSTS):
                log(f"  remote ({name}, --approve-host): {_tab_url(registry, serve_plan, port, name)}")
        dashboard_token.write_state(state_root, port, board.approvals, token_host, warn=lambda text: log(f"WARNING: {text}"),
                                    hosts=sorted(board.approve_hosts - LOOPBACK_HOSTS), identity_ipv6=_identity_state(proto_app, wanted),
                                    **_state_kwargs(registry, serve_plan, proto_server))
        written.append(port)
        _log_identity_mode(args, proto_app, wanted, [args.host], board.lang())
        _announce(serve_plan, registry)
        if serve_plan.kind == "project":
            dashboard_token.sweep_pins()
            _follow_tabs(registry, state_root, written)
        observer = _start_observer(registry, board, serve_plan, manifest)
        extra = sorted(board.approve_hosts - LOOPBACK_HOSTS)
        readers = sorted(board.read_hosts - board.approve_hosts)
        if extra:
            log(f"additional page hosts (--approve-host): {', '.join(extra)}"
                f"{' (consents off: --no-approvals)' if not board.approvals else ''}")
        if readers:
            log(f"additional page hosts (--read-host): {', '.join(readers)}")
        if (extra or readers) and board.approvals:
            log("consents do not depend on the host name: only a signed-in session with the role approver gives them, locally or through TLS; "
                "--no-approvals gives a page without any consents.")
        if args.host not in ports.LOOPBACK_NAMES:   # an address to bind, never the name of the identity
            if not extra and not readers:
                log(f"WARNING: listening on {args.host}, but the page answers only under localhost (Host header); other devices "
                    f"get 403 until the address in their browser bar (name or IP) is given to --approve-host "
                    f"or --read-host.")
            else:
                log(f"WARNING: listening on {args.host}; the page is available at: {', '.join(sorted(set(extra) | set(readers)))} — use it "
                    f"on a trusted network.")
            for ip in lan_addresses() if args.host in ("0.0.0.0", "::", "") else [args.host]:
                log(f"  from another device: http://{ip}:{port}/ (needs --approve-host {ip} or --read-host {ip})")
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        stopsignal.cleanup_begun(console_close)   # a closed console window only waits from here on
        try:
            board.stop.set()
            with board.cond:
                board.cond.notify_all()
            registry.stop_all()
            _stop_observer(observer)
            server.server_close()
            if beside is not None:
                if beside_started:
                    beside.shutdown()
                beside.server_close()
            for holder in holders:
                if holders_started:   # `shutdown` of a server that never served would wait for ever (a stop in the start window)
                    holder.shutdown()
                holder.server_close()
            _stop_prototype_origin(proto_server, proto_thread)
            proto_app.close_link()
            dashboard_token.remove_state(state_root, port, os.getpid())
            dashboard_token.remove_pins(registry.server_id)
        finally:
            stopsignal.cleanup_finished(console_close, cleanup_done)   # last, even when a step above failed: a closed console window waits for this
            _restore_stop_handlers(replaced)
    return emit({"status": "PASS", "url": url, "stopped": True})


def _serve_ports(args, mode: dict, serve_plan=None) -> int:
    """The socket modes: one `Board`, one watcher, a server per socket. Default: ONE `page` socket (everybody reads, a session with `approver` consents).
    Explicit `--read-port` / `--approve-port`: `read` has no write route at all, `approve` is the page of the session routes and of the consents. All the
    sockets are bound BEFORE any thread, state file or console line, so a failure of the second leaves nothing."""
    servers: list[tuple[str, Server, int, str]] = []
    beside: dict[str, Server] = {}   # per role with the session routes: the same page on 127.0.0.1 (`open_loopback_companion`)
    proto_app = None
    proto_server = None
    tls_server = None   # the TLS listener of the team (`tls.py`), only with the team identity on and a `dashboard.identity.tls` of the machine
    failing = failing_bind = None
    serve_plan = serve_plan or dashboard_token.ServePlan()   # no plan: the server of today (one tab, standalone)
    try:
        root, manifest, layerset = load_layer_project(args.path, args.layers)
        if args.session_url and not session_url_ok(args.session_url):
            raise ValueError("--session-url: only an https address without credentials.")
        plan = args.plan.replace(os.sep, "/").removeprefix("./") if args.plan else None
        if plan and engine.resolve_doc(root, plan) is None:
            raise ValueError(f"Plan {args.plan} does not exist or lies outside the allowed document directories.")
        for flag, names in (("--approve-host", args.approve_host), ("--read-host", getattr(args, "read_host", None) or ())):
            for name in names:
                if flag == "--read-host" and name.strip() == "*":
                    continue   # any Host name, on the read socket only
                if not name.strip() or any(c in name for c in ":[]/*") or any(c.isspace() for c in name.strip()):
                    raise ValueError(f"{flag} {name!r}: give the host name only, without a port, brackets, slashes or spaces.")
        assets, descriptions = skill_assets(layerset)
        if "index.html" not in assets:
            raise ValueError(f"No page: no active layer has skills/{SKILL}/assets/index.html "
                             f"(layers: {', '.join(layerset.ids) or 'none'}).")
        single = bool(getattr(args, "single_origin", False))
        board = Board(root, plan, poll=max(0.2, args.poll), approvals=bool(mode["approvals"]) and not single,
                      prototype_port=_prototype_port(args, manifest, root), session_url=args.session_url,
                      approve_hosts=tuple(args.approve_host), read_hosts=tuple(getattr(args, "read_host", None) or ()),
                      assets=assets, descriptions=descriptions, manifest=manifest, language=serve_plan.language)
        registry, state_root = _prepare_registry(board, serve_plan, manifest)
        proto_app = build_proto_app(root, manifest, board, args)
        tls_settings, tls_problem = dashboard_listen.tls_decision(manifest)   # BLOCKED reason, or settings of a listener that may start
        if tls_problem:
            raise ValueError(tls_problem)
        if tls_settings is not None and single:   # the page is then the origin of the prototypes: no certificate sign-in on it
            raise ValueError(i18n.t(serve_plan.lang, "identity.tls.singleOrigin"))
        wanted = identity_wanted(args)   # the sockets of this mode are exclusive on Windows already
        read_port = mode["read"]["port"] if mode["read"] else None
        approve_port = mode["approve"]["port"] if mode["approve"] else None
        for role, peer in ((ports.ROLE_PAGE, None), (ports.ROLE_READ, approve_port), (ports.ROLE_APPROVE, read_port)):
            spec = mode[role]
            if spec:
                failing, failing_bind = spec["port"], spec["bind"]
                if ports.port_taken(spec["bind"], spec["port"]):
                    raise OSError(errno.EADDRINUSE, "Address already in use")
                servers.append((role, make_server(board, spec["bind"], spec["port"], args.verbose, role=role, peer_port=peer,
                                                  allow_proxy_headers=mode["allow_proxy"] and role == ports.ROLE_APPROVE, proto_app=proto_app),
                                spec["port"], spec["bind"]))
                if role != ports.ROLE_READ:   # the read socket has no sign-in
                    failing_bind = ports.loopback_companion(spec["bind"]) or spec["bind"]   # the companion listens on the loopback
                    companion = open_loopback_companion(servers[-1][1], spec["port"], lambda address: make_server(
                        board, address, spec["port"], args.verbose, role=role, peer_port=peer,
                        allow_proxy_headers=mode["allow_proxy"] and role == ports.ROLE_APPROVE, proto_app=proto_app))
                    if companion is not None:
                        beside[role] = companion
                failing = None
        if tls_settings is not None:
            from . import tls as dashboard_tls   # lazy: only a machine with the team listener needs it (and `ssl`)
            tls_server = dashboard_tls.start_plan(board, tls_settings, proto_app, args.verbose, {item[2] for item in servers}, layer_set=layerset)
        if single:   # `refuse_single_origin_flags` leaves only the one page socket of the default mode
            board.prototype_port, board.probe_prototype = servers[0][2], True
            board.prototype_host = dashboard_token.bind_name(servers[0][3])
        else:
            first = mode["page"] or mode["read"] or mode["approve"]   # the prototypes listen where the page is read, two ports above
            page_ports = tuple(mode[role]["port"] for role in (ports.ROLE_PAGE, ports.ROLE_APPROVE, ports.ROLE_READ) if mode[role])
            tls_pages = dashboard_tls.origins_of(tls_server) if tls_server is not None else ()
            proto_server = open_prototype_origin(proto_app, board, args, first["bind"], first["port"], page_ports, single_port=False,
                                                 ipv6=wanted, extra_pages=tls_pages)
            if tls_server is not None and proto_server.port == tls_server.server_address[1]:   # the bind of the origin would have failed first; a belt
                raise ValueError("the prototype origin and the TLS listener cannot share a port")
        registry.claim_prototype_origin(board.prototype_port)
        listeners = []
        for role, _server, port, bind in servers:
            peer = approve_port if role == ports.ROLE_READ else read_port if role == ports.ROLE_APPROVE else None
            listeners.append((port, [bind] + ([beside[role].server_address[0]] if role in beside else []),
                              lambda address, role=role, port=port, peer=peer: make_server(
                                  board, address, port, args.verbose, role=role, peer_port=peer,
                                  allow_proxy_headers=mode["allow_proxy"] and role == ports.ROLE_APPROVE, proto_app=proto_app, exclusive=True)))
        if proto_server is not None:
            listeners.append(_proto_listener(proto_server))
        holders = _identity_start(proto_app, wanted, listeners, serve_plan.lang)
        _enable_login_link(proto_app, next((beside.get(role, server) for role, server, _port, _bind in servers if role != ports.ROLE_READ),
                                           None))   # a login link is followed on the loopback
    except OSError as error:
        for server in [*beside.values(), *(item[1] for item in servers), *([tls_server] if tls_server is not None else [])]:
            server.server_close()
        if serve_plan.race and serve_plan.project is not None:   # the port may be held by a project server that started a moment ago: join it
            code = dashboard_token.retry_append(args, serve_plan)
            if code is not None:
                return code
        wanted = "/".join(str(mode[role]["port"]) for role in (ports.ROLE_PAGE, ports.ROLE_READ, ports.ROLE_APPROVE) if mode[role])
        owner = dashboard_token.port_owner(failing) if failing else None
        where = f" on {failing_bind}:{failing}" if failing else ""   # which bind failed: an address that is not (any more) the machine's is not a busy port
        taken = error.errno == errno.EADDRINUSE   # only a busy port is "taken by another process"
        who = f"; port {failing} is held by {owner}" if owner and taken else (f"; port {failing} is taken by another process" if failing and taken else "")
        return emit({"status": "BLOCKED", "reason": f"cannot listen{where} ({oserrors.describe(error)}); ports {wanted} must be free{who}. "
                                                    f"Choose another: --read-bind ADDR for another address or --port N (single-port mode)."})
    except (LayerError, ValueError, TypeError, yaml.YAMLError) as error:
        for server in [*beside.values(), *(item[1] for item in servers), *([tls_server] if tls_server is not None else [])]:
            server.server_close()
        return emit({"status": "BLOCKED", "reason": " ".join(str(error).split())[:500]})
    running: list[Server] = []   # servers whose `serve_forever` thread started (only those can be `shutdown()`)
    states: list[int] = []   # the ports whose state file this server wrote
    cleanup_done, console_close = threading.Event(), None
    replaced: list = []   # the stop signal handlers this server replaced
    observer = None
    proto_thread = None
    try:
        console_close = _install_stop_handlers(cleanup_done, replaced)
        proto_thread = _start_prototype_origin(proto_server)
        _log_prototype_origin(proto_server)
        for role, server, port, bind in servers:
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.5}, name=f"serve-{role}", daemon=True)
            thread.start()
            running.append(server)
        for role, server in beside.items():
            threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.5}, name=f"serve-{role}-loopback", daemon=True).start()
            running.append(server)
        _start_listeners(holders, "serve-ipv6")
        running.extend(holders)
        if tls_server is not None:
            threading.Thread(target=tls_server.serve_forever, kwargs={"poll_interval": 0.5}, name="serve-tls", daemon=True).start()
            running.append(tls_server)
            log(i18n.t(serve_plan.lang, "identity.tls.listening", host=sorted(tls_server.tls_names)[0], port=tls_server.server_address[1],
                       bind=tls_settings["bind"]))
        canonical = _canonical(proto_app, wanted)
        identity_ipv6 = _identity_state(proto_app, wanted)
        warn = lambda text: log(f"WARNING: {text}")  # noqa: E731
        log(f"project {board.root} (Ctrl+C stops)")
        approve_hosts = sorted(board.approve_hosts - LOOPBACK_HOSTS)
        for role, server, port, bind in servers:
            local = dashboard_token.bind_name(bind)
            peer = None if role == ports.ROLE_PAGE else mode["approve" if role == ports.ROLE_READ else "read"]
            peer_port = peer["port"] if peer else None
            if role == ports.ROLE_PAGE:
                shown = proto_engine.IDENTITY_HOST if canonical else dashboard_token.address_host(bind, board.approve_hosts)
                log(f"page (everybody reads; consents after signing in with an account that has the role approver, locally or through TLS): "
                    f"{_tab_url(registry, serve_plan, port, shown)}  [listening on {bind}:{port}]")
                dashboard_token.write_state(state_root, port, board.approvals, local, warn=warn, hosts=approve_hosts, role=role, bind=bind,
                                            identity_ipv6=identity_ipv6, **_state_kwargs(registry, serve_plan, proto_server))
            elif role == ports.ROLE_READ:
                log(f"read (for tunnels and links): {dashboard_token.read_address(port, local)}  [listening on {bind}:{port}, no consents]")
                dashboard_token.write_state(state_root, port, None, local, warn=warn, hosts=approve_hosts, role=role, peer=peer_port, bind=bind,
                                            identity_ipv6=identity_ipv6, **_state_kwargs(registry, serve_plan, proto_server))
            else:
                shown = proto_engine.IDENTITY_HOST if canonical else dashboard_token.address_host(bind, board.approve_hosts)
                log(f"consents (sign in with an account that has the role approver): {_tab_url(registry, serve_plan, port, shown)}  [listening on {bind}:{port}]")
                dashboard_token.write_state(state_root, port, board.approvals, local, warn=warn, hosts=approve_hosts, role=role, peer=peer_port, bind=bind,
                                            identity_ipv6=identity_ipv6, **_state_kwargs(registry, serve_plan, proto_server))
            states.append(port)
            if role in beside:   # `shown` above is the loopback address then
                log(i18n.t(board.lang(), "srv.serve.loopbackBeside", local=ports.LOOPBACK_BIND, port=port,
                           url=_tab_url(registry, serve_plan, port, _url_host(bind))))
            if not ports.is_loopback_bind(bind):
                if role == ports.ROLE_APPROVE:
                    log(f"WARNING: consent port {port} listens on {bind}: every device on the network sees it; only a session with the role approver gives consents, "
                        f"signed in locally or through TLS (the password does not go over unencrypted HTTP). On an untrusted network run with "
                        f"--approve-bind 127.0.0.1.")
                else:
                    log(f"WARNING: read port {port} listens on {bind}: reading is open to every device on this local network (plans, specs, "
                        f"results; secrets are redacted heuristically, but test results (names and failure messages) are shown as they are, unmasked; traffic is unencrypted). On an untrusted network run with --read-bind 127.0.0.1 "
                        f"or set dashboard.local_only: true in the machine config.")
                    if mode.get("read_default") and _version_tuple(__version__) < ports.LISTEN_NOTE_UNTIL:
                        log("  since 1.8.0 reading listens on all interfaces by default; the previous local-only listening is restored by "
                            "--read-bind 127.0.0.1 or dashboard.local_only: true.")
                if bind in ("0.0.0.0", "::", ""):
                    for ip in lan_addresses():
                        log(f"  from another device: http://{ip}:{port}/")
                    if role in (ports.ROLE_READ, ports.ROLE_PAGE):
                        names = sorted(name for name in ports.own_names() if name.endswith(".local")) or sorted(ports.own_names())[:1]
                        for name in names:
                            log(f"  or by the name of this machine: http://{name}:{port}/")
                    if role in (ports.ROLE_READ, ports.ROLE_PAGE) and os.name == "nt":
                        log("  Windows Firewall may ask for access: “Allow” on a private network gives a view from a phone, refusing keeps the page local.")
        approve_spec, read_spec = mode["approve"], mode["read"]
        if approve_spec and ports.is_loopback_bind(approve_spec["bind"]) and read_spec and not ports.is_loopback_bind(read_spec["bind"]):
            log("consents work on this machine only; consents from a phone: --approve-bind 0.0.0.0 and access through TLS (trusted proxy: --trust-proxy with --proxy-address); "
                "an approver account does not sign in over HTTP from the network")
        if all(ports.is_loopback_bind(bind) for _role, _server, _port, bind in servers):
            log("the page is on this machine only (listening on loopback)")
        _log_identity_mode(args, proto_app, wanted, [bind for role, _server, _port, bind in servers if role != ports.ROLE_READ], serve_plan.lang)
        _announce(serve_plan, registry)
        if serve_plan.kind == "project":
            dashboard_token.sweep_pins()
            _follow_tabs(registry, state_root, states)
        observer = _start_observer(registry, board, serve_plan, manifest)
        while not board.stop.is_set():
            board.stop.wait(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        stopsignal.cleanup_begun(console_close)   # a closed console window only waits from here on
        try:
            board.stop.set()
            with board.cond:
                board.cond.notify_all()
            for server in running:
                server.shutdown()
            for server in [*beside.values(), *(item[1] for item in servers), *holders, *([tls_server] if tls_server is not None else [])]:
                server.server_close()
            _stop_prototype_origin(proto_server, proto_thread)
            if proto_app is not None:
                proto_app.close_link()
            registry.stop_all()
            _stop_observer(observer)
            for port in states:
                dashboard_token.remove_state(state_root, port, os.getpid())
            dashboard_token.remove_pins(registry.server_id)
        finally:
            stopsignal.cleanup_finished(console_close, cleanup_done)   # last, even when a step above failed: a closed console window waits for this
            _restore_stop_handlers(replaced)
    return emit({"status": "PASS", "stopped": True, "ports": {role: port for role, _server, port, _bind in servers}})
