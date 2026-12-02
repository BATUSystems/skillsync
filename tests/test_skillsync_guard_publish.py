"""CORE-2100-SEC D2 (A3): the publish boundary of the PreToolUse hook `guard-commands.py` and its arguments written by `link` (AK2, AK3).

Tests written before the code (step S-2): RED on the code of `e9e811d1`, which knows no publish boundary.

Interface of the hook (spec, "Kontrakty"): `--publish-boundary deny|off`, `--delivery pr|direct`, `--base <branch>`; an entry without them works as
today. Interpretations where the spec is silent (simplest choice, listed in the report of the step):
  * no `--publish-boundary` (old entry) or `--publish-boundary off` = no publish boundary at all;
  * `--publish-boundary deny` without `--delivery` or with an unknown value = `pr` (the stricter delivery, like a missing `delivery.mode`);
  * `--base` comes once, with one branch; `link` leaves it out when neither `delivery.base` nor `origin/HEAD` gives a branch;
  * the message names the rule with the words of the spec (`RULES`), says `publish boundary`, and for an unresolvable target asks for `source:target`;
    it names the exception prefix and says that it may be added only after an explicit command of the user;
  * a block `delivery:` that is invalid because of `base` is an invalid block: delivery `pr`, the bad base is not passed.

The hook is run as the host runs it (stdin JSON -> exit code and stderr) in temporary git repositories with a temporary bare remote; no command of the
table is executed. The git environment of every call is isolated (temporary HOME and XDG_CONFIG_HOME, no system config, no inherited GIT_*).
Every passing row has a control row that is refused (`pair`, checked by `TableShape`), so a hook that lets everything through fails the table.
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from layers_helpers import needs_sh  # noqa: E402
from test_skillsync_guard_hook import GuardBase, WRAPPER_OPTIONS, WRAPPER_VALUE_NOT_TAKEN, review_rows  # noqa: E402
from test_skillsync_guard_push_gate import NO_SUBSTITUTION, SUBSTITUTIONS, TARGET_CASES, UNCLOSED  # noqa: E402
from tmp_paths import child, descend  # noqa: E402

HOOK = ROOT / 'library' / 'hooks' / 'guard-commands.py'
EXCEPT = 'SKILLSYNC_GUARD_EXCEPT'
IDENTITY = ('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', '-c', 'commit.gpgsign=false', '-c', 'tag.gpgsign=false',
            '-c', 'init.defaultBranch=main')

# The rule names, as the spec words them (D2). A refused row lists the names it accepts (one is enough: a force push on `main` in `pr` breaks two rules).
RULES = {
    'F': 'forced push',
    'D': 'deletion of a protected branch',
    'T': 'push of tags',
    'M': 'merge',
    'R': 'write to protected refs',
    'E': 'release and refs',
    'P': 'push on a protected branch',
    'O': 'push on another protected branch',
    'U': 'unresolvable target',
}
BOTH, PR, NONE = 'both', 'pr', 'none'   # refused in both deliveries / only in `pr` / in none
Case = namedtuple('Case', 'id point expect rules command repo pair base')


def R(id, point, expect, rules, command, repo='feat', pair=None, base=None):
    return Case(id, point, expect, rules, command, repo, pair, base)


# Repositories (built in `setUpClass`; the remote is a temporary bare repository): branches main (upstream origin/main), feat (upstream origin/feat),
# wip (upstream origin/main), tag v1.0. `feat` is the current branch unless the name says otherwise. `../other` is a sibling repository on main.
#   main, wip                 current branch main / wip
#   matching, upstream, tracking   push.default=<value> (current feat); upstream_wip: push.default=upstream on wip
#   rpush_main / rpush_plus / rpush_review / rpush_other   remote.origin.push = refs/heads/feat:refs/heads/main / +...:main / ...:review / refs/heads/other:refs/heads/x
#   mirror                    remote.origin.mirror=true
REPOS = {
    'feat': {}, 'main': {'checkout': 'main'}, 'wip': {'checkout': 'wip'},
    'matching': {'config': {'push.default': 'matching'}}, 'upstream': {'config': {'push.default': 'upstream'}},
    'tracking': {'config': {'push.default': 'tracking'}}, 'upstream_wip': {'checkout': 'wip', 'config': {'push.default': 'upstream'}},
    'rpush_main': {'config': {'remote.origin.push': 'refs/heads/feat:refs/heads/main'}},
    'rpush_plus': {'config': {'remote.origin.push': '+refs/heads/feat:refs/heads/main'}},
    'rpush_review': {'config': {'remote.origin.push': 'refs/heads/feat:refs/heads/review'}},
    'rpush_other': {'config': {'remote.origin.push': 'refs/heads/other:refs/heads/x'}},
    'mirror': {'config': {'remote.origin.mirror': 'true'}},
    'other': {'checkout': 'main'},
}

MERGE_GQL = "gh api graphql -f query='mutation { mergePullRequest(input: {pullRequestId: \"X\"}) { clientMutationId } }'"
AUTO_GQL = "gh api graphql -f query='mutation { enablePullRequestAutoMerge(input: {pullRequestId: \"X\"}) { clientMutationId } }'"

TABLE = [
    # --- target of a push (D2 "Cel pusha"); plain push on a protected branch is refused only in `pr` --------------------------------------------
    R('c01', 'cel', NONE, '', 'git push origin feat', pair='c02'),
    R('c02', 'cel', PR, 'P', 'git push origin main'),
    R('c03', 'cel', PR, 'P', 'git push origin heads/main'),
    R('c04', 'cel', PR, 'P', 'git push origin refs/heads/main'),
    R('c05', 'cel', PR, 'P', 'git push origin feat:main'),
    R('c06', 'cel', PR, 'P', 'git push origin feat:refs/heads/main'),
    R('c07', 'cel', NONE, '', 'git push origin main:review', pair='c05'),
    R('c08', 'cel', NONE, '', 'git push origin HEAD', pair='c09'),
    R('c09', 'cel', PR, 'P', 'git push origin HEAD', repo='main'),
    R('c10', 'cel', PR, 'P', 'git push origin @', repo='main'),
    R('c11', 'cel', PR, 'P', 'git push', repo='main'),
    R('c12', 'cel', NONE, '', 'git push', pair='c11'),
    R('c13', 'cel', PR, 'P', 'git push -u origin HEAD', repo='main'),
    R('c14', 'cel', PR, 'P', 'git push origin master'),
    R('c15', 'cel', PR, 'P', 'git push origin develop'),
    R('c16', 'cel', NONE, '', 'git push origin feat:release', pair='c17'),
    R('c17', 'cel', PR, 'P', 'git push origin feat:release', base='release'),
    R('c18', 'cel', PR, 'P', 'cd ../other && git push origin HEAD'),
    R('c19', 'cel', PR, 'P', 'git -C ../other push origin HEAD'),
    R('c20', 'cel', PR, 'P', 'git -C ../other push'),
    R('c21', 'cel', NONE, '', 'cd ../other && git push origin feat:review', pair='c18'),
    R('c22', 'cel', NONE, '', 'git push origin feat', repo='upstream', pair='c23'),
    R('c23', 'cel', PR, 'P', 'git push origin wip', repo='upstream'),           # push.default=upstream: the target from branch.wip.merge (main)
    R('c24', 'cel', BOTH, 'FP', 'git push -f origin wip', repo='upstream'),
    R('c25', 'cel', PR, 'P', 'git push origin wip', repo='tracking'),
    R('c26', 'cel', NONE, '', 'git push origin wip', pair='c23'),               # push.default unset: the same name
    R('c27', 'cel', NONE, '', 'git push origin HEAD', repo='upstream_wip', pair='c28'),   # HEAD is not mapped: the branch of its own name
    R('c28', 'cel', PR, 'P', 'git push origin wip', repo='upstream_wip'),
    R('c29', 'cel', PR, 'P', 'git push', repo='upstream_wip'),
    R('c30', 'cel', PR, 'P', 'git push origin feat', repo='rpush_main'),         # remote.origin.push maps feat to main
    R('c31', 'cel', BOTH, 'FP', 'git push -f origin feat', repo='rpush_main'),
    R('c32', 'cel', BOTH, 'FP', 'git push origin feat', repo='rpush_plus'),     # a mapping with `+` is a force
    R('c33', 'cel', NONE, '', 'git push origin feat', repo='rpush_review', pair='c30'),
    R('c34', 'cel', NONE, '', 'git push -f origin feat', repo='rpush_review', pair='c31'),
    R('c35', 'cel', BOTH, 'U', 'git push origin feat', repo='rpush_other'),      # a remote.origin.push that does not match the branch
    R('c36', 'cel', BOTH, 'U', 'git push', repo='rpush_review'),
    R('c37', 'cel', BOTH, 'U', 'git push', repo='matching'),
    R('c38', 'cel', BOTH, 'U', 'git push origin', repo='matching'),
    R('c39', 'cel', NONE, '', 'git push origin feat', repo='matching', pair='c37'),
    R('c40', 'cel', BOTH, 'U', 'git push', repo='mirror'),
    # review S-2/1 MAJOR-1: `(` in a quoted message or a substitution is not a subshell; `cd` to an existing directory after `;` or a newline took effect
    R('c41', 'cel', NONE, '', 'cd ../feat && git commit -m "fix(x): y" && git push', repo='main', pair='c45'),
    R('c42', 'cel', NONE, '', "cd ../feat && git commit -m \"$(cat <<'EOF'\nfix(x): y\nEOF\n)\" && git push", repo='main', pair='c45'),
    R('c43', 'cel', NONE, '', 'cd ../feat; git commit -m "fix(x): y"; git push', repo='main', pair='c46'),
    R('c44', 'cel', NONE, '', 'cd ../feat\ngit commit -m "fix(x): y"\ngit push', repo='main', pair='c46'),
    R('c45', 'cel', PR, 'P', '(cd ../feat && true); git push', repo='main'),          # a real subshell: the push runs in main
    R('c46', 'cel', BOTH, 'PU', 'cd ../missing; git push', repo='main'),              # `cd` to a missing directory: main (P in pr) or the missing one (U)
    R('c47', 'cel', PR, 'P', '(cd ../main && git push)'),                             # the subshell pushes from main
    # review S-2/2 N1: a quote in a heredoc body inside `$(...)` does not swallow the rest of the command
    R('c48', 'cel', PR, 'P', "git commit -m \"$(cat <<'EOF'\nfix: don't stall\nEOF\n)\" && git push", repo='main'),
    R('c49', 'cel', NONE, '', "git commit -m \"$(cat <<'EOF'\nfix: don't stall\nEOF\n)\" && git push", pair='c48'),
    # review S-2/2 N2: `cd` takes effect only when it runs unconditionally
    R('c50', 'cel', PR, 'P', 'git status && cd ../feat; git push', repo='main'),
    R('c51', 'cel', PR, 'P', 'false || cd ../feat && git push', repo='main'),
    R('c52', 'cel', PR, 'P', 'if true; then cd ../feat; fi; git push', repo='main'),
    R('c53', 'cel', NONE, '', 'git status && cd ../feat && git push', repo='main', pair='c50'),
    # review S-2/3 m3: a push in a heredoc body is text, not a command
    R('c54', 'cel', NONE, '', "git commit -m \"$(cat <<'EOF'\ngit push --force origin main\nEOF\n)\" && git push", pair='c48'),
    # review S-2/3 m1: a `cd` inside a block of several lines (then/do/{ ... fi/done/}) is not unconditional
    R('c55', 'cel', PR, 'P', 'if true\nthen\ncd ../feat\nfi\ngit push', repo='main'),
    R('c56', 'cel', PR, 'P', 'for d in a\ndo\ncd ../feat\ndone\ngit push', repo='main'),
    # review S-2/3 m2: a pipeline does not bring the old directories back; two `&& cd` keep both earlier candidates
    R('c57', 'cel', NONE, '', 'git status && cd ../feat && git log | cat && git push', repo='main', pair='c50'),
    R('c58', 'cel', PR, 'P', 'git status && cd ../main && cd ../feat; git push', repo='feat'),
    R('c59', 'cel', PR, 'P', 'git status && cd ../main && cd ../feat && true; git push', repo='feat'),
    # --- change of state in the same command (D2) ----------------------------------------------------------------------------------------------
    R('s01', 'stan', BOTH, 'U', 'git switch main && git push'),
    R('s02', 'stan', BOTH, 'UF', 'git switch main && git push -f origin HEAD'),
    R('s03', 'stan', BOTH, 'U', 'git checkout main && git push origin HEAD'),
    R('s04', 'stan', BOTH, 'U', 'git switch main && git push origin @'),
    R('s05', 'stan', BOTH, 'U', 'git switch -c x && git push -u origin HEAD'),
    R('s06', 'stan', BOTH, 'U', 'git branch -m main && git push'),
    R('s07', 'stan', BOTH, 'U', 'git branch -M main; git push'),
    R('s08', 'stan', BOTH, 'U', 'git branch -u origin/main && git push'),
    R('s09', 'stan', BOTH, 'U', 'git symbolic-ref HEAD refs/heads/main && git push'),
    R('s10', 'stan', BOTH, 'U', 'git config push.default matching && git push'),
    R('s11', 'stan', BOTH, 'U', 'git config branch.feat.merge refs/heads/main && git push'),
    R('s12', 'stan', BOTH, 'U', 'git config remote.origin.push refs/heads/feat:refs/heads/main && git push'),
    R('s13', 'stan', NONE, '', 'git switch main && git push origin feat:review', pair='s01'),   # a literal source:target stays resolvable
    R('s14', 'stan', PR, 'P', 'git switch main && git push origin main'),                       # a literal name without a mapping too
    R('s15', 'stan', PR, 'P', 'git switch main && git push origin feat:main'),
    R('s16', 'stan', NONE, '', 'git -C ../other switch main && git push', pair='s01'),           # another repository: the state of this one is unchanged
    R('s17', 'stan', BOTH, 'U', 'git switch main\ngit push'),
    # review S-2/1 m2: a change of configuration counts before the early return of a name that is no local branch, and the global, system,
    # file or shared configuration of another directory changes the configuration of every repository
    R('s18', 'stan', BOTH, 'U', 'git config remote.origin.push refs/heads/nosuch:refs/heads/main && git push origin nosuch'),
    R('s19', 'stan', BOTH, 'U', 'git -C ../other config --global push.default matching && git push'),
    R('s20', 'stan', BOTH, 'U', 'git -C ../other config --system push.default matching && git push'),
    R('s21', 'stan', BOTH, 'U', 'git -C ../other config --file ../cfg remote.origin.push refs/heads/feat:refs/heads/main && git push'),
    R('s22', 'stan', BOTH, 'U', 'git -C ../other config remote.origin.push refs/heads/feat:refs/heads/main && git push'),
    R('s23', 'stan', NONE, '', 'git push origin nosuch', pair='s18'),
    # review S-2/2 N6: reading the configuration and restoring a file change no state
    R('s24', 'stan', NONE, '', 'git config --get push.default && git push', pair='s10'),
    R('s25', 'stan', NONE, '', 'git config -l && git push', pair='s10'),
    R('s26', 'stan', NONE, '', 'git config get push.default && git push', pair='s10'),
    R('s27', 'stan', NONE, '', 'git checkout -- README.md && git push', pair='s03'),
    # tightenings over the spec (plan): more commands change the state
    R('z01', 'zaostrzenie-stan', BOTH, 'U', 'git branch --move main && git push'),
    R('z02', 'zaostrzenie-stan', BOTH, 'U', 'git branch --set-upstream-to=origin/main && git push'),
    R('z03', 'zaostrzenie-stan', BOTH, 'U', 'git branch --unset-upstream && git push'),
    R('z04', 'zaostrzenie-stan', BOTH, 'U', 'git remote add up ../remote.git && git push'),
    R('z05', 'zaostrzenie-stan', BOTH, 'U', 'git remote set-url origin ../remote.git && git push'),
    R('z06', 'zaostrzenie-stan', BOTH, 'U', 'git remote rename origin up && git push'),
    R('z07', 'zaostrzenie-stan', BOTH, 'U', 'git rebase origin/main main && git push'),
    R('z08', 'zaostrzenie-stan', BOTH, 'U', 'gh pr checkout 5 && git push'),
    R('z09', 'zaostrzenie-stan', NONE, '', 'git rebase origin/main && git push', pair='z07'),   # without the branch argument nothing is checked out
    R('z10', 'zaostrzenie-stan', NONE, '', 'git remote -v && git push', pair='z04'),
    R('z11', 'zaostrzenie-stan', NONE, '', 'git branch --list && git push', pair='z01'),
    # --- `-c` of the command and the git environment before it (D2 and the tightenings) -------------------------------------------------------
    R('g01', 'git-c', BOTH, 'U', 'git -c push.default=matching push'),
    R('g02', 'git-c', PR, 'P', 'git -c remote.origin.push=refs/heads/feat:refs/heads/main push origin feat'),
    R('g03', 'git-c', NONE, '', 'git -c push.default=simple push', pair='g01'),
    R('g04', 'git-c', PR, 'P', 'git -c push.default=upstream push origin wip'),
    R('g05', 'zaostrzenie-git-c', BOTH, 'U', 'git -c core.pager=cat push'),
    R('g06', 'zaostrzenie-git-c', BOTH, 'U', 'git -c core.pager=cat push origin feat'),
    R('g07', 'zaostrzenie-git-c', NONE, '', 'git -c core.pager=cat push origin feat:review', pair='g05'),
    R('g08', 'zaostrzenie-git-c', PR, 'P', 'git -c core.pager=cat push origin feat:main'),
    R('g09', 'zaostrzenie-git-c', BOTH, 'U', 'GIT_DIR=../other/.git git push'),
    R('g10', 'zaostrzenie-git-c', BOTH, 'U', 'GIT_CONFIG_GLOBAL=../cfg git push'),
    R('g11', 'zaostrzenie-git-c', BOTH, 'U', 'GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=push.default GIT_CONFIG_VALUE_0=matching git push'),
    R('g12', 'zaostrzenie-git-c', NONE, '', 'GIT_DIR=../other/.git git push origin feat:review', pair='g09'),
    R('g13', 'zaostrzenie-git-c', BOTH, 'U', 'env GIT_DIR=../other/.git git push'),
    # --- abbreviated long options and joined short ones ------------------------------------------------------------------------------------
    R('o01', 'opcje', BOTH, 'FP', 'git push --force-w origin main'),
    R('o02', 'opcje', BOTH, 'FP', 'git push -fu origin main'),
    R('o03', 'opcje', BOTH, 'FP', 'git push -uf origin main'),
    R('o04', 'opcje', BOTH, 'D', 'git push --del origin main'),
    R('o05', 'opcje', BOTH, 'T', 'git push --tag origin'),
    R('o06', 'opcje', BOTH, 'T', 'git push --follow origin feat'),
    R('o07', 'opcje', BOTH, 'F', 'git push --mir origin'),
    R('o08', 'opcje', PR, 'P', 'git push --al origin'),
    R('o09', 'opcje', PR, 'P', 'git push --bra origin'),
    R('o10', 'opcje', BOTH, 'F', 'git push --pru origin feat'),
    R('o11', 'opcje', BOTH, 'M', 'git push --push-opt=merge_request.auto_merge origin feat'),
    R('o12', 'opcje', BOTH, 'M', 'git push -omerge_request.merge_when_pipeline_succeeds origin feat'),
    R('o13', 'opcje', NONE, '', 'git push --verbose origin feat', pair='o01'),
    # --- forced push (every delivery) ----------------------------------------------------------------------------------------------------
    R('f01', 'wymuszony', BOTH, 'FP', 'git push --force origin main'),
    R('f02', 'wymuszony', BOTH, 'FP', 'git push -f origin main'),
    R('f03', 'wymuszony', BOTH, 'FP', 'git push --force-with-lease origin main'),
    R('f04', 'wymuszony', BOTH, 'FP', 'git push --force-with-lease=main:abc123 origin main'),
    R('f05', 'wymuszony', BOTH, 'FP', 'git push origin +main'),
    R('f06', 'wymuszony', BOTH, 'FP', 'git push origin +feat:main'),
    R('f07', 'wymuszony', BOTH, 'FP', 'git push origin +feat:refs/heads/master'),
    R('f08', 'wymuszony', NONE, '', 'git push --force origin feat', pair='f01'),
    R('f09', 'wymuszony', NONE, '', 'git push origin +feat:review', pair='f06'),
    R('f10', 'wymuszony', BOTH, 'FP', 'git push --force --all origin'),
    R('f11', 'wymuszony', BOTH, 'FP', 'git push --force --branches origin'),
    R('f12', 'wymuszony', BOTH, 'FP', 'git push --force origin :'),
    R('f13', 'wymuszony', BOTH, 'FP', "git push --force origin 'refs/heads/*:refs/heads/*'"),
    R('f14', 'wymuszony', BOTH, 'FP', "git push origin '+refs/heads/*:refs/heads/*'"),
    R('f15', 'wymuszony', BOTH, 'F', 'git push --mirror origin'),
    R('f16', 'wymuszony', BOTH, 'F', "git push --prune origin 'refs/heads/*:refs/heads/*'"),
    R('f17', 'wymuszony', BOTH, 'F', 'git push --prune origin feat'),
    R('f18', 'wymuszony', BOTH, 'FU', 'git push --force'),        # a forced push without an explicit refspec: always refused
    R('f19', 'wymuszony', BOTH, 'FU', 'git push -f origin'),
    R('f20', 'wymuszony', BOTH, 'FP', 'git push --force-if-includes --force-with-lease origin main'),
    R('f21', 'wymuszony', BOTH, 'FP', 'git push --force origin feat:release', base='release'),
    R('f22', 'wymuszony', NONE, '', 'git push --force origin feat:release', pair='f21'),
    # review S-2/1 m1: brace expansion of the refspecs
    R('f23', 'wymuszony', BOTH, 'FP', 'git push --force origin {feat,main}'),
    R('f24', 'wymuszony', NONE, '', 'git push --force origin {feat,wip}', pair='f23'),
    R('f25', 'wymuszony', BOTH, 'FP', 'git push origin feat:{review,main} --force'),
    R('f26', 'wymuszony', BOTH, 'FP', "git commit -m \"$(cat <<'EOF'\nfix: don't stall\nEOF\n)\" && git push --force origin main"),
    # review S-2/2 N5: too many brace combinations = unresolvable
    R('f27', 'wymuszony', BOTH, 'U', 'git push origin {a,b}{c,d}{e,f}{g,h}{i,j}{k,l}{m,n}'),
    # review S-2/3 M1: bash ends a heredoc also at the line `EOF)` (the `)` closes the substitution)
    R('f28', 'wymuszony', BOTH, 'FP', "git commit -m \"$(cat <<'EOF'\nfix: x\nEOF)\" && git push --force origin main"),
    R('f29', 'wymuszony', BOTH, 'FP', "git commit -m \"$(cat <<'EOF'\nfix: don't\nEOF)\" && git push --force origin main"),
    R('f30', 'wymuszony', BOTH, 'FP', "git commit -m \"$(cat <<-EOF\n\tfix: don't\n\tEOF)\" && git push --force origin main"),
    R('f31', 'wymuszony', NONE, '', "git commit -m \"$(cat <<'EOF'\nfix: don't\nEOF)\" && git push --force origin feat", pair='f29'),
    # --- deletion of a protected branch -------------------------------------------------------------------------------------------------
    R('d01', 'usunięcie', BOTH, 'D', 'git push origin :main'),
    R('d02', 'usunięcie', BOTH, 'D', 'git push origin --delete main'),
    R('d03', 'usunięcie', BOTH, 'D', 'git push origin -d main'),
    R('d04', 'usunięcie', BOTH, 'D', 'git push --delete origin refs/heads/master'),
    R('d05', 'usunięcie', BOTH, 'D', 'git push origin :develop'),
    R('d06', 'usunięcie', NONE, '', 'git push origin :feat', pair='d01'),
    R('d07', 'usunięcie', NONE, '', 'git push origin --delete feat', pair='d02'),
    R('d08', 'usunięcie', BOTH, 'D', 'git push origin --delete release', base='release'),
    R('d09', 'usunięcie', NONE, '', 'git push origin --delete release', pair='d08'),
    # --- tags ---------------------------------------------------------------------------------------------------------------------------
    R('t01', 'tagi', BOTH, 'T', 'git push --tags'),
    R('t02', 'tagi', BOTH, 'T', 'git push origin --tags'),
    R('t03', 'tagi', BOTH, 'T', 'git push --follow-tags origin feat'),
    R('t04', 'tagi', BOTH, 'T', 'git push origin refs/tags/v1.0'),
    R('t05', 'tagi', BOTH, 'T', 'git push origin tag v1.0'),
    R('t06', 'tagi', BOTH, 'T', "git push origin 'refs/tags/*'"),
    R('t07', 'tagi', BOTH, 'T', "git push origin 'refs/tags/*:refs/tags/*'"),
    R('t08', 'tagi', BOTH, 'T', 'git push origin v1.0'),                        # an existing tag
    R('t09', 'tagi', BOTH, 'T', 'git tag v2.0 && git push origin v2.0'),        # a tag created by the same command
    R('t10', 'tagi', BOTH, 'T', 'git tag -a v2.0 -m wydanie && git push origin v2.0'),
    R('t11', 'tagi', BOTH, 'T', 'git push origin feat:refs/tags/v9'),
    R('t12', 'tagi', NONE, '', 'git tag v2.0', pair='t09'),
    R('t13', 'tagi', NONE, '', 'git tag --list && git push origin feat', pair='t01'),
    # review S-2/1 MAJOR-2: joined short options of `git tag`, deletion of a tag, patterns that cover refs/tags/
    R('t14', 'tagi', BOTH, 'T', 'git tag -am "Wydanie" v2.1.0 && git push origin v2.1.0'),
    R('t15', 'tagi', BOTH, 'T', 'git tag -sm x v3.0 && git push origin v3.0'),
    R('t16', 'tagi', BOTH, 'T', 'git tag -aF notes.txt v4.0 && git push origin v4.0'),
    R('t17', 'tagi', BOTH, 'T', 'git push --delete origin v1.0'),
    R('t18', 'tagi', BOTH, 'T', 'git push origin :v1.0'),
    R('t19', 'tagi', BOTH, 'T', "git push origin 'refs/*'"),
    R('t20', 'tagi', BOTH, 'T', "git push origin 'refs/*:refs/*'"),
    R('t21', 'tagi', BOTH, 'T', "git push origin '*:*'"),
    R('t22', 'tagi', BOTH, 'T', "git push origin '*'"),
    R('t23', 'tagi', NONE, '', 'git tag -am "Wydanie" v2.1.0 && git push origin feat', pair='t14'),
    R('t24', 'tagi', NONE, '', 'git push --delete origin feat', pair='t17'),
    # review S-2/2 N1: heredoc bodies, an unclosed `$(`, here-strings and arithmetic
    R('t25', 'tagi', BOTH, 'T', "git commit -m \"$(cat <<'EOF'\nfix: don't stall\nEOF\n)\" && git push --tags"),
    R('t26', 'tagi', BOTH, 'T', "echo $(echo it's\ngit push --tags"),
    R('t27', 'tagi', BOTH, 'T', "x=$((1<<2))\ngit push --tags"),
    R('t28', 'tagi', BOTH, 'T', "cat <<< \"it's\" && git push --tags"),
    R('t29', 'tagi', BOTH, 'T', "git commit -m \"$(cat <<-EOF\n\tit's\n\tEOF\n)\" && git push --tags"),
    R('t30', 'tagi', BOTH, 'T', "git commit -m \"$(cat <<A <<'B'\nit's\nA\nthat\"s\nB\n)\" && git push --tags"),
    # review S-2/3 m3: arithmetic over a newline, a here-string with an apostrophe, a comment with an apostrophe in `$(`
    R('t31', 'tagi', BOTH, 'T', 'x=$(( 1 <<\n2 ))\ngit push --tags'),
    R('t32', 'tagi', BOTH, 'T', "echo \"$(cat <<< \"it's\")\" && git push --tags"),
    R('t33', 'tagi', BOTH, 'T', "x=$(echo a # it's\n) && git push --tags"),
    # --- merge ---------------------------------------------------------------------------------------------------------------------------
    R('m01', 'merge', BOTH, 'M', 'gh pr merge 12'),
    R('m02', 'merge', BOTH, 'M', 'gh pr merge 12 --auto --squash'),
    R('m03', 'merge', BOTH, 'M', 'gh pr merge --admin --merge 12'),
    R('m04', 'merge', NONE, '', 'gh pr view 12', pair='m01'),
    R('m05', 'merge', NONE, '', 'gh pr create --fill', pair='m01'),
    R('m06', 'merge', BOTH, 'M', 'glab mr merge 3'),
    R('m07', 'merge', BOTH, 'M', 'glab mr accept 3'),
    R('m08', 'merge', NONE, '', 'glab mr view 3', pair='m06'),
    R('m09', 'merge', BOTH, 'M', 'az repos pr update --id 7 --status completed'),
    R('m10', 'merge', BOTH, 'M', 'az repos pr update --id 7 --auto-complete true'),
    R('m11', 'merge', BOTH, 'M', 'az repos pr create --auto-complete true --title x'),
    R('m12', 'merge', NONE, '', 'az repos pr update --id 7 --status abandoned', pair='m09'),
    R('m13', 'merge', NONE, '', 'az repos pr create --title x', pair='m11'),
    R('m14', 'merge', BOTH, 'M', 'gh api -X PUT repos/o/r/pulls/5/merge'),
    R('m15', 'merge', BOTH, 'M', 'gh api repos/o/r/merges -f base=main -f head=feat'),
    R('m16', 'merge', BOTH, 'M', 'gh api --method POST repos/o/r/merges'),
    R('m17', 'merge', NONE, '', 'gh api repos/o/r/pulls/5/merge', pair='m14'),
    R('m18', 'merge', BOTH, 'M', 'glab api -X PUT projects/1/merge_requests/2/merge'),
    R('m19', 'merge', NONE, '', 'glab api projects/1/merge_requests/2/merge', pair='m18'),
    R('m20', 'merge', BOTH, 'M', MERGE_GQL),
    R('m21', 'merge', BOTH, 'M', AUTO_GQL),
    R('m22', 'merge', NONE, '', "gh api graphql -f query='query { viewer { login } }'", pair='m20'),
    R('m23', 'merge', BOTH, 'M', 'git push -o merge_request.merge_when_pipeline_succeeds origin feat'),
    R('m24', 'merge', BOTH, 'M', 'git push -o merge_request.auto_merge origin feat'),
    R('m25', 'merge', BOTH, 'M', 'git push --push-option=merge_request.auto_merge origin feat'),
    R('m26', 'merge', BOTH, 'M', 'git push --push-option merge_request.merge_when_pipeline_succeeds origin feat'),
    R('m27', 'merge', NONE, '', 'git push -o ci.skip origin feat', pair='m23'),
    R('m28', 'merge', NONE, '', 'git push -o merge_request.create origin feat', pair='m24'),
    # review S-2/2 N3: a missing or unreadable body of a writing GraphQL call is refused
    R('m29', 'merge', BOTH, 'M', 'gh api graphql --input missing.json'),
    R('m30', 'merge', BOTH, 'M', 'gh api graphql -F query=@missing.graphql'),
    R('m31', 'merge', NONE, '', "gh api graphql -f query=@notafile", pair='m30'),   # review S-2/3 n3: `-f` sends `@...` as text
    # "writing" (gh api, glab api): a method other than GET or a field
    R('w01', 'zapisujące', BOTH, 'M', 'gh api -F x=1 repos/o/r/pulls/5/merge'),
    R('w02', 'zapisujące', BOTH, 'M', 'gh api --input body.json repos/o/r/pulls/5/merge'),
    R('w03', 'zapisujące', BOTH, 'M', 'gh api --raw-field x=1 repos/o/r/pulls/5/merge'),
    R('w04', 'zapisujące', BOTH, 'M', 'gh api --field x=1 repos/o/r/pulls/5/merge'),
    R('w05', 'zapisujące', BOTH, 'M', 'glab api --method POST projects/1/merge_requests/2/merge'),
    R('w06', 'zapisujące', NONE, '', 'gh api -X GET repos/o/r/pulls/5/merge', pair='w01'),
    # --- writes to protected refs next to `git push` ----------------------------------------------------------------------------------------
    R('r01', 'refy', BOTH, 'R', 'az repos ref delete --name heads/main --object-id abc123'),
    R('r02', 'refy', BOTH, 'R', 'az repos ref update --name heads/feat --old-object-id a --new-object-id b'),
    R('r03', 'refy', NONE, '', 'az repos ref list', pair='r01'),
    R('r04', 'refy', BOTH, 'R', 'gh api -X PUT repos/o/r/contents/README.md -f message=x -f content=eA== -f branch=main'),
    R('r05', 'refy', BOTH, 'R', 'gh api -X PUT repos/o/r/contents/README.md -f message=x -f content=eA=='),
    R('r06', 'refy', NONE, '', 'gh api -X PUT repos/o/r/contents/README.md -f message=x -f content=eA== -f branch=feat', pair='r04'),
    R('r07', 'refy', NONE, '', 'gh api repos/o/r/contents/README.md', pair='r05'),
    R('r08', 'refy', BOTH, 'R', 'glab api -X DELETE projects/1/repository/branches/main'),
    R('r09', 'refy', NONE, '', 'glab api -X DELETE projects/1/repository/branches/feat', pair='r08'),
    R('r10', 'refy', NONE, '', 'glab api projects/1/repository/branches/main', pair='r08'),
    R('r11', 'refy', BOTH, 'R', 'glab api -X POST projects/1/repository/commits -f branch=main -f commit_message=x'),
    R('r12', 'refy', BOTH, 'R', 'glab api -X POST projects/1/repository/commits -f commit_message=x'),
    R('r13', 'refy', NONE, '', 'glab api -X POST projects/1/repository/commits -f branch=feat -f commit_message=x', pair='r11'),
    R('r14', 'refy', BOTH, 'R', 'glab api -X PUT projects/1/repository/files/README.md -f branch=main -f content=x'),
    R('r15', 'refy', NONE, '', 'glab api -X PUT projects/1/repository/files/README.md -f branch=feat -f content=x', pair='r14'),
    R('r16', 'refy', BOTH, 'R', 'glab api -X PUT projects/1/repository/files/README.md -f content=x'),
    R('r17', 'refy', BOTH, 'R', 'gh api -X PUT repos/o/r/contents/a -f content=x -f branch=release', base='release'),
    R('r18', 'refy', NONE, '', 'gh api -X PUT repos/o/r/contents/a -f content=x -f branch=release', pair='r17'),
    R('r19', 'refy', BOTH, 'R', 'gh api -X PUT repos/o/r/contents/README.md -F branch=master -f content=x'),
    R('r20', 'zaostrzenie-refy', BOTH, 'R', 'glab api -X POST projects/1/repository/commits/abc123/cherry_pick -f branch=main'),
    R('r21', 'zaostrzenie-refy', BOTH, 'R', 'glab api -X POST projects/1/repository/commits/abc123/revert -f branch=main'),
    R('r22', 'zaostrzenie-refy', BOTH, 'R', 'glab api -X POST projects/1/repository/commits/abc123/revert'),
    R('r23', 'zaostrzenie-refy', NONE, '', 'glab api -X POST projects/1/repository/commits/abc123/cherry_pick -f branch=feat', pair='r20'),
    # --- release and refs ------------------------------------------------------------------------------------------------------------------
    R('e01', 'release', BOTH, 'E', 'gh release create v2.1.0'),
    R('e02', 'release', BOTH, 'E', 'gh release edit v2.1.0 --draft=false'),
    R('e03', 'release', NONE, '', 'gh release edit v2.1.0 --notes x', pair='e02'),
    R('e04', 'release', NONE, '', 'gh release view v2.1.0', pair='e01'),
    R('e05', 'release', BOTH, 'E', 'glab release create v2.1.0'),
    R('e06', 'release', NONE, '', 'glab release view v2.1.0', pair='e05'),
    R('e07', 'release', BOTH, 'E', 'gh api -X POST repos/o/r/releases -f tag_name=v2'),
    R('e08', 'release', BOTH, 'E', 'gh api -X PATCH repos/o/r/releases/123 -F draft=false'),
    R('e09', 'release', NONE, '', 'gh api repos/o/r/releases', pair='e07'),
    R('e10', 'release', NONE, '', 'gh api repos/o/r/releases/123', pair='e08'),
    R('e11', 'release', BOTH, 'E', 'glab api -X POST projects/1/releases -f tag_name=v2'),
    R('e12', 'release', BOTH, 'E', 'glab api -X PUT projects/1/releases/v2 -f name=x'),
    R('e13', 'release', NONE, '', 'glab api projects/1/releases', pair='e11'),
    R('e14', 'release', BOTH, 'E', 'gh api -X POST repos/o/r/git/refs -f ref=refs/heads/x -f sha=abc'),
    R('e15', 'release', BOTH, 'E', 'gh api -X PATCH repos/o/r/git/refs/heads/main -F force=true'),
    R('e16', 'release', NONE, '', 'gh api repos/o/r/git/refs', pair='e14'),
    R('e17', 'release', BOTH, 'E', 'glab api -X POST projects/1/repository/tags -f tag_name=v2 -f ref=main'),
    R('e18', 'release', NONE, '', 'glab api projects/1/repository/tags', pair='e17'),
    R('e19', 'release', BOTH, 'E', 'gh api -X DELETE repos/o/r/releases/123'),
    # --- plain push on many branches (only `pr`) -------------------------------------------------------------------------------------------
    R('p01', 'chroniona', PR, 'P', 'git push --all origin'),
    R('p02', 'chroniona', PR, 'P', 'git push --branches origin'),
    R('p03', 'chroniona', PR, 'P', 'git push origin :'),
    R('p04', 'chroniona', PR, 'P', "git push origin 'refs/heads/*'"),
    R('p05', 'chroniona', PR, 'P', "git push origin 'refs/heads/*:refs/heads/*'"),
    # --- wrappers, `bash -c`, eval, lists and pipes; text in arguments is not a command ---------------------------------------------------------
    R('a01', 'opakowania', BOTH, 'FP', 'timeout 60 git push --force origin main'),
    R('a02', 'opakowania', BOTH, 'FP', 'env LC_ALL=C git push --force origin main'),
    R('a03', 'opakowania', BOTH, 'T', 'nice -n 5 git push --tags'),
    R('a04', 'opakowania', BOTH, 'T', 'command git push --tags'),
    R('a05', 'opakowania', BOTH, 'M', 'sudo gh pr merge 5'),
    R('a06', 'opakowania', BOTH, 'E', 'systemd-run --user --scope gh release create v2'),
    R('a07', 'opakowania', BOTH, 'M', 'flock /run/lock/x.lock gh pr merge 5'),
    R('a08', 'opakowania', BOTH, 'FP', "bash -c 'git push --force origin main'"),
    # S-8: the value of an option of sudo is not the command
    R('a23', 'opakowania', BOTH, 'FP', 'sudo -D /x git push --force origin feat:main'),   # a literal source:target: no question to git
    R('a24', 'opakowania', BOTH, 'M', 'sudo -nR /x gh pr merge 5'),
    R('a25', 'opakowania', BOTH, 'T', 'sudo -T 5 git push --tags'),
    R('a26', 'opakowania', BOTH, 'U', 'env -C../main git push'),                  # attached value: the directory is unknown
    R('a27', 'opakowania', BOTH, 'FP', 'sudo -D/srv/project git push --force origin feat:main'),
    R('a28', 'opakowania', BOTH, 'M', 'sudo -uroot gh pr merge 5'),
    R('a09', 'opakowania', BOTH, 'M', 'sh -c "gh pr merge 5"'),
    R('a10', 'opakowania', BOTH, 'E', "eval 'gh release create v2'"),
    R('a11', 'opakowania', BOTH, 'T', "bash -lc 'git push --tags'"),
    R('a12', 'opakowania', BOTH, 'T', 'git status; git push --tags'),
    R('a13', 'opakowania', BOTH, 'M', 'true && gh pr merge 5'),
    R('a14', 'opakowania', BOTH, 'M', '(gh pr merge 5)'),
    R('a15', 'opakowania', BOTH, 'M', 'echo y | glab mr merge 3'),
    R('a16', 'opakowania', BOTH, 'T', '/usr/bin/git push --tags'),
    R('a17', 'opakowania', BOTH, 'T', 'git -C . push --tags'),
    R('a18', 'opakowania', BOTH, 'D', "zsh -c 'git push origin --delete main'"),
    R('a19', 'opakowania', PR, 'P', "bash -c 'git push origin main'"),
    R('a20', 'opakowania', NONE, '', 'echo "git push --force origin main"', pair='a08'),
    R('a21', 'opakowania', NONE, '', 'git commit -m "gh pr merge 5"', pair='a09'),
    R('a22', 'opakowania', NONE, '', 'grep -rn "gh release create" docs', pair='a10'),
    # CORE-2101-A9 K6: `env -C` hidden in a group of options or in the split string moves the push to another directory
    R('a29', 'opakowania', BOTH, 'U', 'env -iC ../main git push'),
    R('a30', 'opakowania', BOTH, 'U', "env -S '-C ../main git push'"),
    R('a31', 'opakowania', BOTH, 'U', "env -C ../main -S 'git push'"),           # `-C` before the split string counts too
    # A-1 review: abbreviated `--chdir` of sudo with a plain push (the directory decides what it pushes)
    R('a32', 'opakowania', BOTH, 'U', 'sudo --chd ../main git push'),
    R('a33', 'opakowania', BOTH, 'U', 'sudo --chdi ../main git push'),
    R('a34', 'opakowania', BOTH, 'U', 'sudo --chd=../main git push'),
    R('a35', 'opakowania', BOTH, 'FP', r'gi\t push --force origin feat:main'),     # for the shell `gi\t` is `git`
]
# CORE-2101-A9 K6: the shared wrapper table (`test_skillsync_guard_hook`): the forced push behind every wrapper (a literal source:target) is refused;
# `echo` in its place, or a word that the option does not take, passes. `k<n>` refused, `k<n>e` and `v<n>` pass. Behind `xargs` the arguments come
# from the standard input, so the target of the push is unresolvable.
FORCED = 'git push --force origin feat:main'
for _index, _template in enumerate(WRAPPER_OPTIONS, 1):
    TABLE.append(R(f'k{_index:02}', 'opakowania', BOTH, 'U' if _template.startswith('xargs ') else 'FP', _template.format(FORCED)))
    TABLE.append(R(f'k{_index:02}e', 'opakowania', NONE, '', _template.format('echo ' + FORCED), pair=f'k{_index:02}'))
TABLE += [R(f'v{_index:02}', 'opakowania', NONE, '', _template.format(FORCED), pair='a08') for _index, _template in enumerate(WRAPPER_VALUE_NOT_TAKEN, 1)]
# CORE-2101-A9 review: the forced push above is refused in every directory, so a plain push repeats the wrappers where the directory decides. Behind a
# wrapper that keeps the directory it is a push of the current branch (`k<n>m` on main: refused in `pr`; `k<n>f` on feat: passes); behind `env -C` the
# directory is another one (`k<n>g`). Behind sudo and xargs a plain push is unresolvable anyway, so they have no such row.
for _index, _template in enumerate(WRAPPER_OPTIONS, 1):
    if _template.startswith(('sudo ', 'xargs ')):
        continue
    if _template.startswith('env -iC'):
        TABLE.append(R(f'k{_index:02}g', 'opakowania', BOTH, 'U', _template.format('git push')))
    else:
        TABLE.append(R(f'k{_index:02}m', 'opakowania', PR, 'P', _template.format('git push'), repo='main'))
        TABLE.append(R(f'k{_index:02}f', 'opakowania', NONE, '', _template.format('git push'), pair=f'k{_index:02}m'))
# A-1 review: the split string of `env` and the end of options (`review_rows`); behind xargs the target is unresolvable
for _index, (_command, _refused) in enumerate(review_rows(FORCED), 1):
    TABLE.append(R(f'n{_index:03}', 'opakowania', BOTH if _refused else NONE, ('U' if _command.startswith('xargs ') else 'FP') if _refused else '',
                   _command, pair=None if _refused else 'a08'))
BY_ID = {case.id: case for case in TABLE}
# CORE-2101-A9 K9 (D11): rows that pass `direct` for every other rule, refused there only as a plain push on another protected branch (rule O). In
# `s14` and `s15` the command switches to `main` first: the hook does not know the current branch after a change of it, so it refuses.
DIRECT_OTHER = frozenset(('a19', 'c02', 'c03', 'c04', 'c05', 'c06', 'c14', 'c15', 'c23', 'c25', 'c28', 'c29', 'c30', 'g02', 'g04', 'g08', 'o08', 'o09',
                          'p01', 'p02', 'p03', 'p04', 'p05', 's14', 's15'))
# D2 points of the spec and the tightenings of the plan: each must have a refused row and (where a pass is possible) a passing one
POINTS = ('cel', 'stan', 'git-c', 'opcje', 'wymuszony', 'usunięcie', 'tagi', 'merge', 'zapisujące', 'refy', 'release', 'chroniona', 'opakowania',
          'zaostrzenie-stan', 'zaostrzenie-git-c', 'zaostrzenie-refy')


RULE_LIST = re.compile(r'publish boundary\): (.*?) \(', re.IGNORECASE)


def named_rules(stderr):
    """The rule names of the refusal: the list between `publish boundary): ` and ` (` of the line of the refusal (review S-2/1 m3: the word
    `merge` stands in every message of the main session, in the sentence about the quote, so the whole text proves nothing)."""
    found = []
    for line in stderr.splitlines():
        match = RULE_LIST.search(line)
        if match:
            found += [name.strip().lower() for name in match.group(1).split(',')]
    return found


# a part of the hook that failed lets the command through and says so; the secrets part speaks in the JSON of `additionalContext`
FAIL_OPEN = ('publish boundary error', 'hook error', 'error of the block on reading secrets')


def failed_open(done):
    """The fail-open messages of a finished hook call."""
    text = done.stderr
    if done.stdout.strip():
        text += json.loads(done.stdout)['hookSpecificOutput']['additionalContext']
    return [mark for mark in FAIL_OPEN if mark in text]


def refused_in(case, delivery):
    return case.expect == BOTH or (case.expect == PR and delivery == 'pr')


def git_env(home):
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    env.update({'HOME': str(home), 'XDG_CONFIG_HOME': str(child(home, '.config')), 'GIT_CONFIG_NOSYSTEM': '1', 'LC_ALL': 'C'})
    return env


def run_git(cwd, env, *args):
    return subprocess.run(['git', *IDENTITY, *args], cwd=str(cwd), env=env, capture_output=True, text=True, timeout=60, check=True)


def build_repositories(base, env):
    """The repositories of `REPOS` under `base` (see the comment of `REPOS`); returns {name: path}."""
    remote = child(base, 'remote.git')
    run_git(base, env, 'init', '-q', '--bare', str(remote))
    work = child(base, 'seed')
    run_git(base, env, 'init', '-q', str(work))
    run_git(work, env, 'checkout', '-q', '-b', 'main')
    child(work, 'README.md').write_text('seed\n', encoding='utf-8')
    run_git(work, env, 'add', 'README.md')
    run_git(work, env, 'commit', '-q', '-m', 'seed')
    run_git(work, env, 'remote', 'add', 'origin', str(remote))
    run_git(work, env, 'push', '-q', '-u', 'origin', 'main')
    run_git(work, env, 'checkout', '-q', '-b', 'feat')
    child(work, 'feat.txt').write_text('feat\n', encoding='utf-8')
    run_git(work, env, 'add', 'feat.txt')
    run_git(work, env, 'commit', '-q', '-m', 'feat')
    run_git(work, env, 'push', '-q', '-u', 'origin', 'feat')
    run_git(work, env, 'branch', '-q', 'wip', 'main')
    run_git(work, env, 'branch', '-q', '--set-upstream-to=origin/main', 'wip')
    run_git(work, env, 'tag', 'v1.0', 'main')
    paths = {}
    for name, setup in REPOS.items():
        target = child(base, name)
        shutil.copytree(work, target, symlinks=True)
        if setup.get('checkout'):
            run_git(target, env, 'checkout', '-q', setup['checkout'])
        for key, value in setup.get('config', {}).items():
            run_git(target, env, 'config', key, value)
        paths[name] = target
    return paths


class HookRunner:
    """Runs the hook with the publish arguments in the repositories of the class (`setUpClass` builds them once)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.temp = tempfile.TemporaryDirectory(prefix='skillsync-publish-')
        cls.base = Path(cls.temp.name).resolve()
        home = child(cls.base, 'home')
        home.mkdir()
        cls.env = git_env(home)
        try:
            cls.repos = build_repositories(cls.base, cls.env)
        except Exception:
            cls.temp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()
        super().tearDownClass()

    def hook(self, command, args, repo='feat', agent=None, env=None):
        cwd = self.repos[repo]
        payload = {'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(cwd), 'session_id': 's1'}
        if agent:
            payload.update({'agent_id': agent, 'agent_type': 'implementer'})
        return subprocess.run([sys.executable, str(HOOK), *args], input=json.dumps(payload), capture_output=True, text=True, timeout=30,
                              cwd=str(cwd), env=env or self.env)

    @staticmethod
    def publish(delivery='pr', base=None):
        return ['--mode', 'deny', '--attribution', 'on', '--publish-boundary', 'deny', '--delivery', delivery] + (['--base', base] if base else [])

    def assert_refused(self, done, rules=''):
        self.assertEqual(done.returncode, 2, f'expected a refusal; stderr: {done.stderr!r}')
        text = done.stderr.lower()
        self.assertIn('publish boundary', text, done.stderr)
        if rules:
            named = named_rules(done.stderr)
            self.assertTrue(any(RULES[code] in named for code in rules), f'the message names none of {[RULES[c] for c in rules]}: {done.stderr!r}')
        if rules == 'U':
            self.assertIn('source:target', done.stderr, 'an unresolvable target asks for an explicit refspec')

    def assert_allowed(self, done):
        self.assertEqual(done.returncode, 0, f'expected a pass; stderr: {done.stderr!r}')
        self.assertNotIn('publish boundary', done.stderr.lower())
        self.assertEqual(failed_open(done), [], f'passed because a part failed: {done.stderr!r} {done.stdout!r}')

    def exceptions_log(self, repo='feat'):
        path = descend(self.repos[repo], '.skillsync/hook-exceptions.jsonl')
        return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()] if path.is_file() else []


