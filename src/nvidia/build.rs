// Non-Volta ROM oracles are local lab inputs, absent from the source release.
fn main() {
    println!("cargo::rustc-check-cfg=cfg(local_rom_oracles)");
    println!("cargo::rerun-if-changed=tests/fixtures");
    if std::path::Path::new("tests/fixtures/tu106-aorus-2060s.rom").is_file() {
        println!("cargo::rustc-cfg=local_rom_oracles");
    }
}
