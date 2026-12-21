"""The project repository read from its `.git` files (git is not run): locations of the git directories, the worktree kind, branch,
HEAD and the web address of `origin`. Moved from `dashboard` in M3 (CORE-2110-M3) so that `status` and `prototype` read it without
importing the status page; `dashboard` imports these names from here."""
import re

from . import doc_open
from .common import decode_text, file_lines
from .doctext import read_inside
from .pathfmt import posix

SHA_RE = re.compile(r'^[0-9a-f]{7,40}$')

REMOTE_PATTERNS = (
    # Azure DevOps: git@ssh.dev.azure.com:v3/org/project/repo, https://[user@]dev.azure.com/org/project/_git/repo
    (re.compile(r'^(?:ssh://)?git@ssh\.dev\.azure\.com[:/]v3/(?P<org>[^/]+)/(?P<project>[^/]+)/(?P<repo>[^/]+?)/?$'), 'azure'),
    (re.compile(r'^https://(?:[^@/]+@)?dev\.azure\.com/(?P<org>[^/]+)/(?P<project>[^/]+)/_git/(?P<repo>[^/?#]+?)/?$'), 'azure'),
    # GitHub: git@github.com:org/repo(.git), https://github.com/org/repo(.git)
    (re.compile(r'^(?:ssh://)?git@github\.com[:/](?P<org>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?/?$'), 'github'),
    (re.compile(r'^https://(?:[^@/]+@)?github\.com/(?P<org>[^/]+)/(?P<repo>[^/?#]+?)(?:\.git)?/?$'), 'github'),
    # GitLab (gitlab.com only; the host in any case, only the default port): `path` = group, subgroups and repository, at least two segments.
    # The scp form `git@gitlab.com:…` has no port: what follows the colon is the path.
    (re.compile(r'^(?:ssh://git@(?ai:gitlab\.com)(?::22)?/|git@(?ai:gitlab\.com):)(?P<path>[^?#]+?)(?:\.git)?/?$'), 'gitlab'),
    (re.compile(r'^https://(?:[^@/]+@)?(?ai:gitlab\.com)(?::443)?/(?P<path>[^?#]+?)(?:\.git)?/?$'), 'gitlab'),
)

SAFE_SEG = re.compile(r'^[\w.~%-]+$')



def remote_web(url):
    """Web address of the repository from the `origin` URL (Azure DevOps, GitHub or gitlab.com); another host = None (no link)."""
    url = (url or '').strip()
    for regex, host in REMOTE_PATTERNS:
        match = regex.match(url)
        if not match:
            continue
        parts = match.groupdict()
        if host == 'gitlab':
            segments = parts['path'].split('/')   # `-` starts the own routes of GitLab, `.` and `..` would change the address
            # no `%`: a browser reads `%2e%2e` as `..`, and GitLab names have no character that needs encoding
            if len(segments) < 2 or not all(SAFE_SEG.match(value) and '%' not in value and value not in ('.', '..', '-') for value in segments):
                return None
            base = 'https://gitlab.com/' + '/'.join(segments)
            return {'host': 'gitlab', 'repo': base, 'branchUrl': base + '/-/tree/{branch}'}
        if not all(SAFE_SEG.match(value) for value in parts.values()):
            return None
        if host == 'azure':
            base = f"https://dev.azure.com/{parts['org']}/{parts['project']}/_git/{parts['repo']}"
            return {'host': 'azure', 'repo': base, 'branchUrl': base + '?version=GB{branch}'}
        base = f"https://github.com/{parts['org']}/{parts['repo']}"
        return {'host': 'github', 'repo': base, 'branchUrl': base + '/tree/{branch}'}
    return None



def _origin_url(common):
    """`url` of the `[remote "origin"]` section of the repository config (without running git)."""
    try:
        text = decode_text(read_inside(common, common / 'config', 64_000))
    except OSError:
        return None
    section = None
    for line in file_lines(text):
        stripped = line.strip()
        if stripped.startswith('['):
            section = stripped
            continue
        if section == '[remote "origin"]' and stripped.lower().startswith('url'):
            key, _, value = stripped.partition('=')
            if key.strip().lower() == 'url':
                return value.strip()
    return None