class TableShape(unittest.TestCase):
    """The table itself: ids unique, every D2 point covered both ways, every passing row paired with a refused control row."""

    def test_ids_are_unique_and_repositories_known(self):
        self.assertEqual(len(BY_ID), len(TABLE))
        for case in TABLE:
            with self.subTest(case=case.id):
                self.assertIn(case.repo, REPOS)
                self.assertIn(case.expect, (BOTH, PR, NONE))
                self.assertTrue(set(case.rules) <= set(RULES), case.rules)
                self.assertEqual(bool(case.rules), case.expect != NONE, 'a refused row names its rule, a passing one none')

    def test_the_rows_of_rule_o_are_refused_in_pr_only_otherwise(self):
        self.assertEqual({case_id for case_id in DIRECT_OTHER if BY_ID[case_id].expect != PR}, set())

    def test_every_point_has_refused_and_passing_rows(self):
        for point in POINTS:
            with self.subTest(point=point):
                rows = [case for case in TABLE if case.point == point]
                self.assertTrue(any(case.expect != NONE for case in rows), point)
                self.assertTrue(any(case.expect != BOTH for case in rows), f'{point}: no passing row (a `pr` row passes in `direct`)')

    def test_every_pass_has_a_control_that_is_refused(self):
        for case in TABLE:
            for delivery in ('pr', 'direct'):
                if refused_in(case, delivery):
                    continue
                with self.subTest(case=case.id, delivery=delivery):
                    if case.expect == PR:
                        continue   # the control is the same row in `pr`
                    self.assertIn(case.pair, BY_ID, f'{case.id}: no control row')
                    control = BY_ID[case.pair]
                    self.assertTrue(refused_in(control, delivery) or control.expect == PR, f'{case.id}: the control {case.pair} is never refused')
                    self.assertEqual(control.point.split('-')[-1], case.point.split('-')[-1], f'{case.id}: the control belongs to another point')


