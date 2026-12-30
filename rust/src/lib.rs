//! Optional native module of skillsync: the line sieve of the leak guard and of the masking of secrets.
//!
//! `sieve(text, spec)` returns the 0-based numbers of the lines (numbered like Python's `str.splitlines()`) that MAY
//! contain a match. A line passes when `pass_all` is set, or it contains one of the literals (ASCII case-insensitive),
//! or it contains one of the `pass_chars` (non-ASCII characters). Python's `re` still decides; the sieve is a superset.

use aho_corasick::{AhoCorasick, AhoCorasickBuilder, MatchKind};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Version of the contract between the module and the product; the product accepts exactly one value.
const ABI_VERSION: u32 = 1;

/// Length in bytes of the line separator of `str.splitlines()` that starts at `bytes[i]`, if any.
fn separator_len(bytes: &[u8], i: usize) -> Option<usize> {
    match bytes[i] {
        b'\n' | 0x0b | 0x0c | 0x1c | 0x1d | 0x1e => Some(1),
        b'\r' => Some(if bytes.get(i + 1) == Some(&b'\n') {
            2
        } else {
            1
        }),
        // U+0085
        0xc2 if bytes.get(i + 1) == Some(&0x85) => Some(2),
        // U+2028 and U+2029
        0xe2 if bytes.get(i + 1) == Some(&0x80)
            && matches!(bytes.get(i + 2), Some(0xa8 | 0xa9)) =>
        {
            Some(3)
        }
        _ => None,
    }
}

fn is_separator_char(c: char) -> bool {
    matches!(
        c,
        '\n' | '\r'
            | '\u{0b}'
            | '\u{0c}'
            | '\u{1c}'
            | '\u{1d}'
            | '\u{1e}'
            | '\u{85}'
            | '\u{2028}'
            | '\u{2029}'
    )
}

/// Line numbers (0-based) that pass the sieve. `automaton` is `None` when only `pass_all` can let a line through.
fn candidates(text: &str, automaton: Option<&AhoCorasick>, pass_all: bool) -> Vec<usize> {
    let bytes = text.as_bytes();
    let mut out = Vec::new();
    let mut number = 0usize;
    let mut start = 0usize;
    let mut i = 0usize;
    let passes = |line: &[u8]| pass_all || automaton.is_some_and(|ac| ac.is_match(line));
    while i < bytes.len() {
        if let Some(width) = separator_len(bytes, i) {
            if passes(&bytes[start..i]) {
                out.push(number);
            }
            number += 1;
            i += width;
            start = i;
        } else {
            i += 1;
        }
    }
    if start < bytes.len() && passes(&bytes[start..]) {
        out.push(number);
    }
    out
}

fn build_automaton(literals: &[String], pass_chars: &str) -> Result<Option<AhoCorasick>, String> {
    let mut patterns: Vec<Vec<u8>> = Vec::new();
    for literal in literals {
        if literal.is_empty() {
            return Err("a literal must not be empty".into());
        }
        if !literal.is_ascii() || literal.bytes().any(|b| b.is_ascii_uppercase()) {
            return Err(format!("a literal must be lowercase ASCII: {literal:?}"));
        }
        if literal.chars().any(is_separator_char) {
            return Err(format!(
                "a literal must not contain a line separator: {literal:?}"
            ));
        }
        patterns.push(literal.as_bytes().to_vec());
    }
    for ch in pass_chars.chars() {
        if ch.is_ascii() || is_separator_char(ch) {
            return Err(format!(
                "a pass character must be non-ASCII and not a line separator: {ch:?}"
            ));
        }
        patterns.push(ch.to_string().into_bytes());
    }
    if patterns.is_empty() {
        return Ok(None);
    }
    AhoCorasickBuilder::new()
        .ascii_case_insensitive(true)
        .match_kind(MatchKind::Standard)
        .build(&patterns)
        .map(Some)
        .map_err(|error| error.to_string())
}

/// The compiled sieve: built once per set of rules.
#[pyclass(frozen, module = "skillsync_native")]
struct Sieve {
    automaton: Option<AhoCorasick>,
    pass_all: bool,
}

#[pymethods]
impl Sieve {
    #[new]
    #[pyo3(signature = (literals, pass_chars = "", pass_all = false))]
    fn new(literals: Vec<String>, pass_chars: &str, pass_all: bool) -> PyResult<Self> {
        let automaton = build_automaton(&literals, pass_chars).map_err(PyValueError::new_err)?;
        Ok(Sieve {
            automaton,
            pass_all,
        })
    }
}

