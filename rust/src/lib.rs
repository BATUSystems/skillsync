//! Optional native module of skillsync.
//!
//! Empty on purpose: it proves the build path (PyO3, abi3) on every supported system. The product does not import it.

use pyo3::prelude::*;

#[pymodule]
fn skillsync_native(_module: &Bound<'_, PyModule>) -> PyResult<()> {
    Ok(())
}