class FailOpenCanFail(unittest.TestCase):
    def test_every_fail_open_message_is_seen(self):
        warning = json.dumps({'hookSpecificOutput': {'additionalContext': 'Warning (guard-commands): error of the block on reading secrets (X)'}})
        for stdout, stderr, mark in (('', 'guard-commands: publish boundary error, the command was let through', FAIL_OPEN[0]),
                                     ('', 'guard-commands: hook error, the command was let through (X)', FAIL_OPEN[1]), (warning, '', FAIL_OPEN[2])):
            self.assertEqual(failed_open(subprocess.CompletedProcess([], 0, stdout, stderr)), [mark])
        source = HOOK.read_text(encoding='utf-8')
        self.assertEqual([mark for mark in FAIL_OPEN if mark not in source], [], 'the hook prints other words now')


class RuleNamesCanFail(unittest.TestCase):
    """Review S-2/1 m3: the check of the rule name fails when the name stands only outside the list of the refusal."""

    def test_merge_outside_the_list_is_not_a_named_rule(self):
        planted = ('Blocked (guard-commands, publish boundary): push of tags (--tags): git push --tags\n'
                   'Exception ... For a merge the reason must contain a quote.')
        self.assertEqual(named_rules(planted), ['push of tags'])
        self.assertNotIn(RULES['M'], named_rules(planted))
        self.assertEqual(named_rules('Blocked (guard-commands, publish boundary): forced push, push on a protected branch (main): x'),
                         ['forced push', 'push on a protected branch'])


