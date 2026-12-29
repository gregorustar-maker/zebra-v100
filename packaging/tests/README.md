# Zebra V100 — offline verification

`packaging/open-inputs.sha256` pins the only binary inputs admitted by the release builder: 18 open-kernel MIT images (`src/nvidia/src/gpu/ucode`, see `licenses/` and `gsp_ucode.rs`), a project SM70 test shader (`compute/gv100.rs`) and recorded test I/O (`transport_replay.rs`). None supplies the required GV100 firmware. Locally extracted ROM images and slices are not distributed.

Run from the root of the unpacked source tree. No privileges or GPU needed for these tests:

```sh
cargo test --offline --locked
python3 -I packaging/tests/test_cli.py
python3 -I packaging/tests/test_installer.py
packaging/tests/run-c.sh
./install.sh --dry-run
./zebra-v100 status --dry-run
python3 -B packaging/release.py
```

The host C tests require Clang (or a recent GCC), ASan, UBSan and zlib headers. They compile the production headers, replacing MMIO, firmware requests and Linux device operations with a host model. They **do not** predict latency on a real BAR. `probe_model.c` writes and checks the actual sample buffers, emulates the two global sweeps with a deterministic readback model and injects a transient late-lane error. It checks PBL overlays, WPR exclusion, forced/serial scans, failed window restoration paths and 16+1 slot handling.

Private V6 fixtures are optional and are not shipped. For the original lab dataset set `NV_RS_ZEBRA_SERIALS` to four comma-separated OBD IDs in fixture order (raw weights 262397, 1049941, 1181766, preliminary 1083337). `NV_RS_ZEBRA_MAPS` points to the directory containing the first three `zebra-<OBD>.zmap` files. `NV_RS_ZEBRA_FIXTURES` points to the four-board `.bin`/`.csv` fixtures. C interoperability: `packaging/tests/run-c.sh /path/to/maps/zebra-*.zmap`. Release tests omit the unrelated legacy `gr_netlist` oracle and non-Volta ROM-dependent cases. Full-tree tests still use these local inputs when present. `packaging/verify-clean-install.sh --dry-run` never certifies hardware.

Linux x86_64 build check: `make -j8 modules && python3 tools/check_kernel_module.py`. This does not install or insert the module. Validate actual power, cooling, BAR assignment, firmware, drivers, idle clients and host recovery separately before any deployment.

Passport bytes (LE): magic 0..7, u32 version at 8, zero flags at 12, OBD ASCII NUL-padded to 24 bytes at 16, raw popcount at 40, IEEE CRC32 of bitmap at 44, total PFNs at 48 (zero/implicit 8388608 on v1), 12 reserved zero bytes, bitmap at 64. One bit per 4 KiB PFN, LSB first. A set bit means unavailable, including quarantine. Never mix serials. The firmware loader does not authenticate maps; only root should be able to modify them.