/// 0-based numbers of the lines of `text` (as `str.splitlines()` numbers them) that may contain a match.
#[pyfunction]
fn sieve(text: &str, spec: &Sieve) -> Vec<usize> {
    candidates(text, spec.automaton.as_ref(), spec.pass_all)
}

#[pymodule]
fn skillsync_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("ABI_VERSION", ABI_VERSION)?;
    module.add_class::<Sieve>()?;
    module.add_function(wrap_pyfunction!(sieve, module)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn run(text: &str, literals: &[&str], pass_chars: &str, pass_all: bool) -> Vec<usize> {
        let literals: Vec<String> = literals.iter().map(|s| s.to_string()).collect();
        let automaton = build_automaton(&literals, pass_chars).unwrap();
        candidates(text, automaton.as_ref(), pass_all)
    }

    #[test]
    fn numbers_lines_like_splitlines() {
        assert_eq!(run("", &["a"], "", false), Vec::<usize>::new());
        assert_eq!(run("\n", &["a"], "", false), Vec::<usize>::new());
        assert_eq!(run("a\nb\na", &["a"], "", false), vec![0, 2]);
        assert_eq!(run("a\n", &["a"], "", false), vec![0]);
        assert_eq!(run("\n\na", &["a"], "", false), vec![2]);
    }

    #[test]
    fn every_separator_splits_once() {
        for sep in [
            "\n", "\r", "\r\n", "\u{0b}", "\u{0c}", "\u{1c}", "\u{1d}", "\u{1e}", "\u{85}",
            "\u{2028}", "\u{2029}",
        ] {
            let text = format!("x{sep}users{sep}y{sep}USERS");
            assert_eq!(run(&text, &["users"], "", false), vec![1, 3], "{sep:?}");
        }
        assert_eq!(run("a\r\r\nb\n\r\nusers", &["users"], "", false), vec![4]);
    }

    #[test]
    fn multibyte_lookalikes_are_not_separators() {
        // U+2027 is E2 80 A7, U+00C3 is C3 83: neither is a separator
        assert_eq!(run("\u{c3}\u{2027}users", &["users"], "", false), vec![0]);
        assert_eq!(run("\u{0142}\nusers", &["users"], "", false), vec![1]);
    }

    #[test]
    fn literals_are_ascii_case_insensitive() {
        assert_eq!(
            run("a\nUsers\nUSERS\nusers", &["users"], "", false),
            vec![1, 2, 3]
        );
        assert_eq!(run("made With", &["made with"], "", false), vec![0]);
    }

    #[test]
    fn pass_chars_let_lines_through() {
        let fold = "\u{130}\u{131}\u{17f}\u{212a}";
        assert_eq!(
            run("a\n\u{130}\n\u{e9}\n\u{212a}", &["zzz"], fold, false),
            vec![1, 3]
        );
        assert_eq!(run("\u{e9}", &[], "\u{e9}", false), vec![0]);
    }

    #[test]
    fn pass_all_and_empty_sets() {
        assert_eq!(run("a\nb\n\nc", &[], "", true), vec![0, 1, 2, 3]);
        assert_eq!(run("a\nb", &[], "", false), Vec::<usize>::new());
    }

    #[test]
    fn invalid_inputs_are_rejected() {
        let bad = |literals: &[&str], pass_chars: &str| {
            let literals: Vec<String> = literals.iter().map(|s| s.to_string()).collect();
            build_automaton(&literals, pass_chars).is_err()
        };
        assert!(bad(&["Users"], ""));
        assert!(bad(&["u\u{142}"], ""));
        assert!(bad(&[""], ""));
        assert!(bad(&["a\nb"], ""));
        assert!(bad(&["a"], "x"));
        assert!(bad(&["a"], "\u{2028}"));
    }

    #[test]
    fn long_line_and_many_literals() {
        let long = "x".repeat((1 << 20) + 1);
        assert_eq!(
            run(&format!("{long}users\n{long}"), &["users"], "", false),
            vec![0]
        );
        let literals: Vec<String> = (0..300).map(|i| format!("lit{i:03}")).collect();
        let refs: Vec<&str> = literals.iter().map(String::as_str).collect();
        assert_eq!(run("x\nLIT299\ny\nlit000 z", &refs, "", false), vec![1, 3]);
    }
}