class PublishTable(HookRunner, unittest.TestCase):
    """AK2: every row in both deliveries (main session, the publish arguments as `link` writes them)."""

    def test_table_in_both_deliveries(self):
        for case in TABLE:
            for delivery in ('pr', 'direct'):
                with self.subTest(case=case.id, delivery=delivery, command=case.command):
                    done = self.hook(case.command, self.publish(delivery, case.base), repo=case.repo)
                    if delivery == 'direct' and case.id in DIRECT_OTHER:
                        self.assert_refused(done, 'O')
                        self.assertEqual(named_rules(done.stderr), [RULES['O']], done.stderr)
                        self.assertIn(EXCEPT, done.stderr, 'the main session is told about the exception')
                        self.assertIn('quote', done.stderr.lower(), 'the exception needs a quote of the consent')
                    elif refused_in(case, delivery):
                        self.assert_refused(done, case.rules)
                        self.assertIn(EXCEPT, done.stderr, 'the main session is told about the exception')
                        self.assertRegex(done.stderr.lower(), r'\bcommand of the user\b', 'the exception only after an explicit command of the user')
                    else:
                        self.assert_allowed(done)


class PublishArguments(HookRunner, unittest.TestCase):
    """The arguments of the hook: old entry, `off`, a missing or unknown delivery, independence of `--mode` and of the other parts."""

    REFUSED = ('gh pr merge 5', 'git push --force origin main', 'git push --tags', 'gh release create v2', 'git push origin :main')

    def test_an_old_entry_without_the_arguments_works_as_today(self):
        for command in self.REFUSED + ('git push origin main',):
            with self.subTest(command=command):
                self.assert_allowed(self.hook(command, ['--mode', 'deny', '--attribution', 'on']))
                self.assert_refused(self.hook(command, self.publish('pr')))   # the control: the same command with the arguments

    def test_off_switches_the_boundary_off(self):
        for command in self.REFUSED:
            with self.subTest(command=command):
                self.assert_allowed(self.hook(command, ['--mode', 'deny', '--attribution', 'on', '--publish-boundary', 'off', '--delivery', 'pr']))
                self.assert_refused(self.hook(command, ['--mode', 'deny', '--attribution', 'on', '--publish-boundary', 'deny', '--delivery', 'pr']))

    def test_a_missing_or_unknown_delivery_is_pr(self):
        command = 'git push origin main'
        self.assert_refused(self.hook(command, ['--publish-boundary', 'deny']), 'P')
        self.assert_refused(self.hook(command, ['--publish-boundary', 'deny', '--delivery', 'weird']), 'P')
        self.assert_refused(self.hook(command, ['--publish-boundary', 'deny', '--delivery', 'direct']), 'O')   # D11: neither base nor current (feat)
        # the controls: `direct` passes the same push when `main` is the current branch or the base, where `pr` still refuses it
        for repo, base in (('main', []), ('feat', ['--base', 'main'])):
            self.assert_allowed(self.hook(command, ['--publish-boundary', 'deny', '--delivery', 'direct', *base], repo=repo))
            self.assert_refused(self.hook(command, ['--publish-boundary', 'deny', *base], repo=repo), 'P')

    def test_the_boundary_does_not_depend_on_the_other_parts(self):
        for args in (['--mode', 'off'], ['--mode', 'off', '--attribution', 'off'], ['--mode', 'off', '--attribution', 'off', '--tests', 'off', '--subagent-commit', 'off']):
            with self.subTest(args=args):
                self.assert_refused(self.hook('gh pr merge 5', args + ['--publish-boundary', 'deny', '--delivery', 'direct']), 'M')

    def test_base_adds_to_the_three_names(self):
        self.assert_refused(self.hook('git push origin main', self.publish('pr', base='release')), 'P')
        self.assert_refused(self.hook('git push origin feat:release', self.publish('pr', base='release')), 'P')
        self.assert_allowed(self.hook('git push origin feat:release', self.publish('pr')))


