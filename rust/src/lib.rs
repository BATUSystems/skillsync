use aho_corasick::{AhoCorasick, AhoCorasickBuilder, MatchKind};
use pyo3::prelude::*;

fn build(literals: &[String]) -> AhoCorasick {
    AhoCorasickBuilder::new()
        .ascii_case_insensitive(true)
        .match_kind(MatchKind::Standard)
        .build(literals)
        .unwrap()
}

// Prototyp S0 (pomiar bramki K5). Zwraca numery (od 1) linii, które mogą trafić: zawierają nie-ASCII albo literał.
/// Podział linii zgodny z str.splitlines().
fn candidates(text: &str, ac: &AhoCorasick) -> Vec<u32> {
    let b = text.as_bytes();
    let mut out = Vec::new();
    let mut start = 0usize;
    let mut n = 0u32;
    let mut i = 0usize;
    let len = b.len();
    let emit = |s: usize, e: usize, n: u32, out: &mut Vec<u32>| {
        let l = &b[s..e];
        if !l.is_ascii() || ac.is_match(l) {
            out.push(n);
        }
    };
    while i < len {
        let c = b[i];
        let (sep, w) = match c {
            b'\n' | 0x0b | 0x0c | 0x1c | 0x1d | 0x1e => (true, 1),
            b'\r' => (
                true,
                if i + 1 < len && b[i + 1] == b'\n' {
                    2
                } else {
                    1
                },
            ),
            0xc2 if i + 1 < len && b[i + 1] == 0x85 => (true, 2),
            0xe2 if i + 2 < len && b[i + 1] == 0x80 && (b[i + 2] == 0xa8 || b[i + 2] == 0xa9) => {
                (true, 3)
            }
            _ => (false, 1),
        };
        if sep {
            n += 1;
            emit(start, i, n, &mut out);
            i += w;
            start = i;
        } else {
            i += 1;
        }
    }
    if start < len {
        n += 1;
        emit(start, len, n, &mut out);
    }
    out
}

#[pyfunction]
fn sieve(text: &str, literals: Vec<String>) -> Vec<u32> {
    let ac = build(&literals);
    candidates(text, &ac)
}

#[pyclass]
struct Sieve {
    ac: AhoCorasick,
}
#[pymethods]
impl Sieve {
    #[new]
    fn new(literals: Vec<String>) -> Self {
        Sieve {
            ac: build(&literals),
        }
    }
    fn lines(&self, text: &str) -> Vec<u32> {
        candidates(text, &self.ac)
    }
}

#[pymodule]
fn skillsync_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(sieve, m)?)?;
    m.add_class::<Sieve>()?;
    Ok(())
}
