fn main() {
    // macOS resolves Python's symbols when the interpreter loads the module.
    pyo3_build_config::add_extension_module_link_args();
}