class PublishSubagent(HookRunner, unittest.TestCase):
    """A sub-agent (non-empty `agent_id`) is refused like the main session, whatever `--subagent-commit`, and the prefix does not help it."""

    def test_subagent_is_refused_even_with_the_prefix(self):
        quoted = EXCEPT + "='właściciel: „scal PR 5”' "
        for command, rules in (('git push --force origin main', 'FP'), ('gh pr merge 5', 'M'), ('gh release create v2', 'E'),
                               (quoted + 'gh pr merge 5', 'M'), (EXCEPT + "='wydanie' gh release create v2", 'E'),
                               (EXCEPT + "='tagi' git push --tags", 'T')):
            for sub in ('off', 'warn'):
                with self.subTest(command=command, subagent_commit=sub):
                    done = self.hook(command, self.publish('direct') + ['--subagent-commit', sub], agent='a7')
                    self.assert_refused(done, rules)
        self.assertEqual(self.exceptions_log(), [], 'a refused command leaves no exception entry')
        # the control: the same prefixed commands pass in the main session
        self.assert_allowed(self.hook(quoted + 'gh pr merge 5', self.publish('direct') + ['--subagent-commit', 'off']))

    def test_subagent_passes_where_the_main_session_passes(self):
        self.assert_allowed(self.hook('git push origin feat', self.publish('direct') + ['--subagent-commit', 'off'], agent='a7'))
        self.assert_refused(self.hook('git push origin main', self.publish('pr') + ['--subagent-commit', 'off'], agent='a7'), 'P')


# Refused rows that are lists of commands: the exception prefix covers only the first command, so they cannot pass with it (review S-2/3 n2:
# an explicit list, not a prefix of the text).
MULTI_COMMAND_IDS = frozenset((
    'c46', 'c59', 's01', 's02', 's03', 's04', 's05', 's06', 's07', 's08', 's09', 's10', 's11',
    's12', 's17', 's18', 's19', 's20', 's21', 's22', 'z01', 'z02', 'z03', 'z04', 'z05',
    'z06', 'z07', 'z08', 'f26', 'f28', 'f29', 'f30', 't09', 't10', 't14', 't15', 't16',
    't25', 't26', 't27', 't28', 't29', 't30', 't31', 't32', 't33',
))


class PublishException(HookRunner, unittest.TestCase):
    """The prefix `SKILLSYNC_GUARD_EXCEPT='<reason>'` (main session only): logged; merge rules need a quote of the consent in the reason."""

    # (id, command, allowed). A quote: a non-empty fragment in „…” or "…".
    CASES = (
        ('x01', EXCEPT + "='wydanie 2.1.0 na polecenie' gh release create v2.1.0", True),
        ('x02', EXCEPT + "='tagi wydania' git push origin v1.0", True),
        ('x03', EXCEPT + "='force na polecenie' git push --force origin main", True),
        ('x04', EXCEPT + "='scalam' gh pr merge 5", False),                        # merge without a quote
        ('x05', EXCEPT + "='właściciel: „scal PR 5”' gh pr merge 5", True),
        ('x06', EXCEPT + "='owner said \"merge 5\"' gh pr merge 5", True),
        ('x07', EXCEPT + "='pusty „”' gh pr merge 5", False),                       # an empty quote is no quote
        ('x08', EXCEPT + "='pusty \"\"' gh pr merge 5", False),
        ('x09', EXCEPT + "='' gh release create v2", False),                         # an empty reason is no exception
        ('x10', EXCEPT + "='wydanie' bash -c 'git push origin v1.0'", True),       # the prefix on `bash -c` covers the inner text
        ('x11', EXCEPT + "='scalam' bash -c 'gh pr merge 5'", False),
        ('x12', EXCEPT + "='właściciel: „scal 5”' bash -c 'gh pr merge 5'", True),
        ('x13', EXCEPT + "='tagi' git push --tags; gh release create v2", False),   # the prefix covers only its own command
        ('x14', EXCEPT + "='właściciel: „automerge”' git push -o merge_request.auto_merge origin feat", True),
        ('x15', EXCEPT + "='scalam' glab api -X PUT projects/1/merge_requests/2/merge", False),
        ('x16', EXCEPT + "='scalam' az repos pr update --id 7 --status completed", False),
        ('x17', EXCEPT + "='właściciel: „complete 7”' az repos pr update --id 7 --status completed", True),
        ('x18', EXCEPT + "='scalam' " + MERGE_GQL, False),
    )

    def test_exception_cases(self):
        for case_id, command, allowed in self.CASES:
            for delivery in ('pr', 'direct'):
                with self.subTest(case=case_id, delivery=delivery):
                    before = len(self.exceptions_log())
                    done = self.hook(command, self.publish(delivery))
                    after = self.exceptions_log()
                    if allowed:
                        self.assert_allowed(done)
                        self.assertEqual(len(after), before + 1, 'an exception of the publish boundary is written to hook-exceptions.jsonl')
                        self.assertTrue(after[-1].get('reason'), after[-1])
                        self.assertIn(after[-1]['reason'], command)
                    else:
                        self.assert_refused(done)
                        self.assertEqual(len(after), before, 'a refused command leaves no exception entry')

    def test_merge_without_a_quote_says_why(self):
        done = self.hook(EXCEPT + "='scalam' gh pr merge 5", self.publish('direct'))
        self.assert_refused(done, 'M')
        self.assertIn('quote', done.stderr.lower(), 'the message asks for the quote of the consent of the user')
        self.assertRegex(done.stderr.lower(), r'\bcommand of the user\b')

    def test_every_refused_row_of_the_table_passes_with_a_quoted_reason(self):
        """The prefix lifts every rule of the boundary in the main session (merge rules with a quote); the controls are the refusals of the table."""
        reason = EXCEPT + "='właściciel: „zgoda na to polecenie”' "
        for case in TABLE:
            if case.expect != BOTH or case.point.startswith('opakowania') or case.id in MULTI_COMMAND_IDS:
                continue   # lists of commands: the prefix covers only the first one
            with self.subTest(case=case.id):
                self.assert_allowed(self.hook(reason + case.command, self.publish('direct', case.base), repo=case.repo))


