"""CORE-2120-RMASK, step P1, K5: the memory of `common.secrets_scope()` (one string is masked once in a scope).

The memory lives and dies with the scope, serves only the list of secrets of the scope of this thread and only plain `str`, and never
holds the result of another function (`_redact_html`, `redact_markdown_source`) under the key of a string. `milestone_cli.mask` shares it.

"Computed" is observed as a call of `common._mask_text` with the string. Secrets are set through `os.environ`; every value is composed at
run time, no literal that looks like a secret stands in this file.
"""
import contextvars
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import redact_reference as frozen  # noqa: E402
from skillsync_workflow import common, milestone_cli  # noqa: E402

FIRST = 'Rm5' + 'kTq8' + 'Wz3n'
SECOND = 'Bd7' + 'pLx2' + 'Vc9s'
FIRST_NAME = 'FIRST_' + 'TOKEN'
SECOND_NAME = 'SECOND_' + 'TOKEN'
MASK = '[REDACTED]'
HEAD, TAIL = FIRST[:6], FIRST[6:]


class Lookalike(str):
    """A subclass of `str`: not a plain string, so never served by the memory."""


class ScopeCase(unittest.TestCase):
    """An environment with nothing but the variables of the test and no config of this machine."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patcher = mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': os.path.join(directory.name, 'absent.yaml')}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ[FIRST_NAME] = FIRST

    def counting(self):
        return mock.patch.object(common, '_mask_text', wraps=common._mask_text)

    @staticmethod
    def computed(spy, text):
        """How many times `text` itself was masked."""
        return sum(1 for call in spy.call_args_list if call.args[0] == text)

    def in_thread(self, function):
        """The result of `function` in a new thread that inherits the context of this one (`-X thread_inherit_context`, done by hand)."""
        results, errors = [], []

        def work():
            try:
                results.append(function())
            except BaseException as error:   # handed to the test thread
                errors.append(error)

        context = contextvars.copy_context()
        thread = threading.Thread(target=context.run, args=(work,))
        thread.start()
        thread.join(30)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        return results[0]


class TheMemoryEndsWithItsScope(ScopeCase):
    TEXT = f'a {FIRST} b {SECOND} c'

    def test_two_scopes_with_other_secrets_give_the_results_of_their_own(self):
        with common.secrets_scope():
            self.assertEqual(common.redact(self.TEXT), f'a {MASK} b {SECOND} c')
            self.assertEqual(common.redact(self.TEXT), f'a {MASK} b {SECOND} c')
        del os.environ[FIRST_NAME]
        os.environ[SECOND_NAME] = SECOND
        with common.secrets_scope():
            self.assertEqual(common.redact(self.TEXT), f'a {FIRST} b {MASK} c')
            self.assertEqual(milestone_cli.mask(self.TEXT), f'a {FIRST} b {MASK} c')
        self.assertEqual(common.redact(self.TEXT), f'a {FIRST} b {MASK} c')

    def test_an_inner_scope_has_its_own_memory_and_the_outer_one_keeps_its_own(self):
        with common.secrets_scope():
            outer = common.redact(self.TEXT)
            os.environ[SECOND_NAME] = SECOND
            with common.secrets_scope():
                self.assertEqual(common.redact(self.TEXT), f'a {MASK} b {MASK} c')
            self.assertEqual(common.redact(self.TEXT), outer)
        self.assertEqual(outer, f'a {MASK} b {SECOND} c')

    def check_dropped(self, scope):
        # the list holds the secrets of the environment: a failure names the part, never prints it
        self.assertEqual(len(scope), 3)
        self.assertTrue(scope[1] is None, "the list of the scope is kept after the exit")
        self.assertTrue(scope[2] is None, "the memory of the scope is kept after the exit")

    def test_the_list_and_the_memory_are_dropped_at_the_exit(self):
        # the shape `[thread, secrets, memory]` is the contract: a copy of the context kept from inside must not keep the masked texts alive
        with common.secrets_scope():
            scope = common._SECRETS_SCOPE.get()
            common.redact(self.TEXT)
        self.check_dropped(scope)

    def test_the_list_and_the_memory_are_dropped_after_an_exception_too(self):
        with self.assertRaises(KeyError):
            with common.secrets_scope():
                scope = common._SECRETS_SCOPE.get()
                common.redact(self.TEXT)
                raise KeyError('boom')
        self.check_dropped(scope)


class OutsideAScopeThereIsNoMemory(ScopeCase):
    def samples(self):
        return (f'a {FIRST} b', 'nothing to hide', 'pass' + f'word={SECOND}', f'<p>{HEAD}<b>{TAIL}</b></p>',
                {'html': f'<p>{HEAD}<b>{TAIL}</b></p>', 'text': [f'a {FIRST}', (FIRST,)], FIRST: 1})

    def test_the_result_is_the_one_of_the_frozen_copy(self):
        for value in self.samples():
            with self.subTest(value=type(value).__name__):
                expected = frozen.redact(value, [FIRST])
                self.assertEqual(common.redact(value), expected)
                self.assertEqual(milestone_cli.mask(value), expected)

    def test_every_call_computes(self):
        text = f'a {FIRST} b'
        with self.counting() as spy:
            self.assertEqual(common.redact(text), f'a {MASK} b')
            self.assertEqual(common.redact(text), f'a {MASK} b')
        self.assertEqual(self.computed(spy, text), 2)

    def test_a_change_of_the_environment_is_seen_by_the_next_call(self):
        text = f'a {FIRST} b'
        self.assertEqual(common.redact(text), f'a {MASK} b')
        del os.environ[FIRST_NAME]
        self.assertEqual(common.redact(text), text)

    def test_nothing_is_left_of_a_closed_scope(self):
        text = f'a {FIRST} b'
        with common.secrets_scope():
            common.redact(text)
            context = contextvars.copy_context()
        del os.environ[FIRST_NAME]
        self.assertEqual(common.redact(text), text)
        self.assertEqual(context.run(common.redact, text), text)

    def test_the_mask_of_the_milestones_still_computes_a_string_once(self):
        text = f'a {FIRST} b'
        with self.counting() as spy:
            self.assertEqual(milestone_cli.mask([text, text, (text,)]), [f'a {MASK} b', f'a {MASK} b', (f'a {MASK} b',)])
        self.assertEqual(self.computed(spy, text), 1)


class InsideAScopeTheResultIsTheOneOfTheFrozenCopy(ScopeCase):
    """The first call computes, the second is served by the memory: both give the text of the frozen copy."""

    def strings(self):
        return (f'a {FIRST} b', 'nothing to hide', 'pass' + f'word={SECOND}', f'<p>{HEAD}<b>{TAIL}</b></p>',
                f'a {HEAD}\u200b{TAIL} b', 'pass' + f'\u200bword={SECOND}', f'za\u017c\u00f3\u0142\u0107\u200b {FIRST}')

    def test_strings_computed_and_remembered(self):
        for value in self.strings():
            expected = frozen.redact(value, [FIRST])
            with self.subTest(value=ascii(value[:8])), common.secrets_scope(), self.counting() as spy:
                self.assertEqual(common.redact(value), expected)
                calls = spy.call_count
                self.assertGreater(calls, 0)
                self.assertEqual(common.redact(value), expected)
                self.assertEqual(milestone_cli.mask(value), expected)
                self.assertEqual(spy.call_count, calls)

    def test_a_tree_of_all_of_them(self):
        tree = {'html': f'<p>{HEAD}<b>{TAIL}</b></p>', 'text': [*self.strings(), (FIRST,)], FIRST: 1}
        expected = frozen.redact(tree, [FIRST])
        with common.secrets_scope():
            for function in (common.redact, common.redact, milestone_cli.mask):
                self.assertEqual(function(tree), expected)


class TheListOfTheScopeCannotBeChanged(ScopeCase):
    """The memory is bound to the list by identity, so a change of the list in place would leave texts masked with the old secrets."""

    TEXT = f'a {SECOND} b'

    def test_the_secrets_of_the_scope_are_a_tuple(self):
        with common.secrets_scope():
            secrets = common.masking_secrets()
            self.assertTrue(isinstance(secrets, tuple), 'the secrets of the scope are not a tuple')
            with self.assertRaises(AttributeError):
                secrets.append(SECOND)

    def test_no_secret_can_be_added_behind_the_memory(self):
        with common.secrets_scope():
            self.assertEqual(common.redact(self.TEXT), self.TEXT)
            try:
                common.masking_secrets().append(SECOND)
            except AttributeError:
                pass
            # the answer is the one for the secrets `redact` says it masks with
            self.assertEqual(common.redact(self.TEXT), frozen.redact(self.TEXT, list(common.masking_secrets())))


class TheMemoryWorks(ScopeCase):
    TEXT = f'a {FIRST} b'

    def test_the_second_call_does_not_compute_again(self):
        with common.secrets_scope(), self.counting() as spy:
            self.assertEqual(common.redact(self.TEXT), f'a {MASK} b')
            self.assertEqual(common.redact(self.TEXT), f'a {MASK} b')
        self.assertEqual(self.computed(spy, self.TEXT), 1)

    def test_a_string_is_computed_once_wherever_it_stands(self):
        with common.secrets_scope(), self.counting() as spy:
            common.redact(self.TEXT)
            shown = common.redact({'k': self.TEXT, 'list': [self.TEXT, (self.TEXT,)], self.TEXT: 1})
        self.assertEqual(shown, {'k': f'a {MASK} b', 'list': [f'a {MASK} b', (f'a {MASK} b',)], f'a {MASK} b': 1})
        self.assertEqual(self.computed(spy, self.TEXT), 1)

    def test_the_key_is_the_whole_string(self):
        common_part = 'x' * 5000
        first, second = f'{common_part} {FIRST} one', f'{common_part} {FIRST} two'
        with common.secrets_scope():
            self.assertEqual(common.redact(first), f'{common_part} {MASK} one')
            self.assertEqual(common.redact(second), f'{common_part} {MASK} two')

    def test_a_string_with_nothing_to_hide_and_an_empty_one_are_remembered_too(self):
        with common.secrets_scope(), self.counting() as spy:
            for text in ('nothing to hide', ''):
                self.assertEqual((common.redact(text), common.redact(text)), (text, text))
        self.assertEqual((self.computed(spy, 'nothing to hide'), self.computed(spy, '')), (1, 1))


class TheMemoryIsNotUsed(ScopeCase):
    """Negative controls: another list of secrets, another thread, a subclass of `str`."""

    TEXT = f'a {FIRST} b'

    def test_an_equal_list_that_is_not_the_list_of_the_scope_computes(self):
        with common.secrets_scope(), self.counting() as spy:
            common.redact(self.TEXT)
            other = list(common.masking_secrets())
            self.assertFalse(other is common.masking_secrets(), 'the copy is the list of the scope')
            self.assertEqual(common._redact(self.TEXT, other), f'a {MASK} b')
        self.assertEqual(self.computed(spy, self.TEXT), 2)

    def test_another_list_gets_its_own_result(self):
        with common.secrets_scope():
            common.redact(self.TEXT)
            self.assertEqual(common._redact(self.TEXT, []), self.TEXT)

    def test_the_result_of_another_list_is_not_remembered(self):
        with common.secrets_scope():
            self.assertEqual(common._redact(self.TEXT, []), self.TEXT)
            self.assertEqual(common.redact(self.TEXT), f'a {MASK} b')

    def test_a_thread_with_the_inherited_context_computes_even_with_the_list_of_the_scope(self):
        with common.secrets_scope(), self.counting() as spy:
            common.redact(self.TEXT)
            secrets = common.masking_secrets()
            self.assertEqual(self.in_thread(lambda: common._redact(self.TEXT, secrets)), f'a {MASK} b')
        self.assertEqual(self.computed(spy, self.TEXT), 2)

    def test_a_thread_does_not_write_into_the_memory(self):
        with common.secrets_scope(), self.counting() as spy:
            secrets = common.masking_secrets()
            self.in_thread(lambda: common._redact(self.TEXT, secrets))
            common.redact(self.TEXT)
        self.assertEqual(self.computed(spy, self.TEXT), 2)

    def test_a_thread_with_the_inherited_context_reads_the_environment_fresh(self):
        text = f'a {SECOND} b'
        with common.secrets_scope():
            self.assertEqual(common.redact(text), text)
            os.environ[SECOND_NAME] = SECOND
            self.assertEqual(self.in_thread(lambda: common.redact(text)), f'a {MASK} b')
            self.assertEqual(self.in_thread(lambda: milestone_cli.mask(text)), f'a {MASK} b')
            self.assertEqual(common.redact(text), text)

    def test_a_subclass_of_str_is_not_served_from_the_memory(self):
        with common.secrets_scope(), self.counting() as spy:
            common.redact(self.TEXT)
            self.assertEqual(common.redact(Lookalike(self.TEXT)), f'a {MASK} b')
        self.assertEqual(self.computed(spy, self.TEXT), 2)

    def test_a_subclass_of_str_is_not_remembered(self):
        with common.secrets_scope(), self.counting() as spy:
            common.redact(Lookalike(self.TEXT))
            common.redact(Lookalike(self.TEXT))
            common.redact(self.TEXT)
        self.assertEqual(self.computed(spy, self.TEXT), 3)


class HtmlAndTextKeepTheirOwnResults(ScopeCase):
    """One string, two functions: `_redact_html` also sees a secret that the markup splits, `redact` of the same string does not."""

    TEXT = f'<p>{HEAD}<b>{TAIL}</b></p><p>{FIRST}</p>'

    def expected(self):
        as_text, as_html = common.redact(self.TEXT), common._redact_html(self.TEXT, common.masking_secrets())
        # the premise of the tests below: the two results differ
        self.assertEqual(as_text, f'<p>{HEAD}<b>{TAIL}</b></p><p>{MASK}</p>')
        self.assertNotEqual(as_html, as_text)
        self.assertNotIn(HEAD, as_html)
        return as_text, as_html

    def test_html_first_then_the_string(self):
        as_text, as_html = self.expected()
        with common.secrets_scope():
            self.assertEqual(common._redact_html(self.TEXT, common.masking_secrets()), as_html)
            self.assertEqual(common.redact(self.TEXT), as_text)

    def test_the_string_first_then_html(self):
        as_text, as_html = self.expected()
        with common.secrets_scope():
            self.assertEqual(common.redact(self.TEXT), as_text)
            self.assertEqual(common._redact_html(self.TEXT, common.masking_secrets()), as_html)

    def test_both_fields_of_a_tree_in_both_orders(self):
        as_text, as_html = self.expected()
        for tree in ({'bodyHtml': self.TEXT, 'body': self.TEXT}, {'body': self.TEXT, 'bodyHtml': self.TEXT}):
            for name, function in (('redact', common.redact), ('mask', milestone_cli.mask)):
                with self.subTest(order=list(tree), function=name), common.secrets_scope():
                    self.assertEqual(function(tree), {'body': as_text, 'bodyHtml': as_html})


class MarkdownSourceKeepsItsOwnResult(ScopeCase):
    """`redact_markdown_source` sees a secret split by a mark of Markdown, `redact` of the same string does not."""

    TEXT = f'a {HEAD}**{TAIL} b'
    AS_SOURCE = f'a {MASK} b'

    def test_the_source_before_and_after_the_string(self):
        with common.secrets_scope():
            self.assertEqual(common.redact_markdown_source(self.TEXT), self.AS_SOURCE)
            self.assertEqual(common.redact(self.TEXT), self.TEXT)
            self.assertEqual(common.redact_markdown_source(self.TEXT), self.AS_SOURCE)

    def test_the_string_before_the_source(self):
        with common.secrets_scope():
            self.assertEqual(common.redact(self.TEXT), self.TEXT)
            self.assertEqual(common.redact_markdown_source(self.TEXT), self.AS_SOURCE)
            self.assertEqual(common.redact(self.TEXT), self.TEXT)


class TheMaskOfTheMilestonesSharesTheMemory(ScopeCase):
    TEXT = f'a {FIRST} b'

    def test_the_result_is_the_same_inside_as_outside(self):
        tree = {'k': [self.TEXT, (self.TEXT,)], FIRST: f'<p>{FIRST}</p>', 'bodyHtml': f'<p>{HEAD}<b>{TAIL}</b></p>', 'n': 1}
        outside = milestone_cli.mask(tree)
        with common.secrets_scope():
            self.assertEqual(milestone_cli.mask(tree), outside)
            self.assertEqual(milestone_cli.mask(tree), outside)
        self.assertNotIn(FIRST, repr(outside))

    def test_a_subclass_of_str_next_to_its_string_is_computed_on_its_own(self):
        # in a scope the memory of the scope is the only one: a local memory of `mask` would serve the subclass the result of the string
        items = [self.TEXT, Lookalike(self.TEXT)]
        outside = milestone_cli.mask(items)
        with common.secrets_scope(), self.counting() as spy:
            self.assertEqual(milestone_cli.mask(items), outside)
        self.assertEqual(outside, [f'a {MASK} b', f'a {MASK} b'])
        self.assertEqual(self.computed(spy, self.TEXT), 2)

    def test_a_string_computed_by_redact_is_not_computed_again(self):
        with common.secrets_scope(), self.counting() as spy:
            common.redact(self.TEXT)
            self.assertEqual(milestone_cli.mask({'k': self.TEXT}), {'k': f'a {MASK} b'})
        self.assertEqual(self.computed(spy, self.TEXT), 1)

    def test_a_string_computed_by_the_mask_is_not_computed_again(self):
        with common.secrets_scope(), self.counting() as spy:
            milestone_cli.mask(self.TEXT)
            self.assertEqual(milestone_cli.mask(self.TEXT), f'a {MASK} b')
            self.assertEqual(common.redact(self.TEXT), f'a {MASK} b')
        self.assertEqual(self.computed(spy, self.TEXT), 1)


if __name__ == '__main__':
    unittest.main()
