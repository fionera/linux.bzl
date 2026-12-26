//! Out-of-tree Rust-for-Linux module exercising linux_rust_module + C <-> Rust Module.symvers chaining.
mod helper;
extern "C" { fn rules_linux_ext_add(a: i32, b: i32) -> i32; }
pub fn rust_entry() -> i32 { unsafe { rules_linux_ext_add(helper::VAL, 2) } }