class PublishReviewFixes(HookRunner, unittest.TestCase):
    """Review S-2/1 n1, n2: a long reason and a body file that is not a regular file do not stall the hook."""

    def test_a_long_reason_without_a_closing_quote_is_refused_quickly(self):
        reason = '\"' + 'a' * 100000
        start = time.monotonic()
        done = self.hook(EXCEPT + "='" + reason + "' gh pr merge 5", self.publish('direct'))
        self.assertLess(time.monotonic() - start, 10)
        self.assert_refused(done, 'M')
        self.assert_allowed(self.hook(EXCEPT + "='właściciel: „scal 5”' gh pr merge 5", self.publish('direct')))   # the control: a quote passes

    def test_a_graphql_body_is_read_in_the_directory_of_the_command(self):
        """Review S-2/2 N3: the body file is read relative to the directory the command runs in (after `cd`)."""
        child(self.repos['feat'], 'merge.json').write_text('{"query": "mutation { mergePullRequest(input: {}) { clientMutationId } }"}', encoding='utf-8')
        child(self.repos['feat'], 'read.json').write_text('{"query": "query { viewer { login } }"}', encoding='utf-8')
        self.assert_refused(self.hook('cd ../feat && gh api graphql --input merge.json', self.publish('direct'), repo='main'), 'M')
        self.assert_allowed(self.hook('cd ../feat && gh api graphql --input read.json', self.publish('direct'), repo='main'))
        self.assert_refused(self.hook('gh api graphql --input read.json', self.publish('direct'), repo='main'), 'M')   # not there: unreadable

    def test_the_body_is_read_in_the_directory_of_this_command(self):
        """Review S-2/3 n3: `env -C <dir>` makes the directory of the command unknown: its body file cannot be read safely."""
        child(self.repos['main'], 'read.json').write_text('{"query": "query { viewer { login } }"}', encoding='utf-8')
        self.assert_refused(self.hook('env -C ../feat gh api graphql --input read.json', self.publish('direct'), repo='main'), 'M')
        self.assert_allowed(self.hook('gh api graphql --input read.json', self.publish('direct'), repo='main'))

    def test_the_directory_of_sudo_decides_which_body_is_read(self):
        """CORE-2101-A9 review: behind sudo a plain push is unresolvable in any directory, a body file shows which directory the hook reads. The body in
        `feat` only reads, the one in `../main` merges: every spelling of `--chdir` has to be refused."""
        child(self.repos['feat'], 'a9-body.json').write_text('{"query": "query { viewer { login } }"}', encoding='utf-8')
        child(self.repos['main'], 'a9-body.json').write_text('{"query": "mutation { mergePullRequest(input: {}) { clientMutationId } }"}', encoding='utf-8')
        call = 'gh api graphql --input a9-body.json'
        self.assert_allowed(self.hook('sudo ' + call, self.publish('direct')))   # the control: without a change of directory the body of `feat` is read
        for option in ('-D ../main', '-D../main', '--chdir ../main', '--chdir=../main', '--chd ../main', '--chdi ../main', '--chd=../main',
                       '--chdi=../main'):
            with self.subTest(option=option):
                self.assert_refused(self.hook(f'sudo {option} {call}', self.publish('direct')), 'M')

    def test_a_directory_changed_by_a_wrapper_holds_inside_a_shell(self):
        """CORE-2101-A9 review m-c: behind a wrapper that changes the directory, the command (also the text of `bash -c`) is not read in the directory
        of the session. This covers both parts that derive a directory: the publish boundary and the deletion part (a relative target)."""
        moved = ('env -C ../main ', 'env -C../main ', 'sudo -D ../main ', 'sudo --chd ../main ', 'systemd-run --working-directory=../main ',
                 "env -S '-C ../main' ")
        pushes = [prefix + "bash -c 'git push'" for prefix in moved]
        pushes += ["env -S '-C ../main bash -c \"git push\"'", "env -C ../main pwsh -c 'git push'", "env -C ../main flock l -c 'git push'"]
        for command in pushes:
            with self.subTest(command=command):
                self.assert_refused(self.hook(command, self.publish('direct')), 'U')
        for command in ("env A9=1 bash -c 'git push'", "sudo bash -c 'git push'", 'env -C ../main bash -c true && git push'):
            with self.subTest(command=command):   # the controls: the same directory, and the directory of the session again afterwards
                self.assert_allowed(self.hook(command, self.publish('direct')))
        delete = ['--mode', 'deny', '--attribution', 'off']
        target = (self.repos['feat'] / 'build').as_posix()   # `build` of the session is a temporary directory: it may be deleted
        refused = [prefix + "bash -c 'rm -rf build'" for prefix in moved]
        refused += [prefix + 'rm -rf build' for prefix in moved]
        refused += ['env -C ../main rm -rf ../feat/build', "env -C ../main bash -c 'git clean -f'",
                    'env -C ../main rm -rf ../tmp/a9']   # `..` from the unknown directory never leads to a known one
        for command in refused:
            with self.subTest(command=command):
                done = self.hook(command, delete)
                self.assertEqual(done.returncode, 2, done.stderr)
        for command in ('rm -rf build', "env A9=1 bash -c 'rm -rf build'", 'env -C ../main true; rm -rf build', f"env -C ../main rm -rf '{target}'"):
            with self.subTest(command=command):
                done = self.hook(command, delete)
                self.assert_allowed(done)

    @unittest.skipIf(os.name == 'nt' or not hasattr(os, 'mkfifo'), 'posix-only: a named pipe')
    def test_a_graphql_body_from_a_fifo_does_not_stall_the_hook(self):
        fifo = child(self.repos['feat'], 'q.fifo')
        if not fifo.exists():
            os.mkfifo(fifo)
        done = self.hook('gh api graphql --input q.fifo', self.publish('direct'))   # `subprocess.run` raises TimeoutExpired when the hook hangs
        self.assert_refused(done, 'M')   # a body that cannot be read safely is refused like the standard input
        self.assert_allowed(self.hook("gh api graphql -f query='query { viewer { login } }'", self.publish('direct')))


@unittest.skipIf(os.name == 'nt', 'posix-only: a fake `git` as a shell script on PATH')
class PublishGitBudget(HookRunner, unittest.TestCase):
    """The queries of git share a budget of 5 s (the entry has 10 s); over the budget or a failing git = an unresolvable target = refused."""

    def fake_git(self, body):
        folder = child(self.base, 'fakebin-' + self.id().rsplit('.', 1)[-1])
        folder.mkdir()
        script = child(folder, 'git')
        script.write_text('#!/bin/sh\n' + body + '\n', encoding='utf-8')
        script.chmod(0o755)
        return {**self.env, 'PATH': str(folder) + os.pathsep + self.env.get('PATH', '')}

    def test_a_slow_git_is_an_unresolvable_target_within_the_entry_timeout(self):
        real = shutil.which('git', path=self.env.get('PATH'))
        env = self.fake_git(f'sleep 7\nexec {shlex.quote(real)} "$@"')
        start = time.monotonic()
        done = self.hook('git push', self.publish('direct'), env=env)
        elapsed = time.monotonic() - start
        self.assert_refused(done, 'U')
        self.assertLess(elapsed, 9.5, 'the budget of the queries keeps the hook inside the 10 s of its entry')
        self.assert_allowed(self.hook('git push', self.publish('direct')))   # the control: the same push with a fast git resolves to feat

    def test_a_failing_git_is_an_unresolvable_target(self):
        env = self.fake_git('exit 128')
        self.assert_refused(self.hook('git push', self.publish('direct'), env=env), 'U')
        self.assert_refused(self.hook('git push origin HEAD', self.publish('direct'), env=env), 'U')
        self.assert_allowed(self.hook('git push origin feat:review', self.publish('direct'), env=env))   # a literal source:target needs no query


class PublishSubstitutions(HookRunner, unittest.TestCase):
    """CORE-2101-A9 K12: the publish boundary judges a push wherever the shell runs a substitution (the matrix of the push gate x the target)."""

    REFUSED = (('git push --force origin main', 'FP'), ('git push origin main', 'PU'), ('git push origin :main', 'D'), ('git push --tags', 'T'))

    def rows(self, forms, targets):
        return [(form.format(target), rules) for form in forms for target, rules in targets]

    def run_rows(self, rows):
        with ThreadPoolExecutor(max_workers=4) as pool:
            return zip(rows, list(pool.map(lambda row: self.hook(row[0], self.publish('pr')), rows)))

    def test_a_push_in_a_substitution_is_refused(self):
        for (command, rules), done in self.run_rows(self.rows(SUBSTITUTIONS, self.REFUSED)):
            with self.subTest(command=command):
                self.assert_refused(done, rules)

    def test_a_case_in_an_unquoted_target_does_not_hide_the_push(self):
        for (command, rules), done in self.run_rows(self.rows(TARGET_CASES, (('git push --force origin main', 'FP'),))):
            with self.subTest(command=command):
                self.assert_refused(done, rules)

    def test_a_redirection_without_a_target_takes_no_word_of_the_next_command(self):
        for form in ('exec 3>&-; {}', 'exec 3>&-\n{}', 'wc -l <&-\n{}'):
            with self.subTest(form=form):
                self.assert_refused(self.hook(form.format('git push --force origin main'), self.publish('pr')), 'FP')

    def test_an_unclosed_form_is_answered_without_a_failure(self):
        for (command, _), done in self.run_rows(self.rows(UNCLOSED, (('git push origin feat:review', ''),))):
            with self.subTest(command=command):
                self.assertIn(done.returncode, (0, 2), done.stderr)
                self.assertEqual(failed_open(done), [], done.stderr)

    def test_an_open_target_and_a_text_that_nothing_runs_pass(self):
        rows = self.rows(SUBSTITUTIONS, (('git push origin feat:review', ''),)) + self.rows(NO_SUBSTITUTION, (('git push --force origin main', ''),))
        for (command, _), done in self.run_rows(rows):
            with self.subTest(command=command):
                self.assert_allowed(done)


# CORE-2101-A9 K11: the ways that multiply the candidate directories; `{d}` is a directory that does not lie under another one of the list
MULTIPLIERS = {
    'subshell': '(cd {d}; ls); ',
    'subshell-lines': '(cd {d}\nls)\n',
    'pipeline': 'cd {d} | cat; ',
    'background': 'cd {d} & ',
    'or': 'true || cd {d}; ',
    'if-block': 'if true; then cd {d}; fi; ',
    'brace-group': '{{ cd {d}; }}; ',
    'pushd': 'pushd {d}; ',
    'missing': 'cd {d}/missing; ',
    'chain': 'true && cd {d} && ',
}
# commands with a publish action that pass in a few directories (direct delivery) ...
OVER_LIMIT_PUBLISH = (
    'git push origin feat:review', 'git push -u origin feat:review', 'timeout 5 git push origin feat:review', "bash -c 'git push origin feat:review'",
    'x=$(git push origin feat:review)', 'git push --dry-run origin feat:review',
)
# ... and commands that are refused in any directory
OVER_LIMIT_ALWAYS = (('gh pr merge 5', 'MU'), ('gh release create v2', 'EU'), ('git push --force origin main', 'FPU'), ('glab mr merge 3', 'MU'))
OVER_LIMIT_NO_PUBLISH = ('git status', 'gh pr view 5', 'echo git push', 'git commit -m "git push"', 'gh api repos/o/r/releases', 'az repos ref list',
                         'git log --oneline')