def _has_ref(common, ref):
    if doc_open.doc_stat(common, common / ref) is not None:
        return True
    packed = common / 'packed-refs'
    try:
        return any(line.endswith(' ' + ref) for line in file_lines(decode_text(read_inside(common, packed))))
    except OSError:
        return False



def git_locations(root):
    """`(git_dir, common_dir, linked)` of the project from `.git` only (git is not run): `.git` is a directory, or a file
    `gitdir: <path>` (relative to `root`) naming the git directory; only there a `commondir` file marks a linked worktree and
    names the common directory (relative to the git directory; `linked` is true). A `.git` directory is always the main
    checkout, even with a `commondir` file inside. `None` when the `.git` file has no `gitdir:` line. File errors
    (`OSError`, `ValueError` for a NUL byte) are the caller's: both `read_git` and `read_worktree` catch them."""
    git = root / '.git'
    common, linked = git, False
    if git.is_file():
        match = re.match(r'gitdir:\s*(.+)', decode_text(read_inside(root, git, 4096)).strip())
        if not match:
            return None
        git = common = (root / match.group(1).strip()).resolve()
        if doc_open.doc_stat(git, git / 'commondir') is not None:
            common, linked = (git / decode_text(read_inside(git, git / 'commondir', 4096)).strip()).resolve(), True
    return git, common, linked



def read_worktree(root):
    """`project.worktree`: `{kind: main|worktree, name, path, mainPath}`, or None (no `.git`, a subdirectory of a repository,
    a damaged linked worktree, any read error). `mainPath` is the parent of the common git directory of a linked worktree
    when that directory is named `.git`, else None; it is resolved, `path` is `root` as given."""
    try:
        if not (root / '.git').exists():
            return None
        locations = git_locations(root)
        if locations is None:
            return None
        git, common, linked = locations
        if not git.is_dir():
            return None
        info = {'kind': 'main', 'name': root.name, 'path': posix(root), 'mainPath': None}
        if linked:
            info['kind'] = 'worktree'
            if common.name == '.git':
                info['mainPath'] = posix(common.parent)
        return info
    except (OSError, ValueError):
        return None



def read_git(root):
    """Branch, HEAD and origin of the project repository read from `.git` files (git is not run)."""
    info = {'branch': None, 'head': None, 'headFull': None, 'remote': None, 'branchUrl': None, 'branchPushed': None}
    try:
        locations = git_locations(root)
        if locations is None:
            return info
        git, common, _ = locations
        head = decode_text(read_inside(git, git / 'HEAD', 4096)).strip()
        if head.startswith('ref:'):
            ref = head[4:].strip()
            info['branch'] = ref.removeprefix('refs/heads/')
            for base in (git, common):
                if doc_open.doc_stat(base, base / ref) is not None:
                    info['headFull'] = decode_text(read_inside(base, base / ref, 128)).strip()
                    info['head'] = info['headFull'][:12]
                    break
            else:
                try:
                    packed_lines = file_lines(decode_text(read_inside(common, common / 'packed-refs')))
                except OSError:
                    packed_lines = []
                for line in packed_lines:
                    if line.endswith(' ' + ref):
                        info['headFull'] = line.split()[0]
                        info['head'] = info['headFull'][:12]
        elif SHA_RE.match(head):
            info['headFull'], info['head'] = head, head[:12]
        web = remote_web(_origin_url(common))
        if web:
            from urllib.parse import quote
            info['remote'] = {'host': web['host'], 'repo': web['repo']}
            if info['branch']:
                info['branchPushed'] = _has_ref(common, f"refs/remotes/origin/{info['branch']}")
                safe = '' if web['host'] == 'azure' else '/'  # Azure encodes "/" in version=GB…
                info['branchUrl'] = web['branchUrl'].replace('{branch}', quote(info['branch'], safe=safe))
    except (OSError, ValueError):
        pass
    return info
