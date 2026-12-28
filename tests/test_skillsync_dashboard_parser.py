"""Segments of a checkpoint (`;` outside brackets), the `‖` separator and `run.parseWarnings` (STATUS-160-A, P8)."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from skillsync_workflow import plan_fresh  # noqa: E402
from skillsync_workflow.dashboard import core as dashboard

REPORTED = ("w toku: F0.2 (kontrakty; testy), implementer: F1.1, F1.3 (opis; dalej), F1.4; "
            "zrobione: F0.1 (a; b); czeka: GO plan (spec; plan)")


class SplitSegments(unittest.TestCase):
    def test_semicolon_inside_brackets_does_not_end_a_segment(self):
        self.assertEqual(dashboard.split_segments("a (x; y); b [p; q]; c {r; s}"), ["a (x; y)", " b [p; q]", " c {r; s}"])

    def test_unbalanced_bracket_falls_back_to_every_semicolon(self):
        self.assertEqual(dashboard.split_segments("a (x; y; z"), ["a (x", " y", " z"])

    def test_text_without_brackets_splits_as_before(self):
        self.assertEqual(dashboard.split_segments("w toku: F1.1; czeka: nic"), ["w toku: F1.1", " czeka: nic"])
        self.assertEqual(dashboard.split_segments("bez średnika"), ["bez średnika"])


class IdsWithBracketedSemicolons(unittest.TestCase):
    def test_reported_example_keeps_the_ids_after_the_bracket(self):
        self.assertEqual(dashboard.ids_in_progress(REPORTED), ["F0.2", "F1.3", "F1.4"])
        self.assertEqual(dashboard.ids_reported_done(REPORTED), ["F0.1"])

    def test_wait_and_eta_survive_brackets(self):
        self.assertEqual(dashboard.wait_marker(REPORTED), "GO plan (spec; plan)")
        self.assertEqual(dashboard.parse_eta("eta: bieg (a; b) do 17:30; w toku: F1.1"), ("bieg (a; b)", "17:30"))

    def test_old_checkpoints_without_brackets_read_as_before(self):
        self.assertEqual(dashboard.ids_in_progress("zrobione: F0.2; w toku: F1.1 i F1.2"), ["F1.1", "F1.2"])
        self.assertEqual(dashboard.ids_in_progress("w toku: F1.1; F1.2"), ["F1.1"])
        self.assertIsNone(dashboard.ids_in_progress("restart sesji"))
        self.assertIsNone(dashboard.wait_marker("w toku: F1.1; czeka: nic"))

    def test_unbalanced_bracket_reads_as_before(self):
        self.assertEqual(dashboard.ids_in_progress("w toku: F1.1 (a; F1.2"), ["F1.1"])
        self.assertEqual(dashboard.wait_marker("w toku: F1.1 (a; czeka: GO plan"), "GO plan")


class DoubleBarSeparator(unittest.TestCase):
    def test_double_bar_and_pipes_join_step_ids(self):
        self.assertEqual(dashboard.ids_in_progress("w toku: F1.1 ‖ F1.2"), ["F1.1", "F1.2"])
        self.assertEqual(dashboard.ids_in_progress("w toku: F1.1||F1.2, F1.3"), ["F1.1", "F1.2", "F1.3"])
        self.assertEqual(dashboard.ids_in_progress("w toku: F1.1 / F1.2 + F1.3 & F1.4"), ["F1.1", "F1.2", "F1.3", "F1.4"])


class ParseWarnings(unittest.TestCase):
    def test_element_without_leading_id_and_a_later_id_are_reported(self):
        found = dashboard.report_warnings("w toku: implementer: F1.2, F1.5 opis + F1.6, F1.7 (po F1.6)")
        self.assertEqual([(w["segment"], w["reason"], w["fragment"]) for w in found],
                         [("w toku", "no-step-id", "implementer: F1.2"), ("w toku", "later-id", "F1.5 opis + F1.6")])

    def test_unclosed_bracket_is_reported_instead_of_losing_ids_silently(self):
        text = "w toku: F1.1 (a; b, F1.2; ryzyko: brak"
        self.assertEqual(dashboard.ids_in_progress(text), ["F1.1"])   # the fallback split still loses F1.2 ...
        self.assertEqual(dashboard.report_warnings(text),   # ... and now says so
                         [{"segment": "raport", "segmentCode": "report", "fragment": "F1.1 (a; b, F1.2; ryzyko: brak", "reason": "unbalanced-bracket"}])

    def test_every_warning_has_a_segment_code_beside_the_unchanged_segment(self):
        cases = (
            ("w toku: opis; zrobione: opis", [("w toku", "in-progress"), ("zrobione", "done")]),
            ("in progress: prose; done: prose", [("w toku", "in-progress"), ("zrobione", "done")]),   # the English keywords give the same values
            ("czeka: GO plan (spec; plan", [("raport", "report")]),
        )
        for text, want in cases:
            with self.subTest(text=text):
                self.assertEqual([(w["segment"], w["segmentCode"]) for w in dashboard.report_warnings(text)], want)

    def test_unclosed_bracket_in_any_segment_and_kind_is_reported_once(self):
        for text in ("zrobione: F0.1 [a; b; w toku: F1.1", "czeka: GO plan (spec; trwa: plan", "w toku: F1.1 {x; F1.2 (y; z"):
            with self.subTest(text=text):
                found = [w for w in dashboard.report_warnings(text) if w["reason"] == "unbalanced-bracket"]
                self.assertEqual(len(found), 1)

    def test_fragment_is_redacted_and_cut(self):
        found = dashboard.report_warnings("w toku: F1.1 (" + "słowo " * 40)
        self.assertEqual(len(found[0]["fragment"]), dashboard.PARSE_WARNING_FRAGMENT)
        found = dashboard.report_warnings("w toku: F1.1 (password=hunter2hunter2; F1.2")
        self.assertNotIn("hunter2", found[0]["fragment"])
        self.assertIn("[REDACTED]", found[0]["fragment"])

    def test_a_secret_before_the_cut_is_masked_in_every_reason(self):
        """The text is masked as a whole BEFORE a fragment is cut out of it: the key (`password:`) may lie before the cut."""
        cases = (
            "w toku: F1.1; password: hunter2hunter2 (a; F1.2",   # unbalanced-bracket
            "w toku: F1.1; token: abcdefgh12 (x; F1.2",
            "w toku: F1.1, password: hunter2hunter2, y",   # no-step-id: the key is its own element
            "w toku: F1.1 opis authorization: Bearer hunter2hunter2 i F1.2",   # later-id
            "zrobione: F0.1, password: hunter2hunter2 (a; b",
        )
        for text in cases:
            with self.subTest(text=text):
                found = dashboard.report_warnings(text)
                self.assertTrue(found)
                for warning in found:
                    self.assertNotIn("hunter2", warning["fragment"])
                    self.assertNotIn("abcdefgh12", warning["fragment"])
        self.assertIn("[REDACTED]", dashboard.report_warnings(cases[0])[0]["fragment"])

    def test_an_environment_secret_is_masked_even_when_it_holds_a_separator(self):
        with mock.patch.dict(os.environ, {"MY_SERVICE_TOKEN": "zq9x,wv8y;ut7s (rp6"}):
            for text in ("w toku: F1.1 (a; b, zq9x,wv8y;ut7s (rp6, F1.2", "w toku: F1.1, zq9x,wv8y;ut7s (rp6, y"):
                with self.subTest(text=text):
                    for warning in dashboard.report_warnings(text):
                        for part in ("zq9x", "wv8y", "ut7s", "rp6"):
                            self.assertNotIn(part, warning["fragment"])

    def test_balanced_lines_give_no_unbalanced_warning(self):
        for text in (REPORTED, "w toku: F1.1 (a; b), F1.2; ryzyko: brak", "a) b) 1) lista", "w toku: F1.1 ((a; b); c), F1.2"):
            with self.subTest(text=text):
                self.assertEqual([w for w in dashboard.report_warnings(text) if w["reason"] == "unbalanced-bracket"], [])

    def test_unclosed_bracket_start_agrees_with_the_fallback_split(self):
        for text in ("a (x; y", "a (x); b", "a ((x); y", "a) (b; c", "a [x; {y}", "", "bez nawiasu; dwa"):
            with self.subTest(text=text):
                self.assertEqual(dashboard.unclosed_bracket_start(text) is None, dashboard.split_top_level(text, ";", balanced=True) is not None)

    def test_clean_lists_and_nothing_values_give_no_warning(self):
        for text in ("w toku: F1.1, F1.2 (opis; dalej)", "w toku: nic; zrobione: brak", "zrobione: -", "restart sesji"):
            with self.subTest(text=text):
                self.assertEqual(dashboard.report_warnings(text), [])

    def test_fragment_is_cut_and_whitespace_collapsed(self):
        found = dashboard.report_warnings("zrobione: " + "słowo   " * 40)
        self.assertEqual(found[0]["segment"], "zrobione")
        self.assertEqual(len(found[0]["fragment"]), dashboard.PARSE_WARNING_FRAGMENT)
        self.assertNotIn("  ", found[0]["fragment"])

    def test_run_warnings_are_the_newest_ten_with_times(self):
        items = [{"time": f"10:{i:02d}", "text": f"w toku: opis{i}"} for i in range(15)]
        found = dashboard.checkpoint_warnings(items)
        self.assertEqual(len(found), dashboard.PARSE_WARNING_LIMIT)
        self.assertEqual(found[0]["time"], "10:14")
        self.assertEqual(dashboard.checkpoint_warnings([{"time": "09:00", "text": "w toku: F1.1"}]), [])


class CheckpointLineShapes(unittest.TestCase):
    """CORE-2600-PROGRESSPARSE: agents write the date before the time or leave the bullet out; such lines vanished without a word."""

    READ = ('- 09:10 w toku: F1.1',
            '- 2026-11-29 09:11 w toku: F1.1',
            '* 2026-11-29 09:12:33 w toku: F1.1',
            '- 2026-11-29T09:13:00+01:00 w toku: F1.1',
            '2026-11-29 09:14 w toku: F1.1',
            '2026-11-29 09:15:59 \u2014 w toku: F1.1',
            '09:16 w toku: F1.1',
            '- 2026-11-29 09:17 \u2013 w toku: F1.1')

    def test_every_measured_shape_is_read_with_the_time_and_the_text(self):
        _, items = dashboard.parse_checkpoints('\n'.join(self.READ) + '\n')
        self.assertEqual([item['time'] for item in items], [f'09:{minute}' for minute in range(10, 18)])
        self.assertEqual({item['text'] for item in items}, {'w toku: F1.1'})

    def test_the_documented_shape_keeps_its_text_and_indented_lines_continue_it(self):
        _, items = dashboard.parse_checkpoints('- 9:05 \u2014 zrobione: F1\n  2026-11-29 10:00 dalszy opis\n')
        self.assertEqual(items, [{'time': '09:05', 'text': '\u2014 zrobione: F1 2026-11-29 10:00 dalszy opis'}])

    def test_a_zone_is_part_of_the_time_with_and_without_seconds(self):
        for stamp in ('2026-11-29T09:11+01:00', '2026-11-29T09:11Z', '2026-11-29 09:11+0100', '2026-11-29T09:11:05Z'):
            with self.subTest(stamp):
                _, items = dashboard.parse_checkpoints(f'- {stamp} czeka: GO\n{stamp} czeka: GO\n')
                self.assertEqual(items, [{'time': '09:11', 'text': 'czeka: GO'}] * 2)
        _, items = dashboard.parse_checkpoints('- 09:10-10:00 przerwa\n')   # a range without a date is not a zone
        self.assertEqual(items, [{'time': '09:10', 'text': '-10:00 przerwa'}])

    def test_quoted_blocks_and_indented_dated_bullets_do_not_become_entries(self):
        text = '\n'.join(['- 09:10 czeka: GO', '  - 2026-11-30 12:00 szczeg\u00f3\u0142', '```', '10:15:03 Passed', '2026-11-29 10:15:03 INFO', 'goły log',
                          '```', '<!--', '10:20 w komentarzu', 'opis', '-->']) + '\n'
        _, items = dashboard.parse_checkpoints(text)
        self.assertEqual([item['time'] for item in items], ['09:10'])
        self.assertIn('szczeg\u00f3\u0142', items[0]['text'])
        self.assertEqual(dashboard.unread_checkpoint_lines(text), [])

    def test_an_unclosed_or_inline_block_hides_nothing(self):
        for opener in ('```', '<!--', '```x``` w logu', '  ``` wci\u0119ty'):
            with self.subTest(opener):
                text = f'- 09:10 w toku: F1\n{opener}\n- 2026-11-29 09:20 w toku: F2\n  czeka: GO\n'
                _, items = dashboard.parse_checkpoints(text)
                self.assertEqual([item['time'] for item in items], ['09:10', '09:20'])
                self.assertEqual(items[1]['text'], 'w toku: F2 czeka: GO')

    def test_indented_continuations_stay_as_before_also_around_closed_blocks(self):
        _, items = dashboard.parse_checkpoints('- 09:10 opis\n```\nlog\n```\n  czeka: GO\n')
        self.assertEqual(items, [{'time': '09:10', 'text': 'opis czeka: GO'}])

    def test_indented_lines_before_the_first_entry_are_unread(self):
        self.assertEqual(dashboard.unread_checkpoint_lines('RUN=x\n  - bez godziny\n- 09:10 ok\n  dalej\n'), [2])

    def test_unread_lines_are_listed_by_number(self):
        text = '\n'.join(['RUN=2026-11-29T09:00:00+01:00', '# Dziennik', '', '- 09:10 w toku: F1', '  ci\u0105g dalszy',
                          'sam opis bez godziny', '- punkt bez godziny', '<!-- uwaga -->', '2026-11-29 bez godziny', '2026-11-29 09:20 ok'])
        self.assertEqual(dashboard.unread_checkpoint_lines(text + '\n'), [6, 7, 9])


class CrLfCheckpoints(unittest.TestCase):
    def test_windows_line_endings_give_the_same_result_as_lf(self):
        lf = "RUN=2026-11-15T09:00:00+01:00\n- 09:10 " + REPORTED + "\n- 09:20 w toku: F1.1 ‖ F1.2; eta: bieg do 10:00\n"
        crlf = lf.replace("\n", "\r\n")
        self.assertEqual(dashboard.parse_checkpoints(crlf), dashboard.parse_checkpoints(lf))
        _, items = dashboard.parse_checkpoints(crlf)
        self.assertEqual(dashboard.ids_in_progress(items[0]["text"]), ["F0.2", "F1.3", "F1.4"])
        self.assertEqual(dashboard.ids_in_progress(items[1]["text"]), ["F1.1", "F1.2"])
        self.assertEqual(dashboard.parse_eta(items[1]["text"]), ("bieg", "10:00"))


class ParseWarningsRedaction(unittest.TestCase):
    """M1 (review): the fragment is redacted BEFORE it is cut, so a secret split by the 80-character cut leaves no prefix."""

    def test_secret_on_the_cut_boundary_is_masked_whole(self):
        import os
        from unittest import mock
        secret = ''.join(('Zq9Xw3', 'Lm7Rt2', 'Vb5Nc8', 'Kd'))   # assembled at run time: no literal token for the secret scanners
        with mock.patch.dict(os.environ, {'SOME_API_TOKEN': secret}):
            for pad in range(40, 70):
                text = 'w toku: opis bez id ' + 'x' * pad + ' ' + secret + ' koniec'
                fragment = dashboard.report_warnings(text)[0]['fragment']
                with self.subTest(pad=pad):
                    self.assertNotIn(secret[:6], fragment)
                    self.assertLessEqual(len(fragment), dashboard.PARSE_WARNING_FRAGMENT)


def _progress(*lines, heading='Progress'):
    return '\n'.join(['# Plan', '', f'## {heading}', '', *lines, '', '## Next', '', '- [ ] FT.9 outside the section']) + '\n'


class StepGaps(unittest.TestCase):
    """CORE-1160-STEPID K1: check-box lines of the step section that the id reading skips."""

    def tokens(self, *lines, heading='Progress'):
        return [item['token'] for item in dashboard.plan_step_gaps(_progress(*lines, heading=heading))]

    def test_reports_attempts_at_a_step_id(self):
        found = self.tokens('- [ ] FT.1 x', '- [x] 1 x', '- [ ] **0.1** x', '- [ ] **Krok 1** x')
        self.assertEqual(len(found), 4)
        self.assertEqual(found[0], 'FT.1')

    def test_old_section_names_are_read_too(self):
        for heading in ('Kroki', 'Steps'):
            with self.subTest(heading=heading):
                self.assertEqual(self.tokens('- [ ] FT.1 x', heading=heading), ['FT.1'])

    def test_progress_wins_over_an_earlier_steps_section(self):
        for heading in ('Kroki', 'Steps'):
            text = '\n'.join(['# Plan', '', f'## {heading}', '', '| Krok | Pliki |', '|---|---|', '| F1 | a |', '- [ ] FT.8 table notes', '',
                              '## Progress', '', '### Faza 1', '- [ ] FT.1 x', '- [ ] S1 y', '', '## Next'])
            with self.subTest(heading=heading):
                self.assertEqual([item['token'] for item in dashboard.plan_step_gaps(text)], ['FT.1'])
                self.assertEqual(dashboard.plan_progress_lines(text),
                                 [('', ''), ('Faza 1', '- [ ] FT.1 x'), ('Faza 1', '- [ ] S1 y'), ('Faza 1', '')])

    def test_steps_section_is_read_when_progress_has_no_check_boxes(self):
        text = '# Plan\n\n## Kroki\n\n- [ ] FT.1 x\n\n## Progress\n\nopis\n'
        self.assertEqual([item['token'] for item in dashboard.plan_step_gaps(text)], ['FT.1'])

    def test_a_progress_without_check_boxes_before_the_steps_section_does_not_hide_it(self):
        text = '# Plan\n\n## Progress\n\nopis\n\n## Kroki\n\n- [ ] FT.1 x\n'
        self.assertEqual([item['token'] for item in dashboard.plan_step_gaps(text)], ['FT.1'])

    def test_the_first_progress_with_check_boxes_wins(self):
        text = '## Progress\n- [ ] FT.1 x\n## Progress\n- [ ] FT.2 y\n'
        self.assertEqual([item['token'] for item in dashboard.plan_step_gaps(text)], ['FT.1'])

    def test_plan_fresh_reads_the_progress_steps_after_a_steps_table(self):
        text = '## Kroki\n\n| Krok |\n|---|\n| F1 |\n\n## Progress\n\n### Faza 1\n- [x] F1.1 a\n- [ ] F1.2 b\n'
        self.assertEqual(plan_fresh.plan_steps(text),
                         [{'phase': 'Faza 1', 'id': 'F1.1', 'done': True}, {'phase': 'Faza 1', 'id': 'F1.2', 'done': False}])

    def test_progress_without_check_boxes_is_returned_when_it_is_the_only_section(self):
        self.assertEqual(dashboard.plan_progress_lines('## Progress\nopis\n'), [('', 'opis')])

    def test_a_progress_heading_in_a_fence_does_not_count(self):
        text = '## Kroki\n- [ ] FT.1 x\n```\n## Progress\n- [ ] FT.2 y\n```\n'
        self.assertEqual([item['token'] for item in dashboard.plan_step_gaps(text)], ['FT.1'])

    def test_not_reported(self):
        lines = ['| FT.1 | x |', '- [ ] Napisać testy', '- [ ] A foo', '- [ ] S1 x', '- [x] F1.2 y', '```', '- [ ] FT.2 in a fence', '```']
        self.assertEqual(self.tokens(*lines), [])

    def test_line_outside_the_section_is_ignored(self):
        self.assertEqual(self.tokens(), [])   # the FT.9 line of `## Next` is outside

    def test_fragment_is_redacted_and_cut_to_80(self):
        found = dashboard.plan_step_gaps(_progress('- [ ] FT.1 password: hunter2 opis'))
        self.assertEqual(len(found), 1)
        self.assertNotIn('hunter2', found[0]['fragment'])
        long = dashboard.plan_step_gaps(_progress('- [ ] FT.1 ' + 'abc ' * 60))
        self.assertLessEqual(len(long[0]['fragment']), 80)


class StepIdHint(unittest.TestCase):
    """CORE-1160-STEPID K4: one English sentence with the right way to write the id."""

    def test_dotted(self):
        hint = dashboard.step_id_hint('dotted', 'FT.1')
        self.assertIn('FT1', hint)
        self.assertIn('FT-1', hint)

    def test_lower(self):
        self.assertIn('FT1', dashboard.step_id_hint('lower', 'ft1'))

    def test_checkpoint_element_kinds(self):
        self.assertIn('F1.2 (R1)', dashboard.step_id_hint('no-step-id'))
        self.assertIn('F1.2 (K2)', dashboard.step_id_hint('later-id'))

    def test_general_grammar(self):
        hint = dashboard.step_id_hint('grammar', '**0.1**')
        for part in ('S1', 'A-2', 'F1.2'):
            self.assertIn(part, hint)

    def test_single_line(self):
        for kind in ('dotted', 'lower', 'grammar', 'no-step-id', 'later-id'):
            self.assertNotIn('\n', dashboard.step_id_hint(kind, 'FT.1'))


if __name__ == "__main__":
    unittest.main()