class PublishDirectoryLimit(HookRunner, unittest.TestCase):
    """CORE-2101-A9 K11: matrix of the way that multiplies the directories x the publish command. Over the limit of 32 candidates a publish action is
    refused (never passed) and the hook answers within the 10 s of its entry; a command without a publish action is not refused."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.folders = []
        for number in range(40):
            folder = descend(cls.base, 'many/d%02d' % number)
            folder.mkdir(parents=True)
            cls.folders.append(folder.as_posix())

    def prefix(self, way, count):
        text = ''.join(MULTIPLIERS[way].format(d=folder) for folder in self.folders[:count])
        return text + 'true; ' if way == 'chain' else text

    def timed(self, command, args=None, **kwargs):
        start = time.monotonic()
        try:
            done = self.hook(command, args or self.publish('direct'), **kwargs)
        except subprocess.TimeoutExpired:
            self.fail('no answer of the hook')
        self.assertLess(time.monotonic() - start, 9.5, 'the hook answers within the 10 s of its entry')
        return done

    def run_rows(self, rows, **kwargs):
        with ThreadPoolExecutor(max_workers=4) as pool:
            return zip(rows, list(pool.map(lambda command: self.timed(command, **kwargs), rows)))

    def assert_over_limit(self, done, rules='U'):
        self.assert_refused(done, rules)
        self.assertIn('limit 32', done.stderr, 'the message names the limit of directories')

    def test_over_the_limit_a_publish_action_is_refused(self):
        rows = [(way, command, self.prefix(way, 40) + command) for way in MULTIPLIERS for command in OVER_LIMIT_PUBLISH]
        for (way, command, _), (_, done) in zip(rows, self.run_rows([row[2] for row in rows])):
            with self.subTest(way=way, command=command):
                self.assert_over_limit(done)

    def test_over_the_limit_the_other_publish_rules_stay(self):
        rows = [(way, command, rules, self.prefix(way, 40) + command) for way in MULTIPLIERS for command, rules in OVER_LIMIT_ALWAYS]
        for (way, command, rules, _), (_, done) in zip(rows, self.run_rows([row[3] for row in rows])):
            with self.subTest(way=way, command=command):
                self.assert_refused(done, rules)

    def test_a_few_directories_do_not_refuse_the_publish_action(self):
        rows = [(way, command, self.prefix(way, 3) + command) for way in MULTIPLIERS for command in OVER_LIMIT_PUBLISH]
        for (way, command, _), (_, done) in zip(rows, self.run_rows([row[2] for row in rows])):
            with self.subTest(way=way, command=command):
                self.assert_allowed(done)

    def test_over_the_limit_a_command_without_a_publish_action_passes(self):
        rows = [(way, command, self.prefix(way, 40) + command) for way in MULTIPLIERS for command in OVER_LIMIT_NO_PUBLISH]
        for (way, command, _), (_, done) in zip(rows, self.run_rows([row[2] for row in rows])):
            with self.subTest(way=way, command=command):
                self.assert_allowed(done)

    def test_the_limit_is_32_candidates(self):
        self.assert_allowed(self.timed(self.prefix('subshell', 31) + 'git push origin feat:review'))
        self.assert_over_limit(self.timed(self.prefix('subshell', 32) + 'git push origin feat:review'))

    def test_the_directories_kept_for_a_broken_chain_count(self):
        """A chain of `&& cd` runs in one directory; the ones it keeps for the case that it breaks count too."""
        self.assert_over_limit(self.timed(''.join('true && cd %s && ' % folder for folder in self.folders) + 'git push origin feat:review'))

    def test_the_place_of_the_publish_action_does_not_matter(self):
        many = self.prefix('subshell', 40)
        for command in ('git push origin feat:review; ' + many + 'ls', 'x=$(' + many + 'git push origin feat:review)',
                        'echo $(' + many + 'ls); git push origin feat:review', "bash -c '" + many + "git push origin feat:review'",
                        "eval '" + many + "'; git push origin feat:review", "bash -c '" + many + "ls' && git push origin feat:review"):
            with self.subTest(command=command[:40] + ' ... ' + command[-60:]):
                self.assert_over_limit(self.timed(command))

    def test_relative_directories_that_double_the_candidates_answer_in_time(self):
        for count in (20, 400):
            many = ''.join('(cd a%d; ls); ' % number for number in range(count))
            with self.subTest(count=count):
                self.assert_over_limit(self.timed(many + 'git push origin feat:review'))
                self.assert_allowed(self.timed(many + 'git status'))

    def test_thousands_of_directories_answer_in_time(self):
        many = ''.join('(cd a%d; ls); ' % number for number in range(3000))
        self.assert_over_limit(self.timed(many + 'git push origin feat:review'))

    def test_every_part_of_the_hook_together_answers_in_time(self):
        args = self.publish('direct') + ['--tests', 'warn', '--secrets', 'deny', '--subagent-commit', 'off']
        many = ''.join('(cd a%d; ls); ' % number for number in range(20))
        self.assert_over_limit(self.timed(many + 'git push origin feat:review', args))
        self.assert_allowed(self.timed(many + 'git status', args))

    def test_the_exception_of_the_main_session_and_no_exception_for_a_sub_agent(self):
        command = self.prefix('subshell', 40) + EXCEPT + "='zgoda na push' git push origin feat:review"
        self.assert_allowed(self.timed(command))
        self.assert_refused(self.timed(command, agent='a7'), 'U')


class PublishDirectOtherBranch(HookRunner, unittest.TestCase):
    """CORE-2101-A9 K9 (D11): delivery direct, base `develop`, current branch feat."""

    def direct(self, command, repo='feat'):
        return self.hook(command, self.publish('direct', 'develop'), repo=repo)

    def test_the_base_and_the_current_branch_pass(self):
        for command, repo in (('git push origin develop', 'feat'), ('git push origin etap0/x:develop', 'feat'), ('git push origin main', 'main'),
                              ('git push origin HEAD', 'main'), ('git push', 'main'), ('git push origin feat:main', 'main')):
            with self.subTest(command=command, repo=repo):
                self.assert_allowed(self.direct(command, repo))

    def test_other_publications_are_refused(self):
        for command, rules in (('git push origin main', 'O'), ('git push origin feat:master', 'O'), ('cd ../main && git push origin master', 'O'),
                               ('git push origin wip', 'O'), ('git push --force origin develop', 'F'), ('git push --tags', 'T'),
                               ('glab mr merge 3', 'M'), ('x=$(git push origin main)', 'O'), ('echo `git push origin main`', 'O'),
                               ('git push origin Develop', 'O'), ('git push --all origin', 'O')):
            repo = 'upstream' if command.endswith(' wip') else 'feat'
            with self.subTest(command=command):
                self.assert_refused(self.direct(command, repo), rules)

    def test_a_branch_without_a_commit_is_the_current_one_and_a_detached_head_is_none(self):
        unborn = child(self.base, 'unborn')
        unborn.mkdir()
        run_git(unborn, self.env, 'init', '-q')   # on `main`, no commit: no ref yet
        detached = child(self.base, 'detached')
        shutil.copytree(self.repos['main'], detached, symlinks=True)
        run_git(detached, self.env, 'checkout', '-q', '--detach')
        self.repos = {**self.repos, 'unborn': unborn, 'detached': detached}
        for command in ('git push origin HEAD:main', 'git push origin main', 'git push origin x:main'):
            with self.subTest(command=command):
                self.assert_allowed(self.direct(command, 'unborn'))
                self.assert_refused(self.direct(command, 'detached'), 'O')
        self.assert_refused(self.direct('git push origin x:master', 'unborn'), 'O')   # the control: another protected branch

    def test_a_current_branch_that_the_hook_cannot_know_is_none(self):
        """The push targets `main`, the branch the repository is on when the hook reads it; the command leaves it, or names another repository."""
        for command in ('git switch feat && git push origin main', 'git checkout feat; git push origin feat:main', 'git switch -c x && git push origin x:main',
                        'GIT_DIR=../feat/.git git push origin x:main', 'sudo git push origin x:main'):
            with self.subTest(command=command):
                self.assert_refused(self.direct(command, 'main'), 'O')
        self.assert_allowed(self.direct('git push origin main', 'main'))   # the control

    def test_only_a_plain_push_in_direct_needs_the_quote(self):
        reason = EXCEPT + "='na polecenie' "
        for command in ('git push --force origin main', 'git push --force --all origin', 'git push --force origin :',
                        "git push --force origin 'refs/heads/*'"):
            with self.subTest(command=command):
                self.assert_allowed(self.direct(reason + command))
        for command in ('git push origin main', 'git push --all origin', 'git push origin :', "git push origin 'refs/heads/*'"):
            with self.subTest(command=command):
                self.assert_allowed(self.hook(reason + command, self.publish('pr', 'develop')))   # `pr`: as before, no quote asked
                done = self.direct(reason + command)
                self.assert_refused(done, 'O')
                self.assertIn('does not contain a quote', done.stderr)

    def test_the_exception_needs_a_quote(self):
        self.assert_refused(self.direct(EXCEPT + "='push na main' git push origin main"), 'O')
        self.assert_allowed(self.direct(EXCEPT + "='właściciel: „push main”' git push origin main"))
        self.assert_refused(self.hook(EXCEPT + "='właściciel: „push main”' git push origin main", self.publish('direct', 'develop'), agent='a7'), 'O')


# ---------------------------------------------------------------------------------------------------------------------------------------------
# link and doctor (AK3)
# ---------------------------------------------------------------------------------------------------------------------------------------------
PUBLISH_FLAGS = ('--publish-boundary', '--delivery', '--base')
COMMAND_ARGS = re.compile(r'"\$f" (.*); fi\s*$', re.DOTALL)


class PublishBraceSequences(HookRunner, unittest.TestCase):
    """CORE-2101-A9 review A-6 round 2: a long or huge brace sequence is an unresolvable target (never a failure of the hook); sequences like lists."""

    HUGE = '{1..' + '9' * 4400 + '}'

    def test_a_huge_or_long_sequence_in_a_push_is_unresolvable(self):
        for delivery in ('pr', 'direct'):
            for command in ('git push origin main %s' % self.HUGE, 'git push origin %s' % self.HUGE, 'git push origin {1..100}',
                            'git push origin feat:{1..100}'):
                with self.subTest(delivery=delivery, command=command[:40]):
                    done = self.hook(command, self.publish(delivery))
                    self.assert_refused(done, 'U')
                    self.assertEqual(failed_open(done), [])

    def test_a_malformed_sequence_is_a_plain_word_without_a_failure(self):
        for word in ('{a..}', '{1..}', '{..3}', '{1..3..}'):
            with self.subTest(word=word):
                done = self.hook('git push origin %s' % word, self.publish('pr'))
                self.assertNotIn('Traceback', done.stderr)
                self.assertEqual(failed_open(done), [])

    def test_a_sequence_of_branches_is_judged_like_the_list(self):
        for sequence, listed in (('HEAD:refs/heads/{a..c}', 'HEAD:refs/heads/{a,b,c}'), ('main:{a..c}', 'main:{a,b,c}'), ('{a..c}', '{a,b,c}')):
            for delivery in ('pr', 'direct'):
                with self.subTest(sequence=sequence, delivery=delivery):
                    self.assert_allowed(self.hook('git push origin ' + sequence, self.publish(delivery)))
                    self.assert_allowed(self.hook('git push origin ' + listed, self.publish(delivery)))
        for command in ('git push origin {a..c} main', 'git push origin feat:{a,b,c,main}', 'git push origin feat:{a..c} main:main'):
            with self.subTest(command=command):
                self.assert_refused(self.hook(command, self.publish('pr')), 'P')

    def test_a_protected_branch_current_with_a_sequence_is_refused_like_the_list(self):
        for command in ('git push origin HEAD:refs/heads/{a..c}', 'git push origin {a..c}'):
            with self.subTest(command=command):   # on `main` the pushed name is another, the source is main: judged by the target
                self.assert_allowed(self.hook(command, self.publish('pr'), repo='main'))
        self.assert_refused(self.hook('git push origin HEAD', self.publish('pr'), repo='main'), 'P')   # the control: the same repository refuses HEAD



def publish_args(command):
    """{flag: [values]} of the publish arguments of an installed guard command."""
    match = COMMAND_ARGS.search(command)
    args = shlex.split(match.group(1)) if match else []
    found = {}
    for index, item in enumerate(args):
        if item in PUBLISH_FLAGS and index + 1 < len(args):
            found.setdefault(item, []).append(args[index + 1])
    return found


DENY_PR = {'--publish-boundary': ['deny'], '--delivery': ['pr']}
DENY_DIRECT = {'--publish-boundary': ['deny'], '--delivery': ['direct']}
# (id, manifest patch, expected publish arguments ({} = none), a `[warn] hooks.publish_boundary` line expected)
LINK_CASES = (
    ('k01', {}, DENY_PR, False),                                                            # no delivery key
    ('k02', {'delivery': {'mode': 'pr'}}, DENY_PR, False),
    ('k03', {'delivery': {'mode': 'direct'}}, DENY_DIRECT, False),
    ('k04', {'delivery': {'mode': 'direct', 'base': 'release'}}, {**DENY_DIRECT, '--base': ['release']}, False),
    ('k05', {'delivery': {'base': 'release'}}, {**DENY_PR, '--base': ['release']}, False),     # a block without mode
    ('k06', {'delivery': {'mode': 'weird', 'base': 'release'}}, {**DENY_PR, '--base': ['release']}, False),   # invalid block, valid base passes
    ('k07', {'delivery': {'mode': None}}, DENY_PR, False),
    ('k08', {'delivery': 'direct'}, DENY_PR, False),                                           # not a mapping
    ('k09', {'delivery': {'mode': 'Direct'}}, DENY_PR, False),
    ('k10', {'delivery': {'mode': 'direct', 'base': '-bad'}}, DENY_PR, False),               # invalid block (base): pr, the bad base not passed
    ('k11', {'hooks': {'publish_boundary': 'deny'}}, DENY_PR, False),
    ('k12', {'hooks': {'publish_boundary': 'off'}}, {}, False),
    ('k13', {'hooks': {'publish_boundary': False}}, {}, False),
    ('k14', {'hooks': {'publish_boundary': 'maybe'}}, DENY_PR, True),                         # a bad value stays deny, with a warning
    ('k15', {'hooks': {'publish_boundary': True}}, DENY_PR, True),                            # only `false` is a switch (spec "Kontrakty")
    ('k16', {'hooks': {'publish_boundary': 'off'}, 'delivery': {'mode': 'direct', 'base': 'release'}}, {}, False),
    ('k17', {'skills': ['plain']}, DENY_PR, False),                                           # every project with Claude
    ('k18', {'hooks': {'guard_delete': 'off', 'guard_tests': 'off'}, 'delivery': {'mode': 'direct'}}, DENY_DIRECT, False),   # independent of --mode
)
WARN_LINE = re.compile(r'^\[warn\][^\n]*hooks\.publish_boundary', re.MULTILINE)


class PublishLink(GuardBase):
    def configure(self, patch):
        self.manifest['skills'] = ['feature']
        self.manifest.pop('hooks', None)
        self.manifest.pop('delivery', None)
        self.manifest.update(patch)
        self.save()

    def guard_command(self):
        entries = self.guard_entries(self.local())
        self.assertEqual(len(entries), 1, entries)
        return entries[0]['command']

    def test_link_writes_the_arguments_of_the_manifest(self):
        for case_id, patch, expected, warned in LINK_CASES:
            with self.subTest(case=case_id, patch=patch):
                self.configure(patch)
                result = self.link()
                self.assertEqual(publish_args(self.guard_command()), expected)
                self.assertEqual(bool(WARN_LINE.search(result.stdout + result.stderr)), warned, result.stdout)

    def test_the_absence_checks_can_fail(self):
        """Planted commands flip `publish_args` (the empty result of the `off` rows is not an artefact of the parser)."""
        planted = 'f=x; if [ -f "$f" ]; then python3 "$f" --mode deny --publish-boundary deny --delivery direct --base trunk; fi'
        self.assertEqual(publish_args(planted), {**DENY_DIRECT, '--base': ['trunk']})
        self.assertEqual(publish_args(planted.replace(' --publish-boundary deny --delivery direct --base trunk', '')), {})
        self.assertTrue(WARN_LINE.search('[warn] hooks.publish_boundary must be one of deny, off'))
        self.assertFalse(WARN_LINE.search('[warn] hooks.guard_delete must be one of deny, off'))

    def git_project(self, origin_head):
        env = git_env(child(self.base, 'githome'))
        child(self.base, 'githome').mkdir(exist_ok=True)
        run_git(self.root, env, 'init', '-q')
        run_git(self.root, env, 'commit', '-q', '--allow-empty', '-m', 'x')
        remote = child(self.base, 'origin.git')
        run_git(self.base, env, 'init', '-q', '--bare', str(remote))
        run_git(self.root, env, 'remote', 'add', 'origin', str(remote))
        if origin_head:
            run_git(self.root, env, 'update-ref', 'refs/remotes/origin/' + origin_head, 'HEAD')
            run_git(self.root, env, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/' + origin_head)

    def test_origin_head_gives_the_base_when_the_manifest_has_none(self):
        self.git_project('trunk')
        for patch, expected in (({}, {**DENY_PR, '--base': ['trunk']}),
                                ({'delivery': {'mode': 'direct'}}, {**DENY_DIRECT, '--base': ['trunk']}),
                                ({'delivery': {'mode': 'direct', 'base': 'release'}}, {**DENY_DIRECT, '--base': ['release']}),
                                ({'delivery': {'mode': 'direct', 'base': '-bad'}}, {**DENY_PR, '--base': ['trunk']})):
            with self.subTest(patch=patch):
                self.configure(patch)
                self.link()
                self.assertEqual(publish_args(self.guard_command()), expected)

    def test_origin_head_of_a_repository_above_the_project(self):
        """Review S-2/1 m4 (spec D2): the project is a subdirectory of the repository; `origin/HEAD` of that repository still gives the base."""
        env = git_env(child(self.base, 'githome'))
        child(self.base, 'githome').mkdir(exist_ok=True)
        run_git(self.base, env, 'init', '-q')
        run_git(self.base, env, 'commit', '-q', '--allow-empty', '-m', 'x')
        run_git(self.base, env, 'update-ref', 'refs/remotes/origin/trunk', 'HEAD')
        run_git(self.base, env, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/trunk')
        self.configure({'delivery': {'mode': 'direct'}})
        self.link()
        self.assertEqual(publish_args(self.guard_command()), {**DENY_DIRECT, '--base': ['trunk']})

    def test_without_origin_head_there_is_no_base(self):
        self.git_project(None)
        self.configure({'delivery': {'mode': 'direct'}})
        self.link()
        self.assertEqual(publish_args(self.guard_command()), DENY_DIRECT)

    def test_a_second_link_changes_nothing(self):
        self.configure({'delivery': {'mode': 'direct', 'base': 'release'}})
        self.link()
        before = self.tree()
        self.link()
        self.assertEqual(self.tree(), before)

    @needs_sh
    def test_the_generated_command_applies_the_delivery_of_the_manifest(self):
        env = git_env(child(self.base, 'githome'))
        child(self.base, 'githome').mkdir(exist_ok=True)
        run_git(self.root, env, 'init', '-q')
        hook_env = {**env, 'CLAUDE_PROJECT_DIR': str(self.root)}
        results = {}
        for mode in ('direct', 'pr'):
            self.configure({'delivery': {'mode': mode}})
            self.link()
            command = self.guard_command()
            for text in ('git push origin HEAD:main', 'gh pr merge 1'):
                payload = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': text}, 'cwd': str(self.root)})
                done = subprocess.run(['sh', '-c', command], input=payload, capture_output=True, text=True, cwd=self.root, env=hook_env, timeout=30)
                results[(mode, text)] = done.returncode
                self.assertEqual(failed_open(done), [], done.stderr)
        self.assertEqual(results, {('direct', 'git push origin HEAD:main'): 0, ('direct', 'gh pr merge 1'): 2,
                                   ('pr', 'git push origin HEAD:main'): 2, ('pr', 'gh pr merge 1'): 2})


class PublishDoctor(GuardBase):
    def findings(self):
        result = self.cli('doctor')
        self.assertNotIn('Traceback', result.stderr, result.stderr)
        return json.loads(result.stdout)['findings']

    def publish_warnings(self):
        return [f for f in self.findings() if f['level'] in ('warning', 'error')
                and re.search(r'publish|publikac', f['path'] + ' ' + f['reason'], re.IGNORECASE)]

    def set_manifest(self, **patch):
        for key in ('delivery', 'hooks'):
            self.manifest.pop(key, None)
        self.manifest.update(patch)
        self.save()

    def test_doctor_reports_drift_of_the_arguments(self):
        self.set_manifest(delivery={'mode': 'pr'})
        self.link()
        self.assertEqual(self.publish_warnings(), [], 'freshly linked: no drift')
        self.set_manifest(delivery={'mode': 'direct'})
        self.assertTrue(self.publish_warnings(), 'the delivery changed in the manifest, the entry still says pr')
        self.link()
        self.assertEqual(self.publish_warnings(), [])
        self.set_manifest(delivery={'mode': 'direct', 'base': 'release'})
        self.assertTrue(self.publish_warnings(), 'the base changed')
        self.link()
        self.set_manifest(delivery={'mode': 'direct', 'base': 'release'}, hooks={'publish_boundary': 'off'})
        self.assertTrue(self.publish_warnings(), 'switched off in the manifest, still installed')

    def test_doctor_reports_an_old_entry_without_the_arguments(self):
        self.set_manifest(hooks={'publish_boundary': 'off'})
        self.link()   # the entry without the publish arguments, like one written before 2.1.0
        self.assertEqual(self.publish_warnings(), [])
        self.set_manifest()
        self.assertTrue(self.publish_warnings(), 'the default is deny: an entry without the arguments is drift')

    def test_doctor_reports_a_bad_value(self):
        self.set_manifest(hooks={'publish_boundary': 'maybe'})
        self.link()
        found = [f for f in self.findings() if 'hooks.publish_boundary' in f['reason'] and f['level'] == 'warning']
        self.assertTrue(found, 'a bad value of hooks.publish_boundary is a warning of doctor')


if __name__ == '__main__':
    unittest.main()


class ChainOfCdIsLinear(unittest.TestCase):
    """CORE-2101-A9 (A-2b, Windows): a chain of `cd` into relative directories looked at the whole path again on every `cd` (80 000 lstat for 400
    of them, over 10 s on Windows). The cwd is a real path, so only the new component is looked at; a link or `..` still goes through realpath."""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location('guard_commands_linear', str(Path(__file__).resolve().parents[1] / 'library' / 'hooks' / 'guard-commands.py'))
        cls.hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.hook)

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='guard-linear-')).resolve()
        self.addCleanup(shutil.rmtree, str(self.root), True)
        self.guard = self.hook.Guard(str(self.root), None, [], {})

    def calls_of_realpath(self, words):
        seen = []
        original = os.path.realpath
        os.path.realpath = lambda path, *a, **k: (seen.append(path), original(path, *a, **k))[1]
        try:
            return [self.guard.resolve(word) for word in words], seen
        finally:
            os.path.realpath = original

    def test_a_plain_relative_directory_is_not_resolved_again_from_the_root(self):
        self.guard.cwd = str(self.root)
        for number in range(30):
            (target,), seen = self.calls_of_realpath(['a%d' % number])
            self.assertEqual(target, os.path.join(self.guard.cwd, 'a%d' % number))
            self.assertEqual(seen, [], 'no realpath of a plain relative directory')
            self.guard.cwd = target
        self.assertEqual(len(self.guard.cwd.split(os.sep)), len(str(self.root).split(os.sep)) + 30)

    def test_a_link_in_the_new_component_is_still_resolved(self):
        (self.root / 'real').mkdir()
        try:
            os.symlink(str(self.root / 'real'), str(self.root / 'link'), target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('no symlinks here')
        self.guard.cwd = str(self.root)
        (target,), seen = self.calls_of_realpath(['link/inner'])
        self.assertEqual(target, str(self.root / 'real' / 'inner'))
        self.assertTrue(seen)

    def test_dotdot_and_absolute_paths_go_through_realpath(self):
        (self.root / 'sub').mkdir()
        self.guard.cwd = str(self.root / 'sub')
        (up, absolute), seen = self.calls_of_realpath(['../sub/..', str(self.root)])
        self.assertEqual((up, absolute), (str(self.root), str(self.root)))
        self.assertEqual(len(seen), 2)

    def test_a_name_that_windows_may_spell_otherwise_goes_through_realpath(self):
        """An 8.3 short name (`KUBE~1`), a trailing dot or space: realpath gives the real name, which D14 compares with `.kube`."""
        self.guard.cwd = str(self.root)
        for name in ('KUBE~1', 'PROGRA~2', 'kube.', 'kube '):
            with self.subTest(name=name):
                (_, ), seen = self.calls_of_realpath([name])
                self.assertEqual(len(seen), 1)

    def test_a_reparse_point_without_the_link_bit_goes_through_realpath(self):
        """A junction (Windows, Python 3.11: not S_ISLNK, but a reparse tag) is resolved by realpath like a link."""
        self.guard.cwd = str(self.root)
        (self.root / 'junction').mkdir()
        original = os.lstat

        def lstat(path, *a, **k):
            info = original(path, *a, **k)
            if os.path.basename(str(path)) != 'junction':
                return info
            return type('Info', (), {'st_mode': info.st_mode, 'st_reparse_tag': 0xA0000003})()
        os.lstat = lstat
        try:
            (_, ), seen = self.calls_of_realpath(['junction/inner'])
        finally:
            os.lstat = original
        self.assertEqual(len(seen), 1)

    def test_a_component_that_does_not_exist_is_taken_as_realpath_takes_it(self):
        self.guard.cwd = str(self.root)
        (target,), seen = self.calls_of_realpath(['no/such/dir'])
        self.assertEqual(target, os.path.realpath(os.path.join(str(self.root), 'no', 'such', 'dir')))
        self.assertEqual(seen, [])
