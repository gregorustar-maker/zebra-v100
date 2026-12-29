//! Zebra-only fallback identity, not a replacement for the stock GPU UUID.

use super::bar0_poll::is_pri_fault_word;

// Same seven NV_FUSE_OPT words as _nv048788rm (rmapi::gpu::try_compute_gpu_uuid_from_fuses).
// Do not include boot straps, PCI topology or the contents of the board ROM.
const VENDOR: u64 = 0x02_125c;
const FAB: u64 = 0x02_1260;
const LOT_0: u64 = 0x02_1264;
const LOT_1: u64 = 0x02_1268;
const WAFER: u64 = 0x02_126c;
const X: u64 = 0x02_1270;
const Y: u64 = 0x02_1274;

/// Produce a NUL-terminated v2 map key from a qualified GV100 BAR0. Leave `out`
/// untouched on failure. The persistent format is ECID + 16 uppercase hex digits
/// of FNV-1a-64 over the seven little-endian dwords in ascending address order.
/// This is a compact fingerprint, not an authentication token.
pub fn read_ecid_serial(
    mut rd32: impl FnMut(u64) -> Option<u32>,
    out: &mut [u8; 21],
) -> Option<()> {
    // Never persist a transient read as a new calibration key. A zero high lot
    // word is normal on GV100, and either die coordinate can be zero.
    let mut read = |reg| {
        let word = rd32(reg)?;
        if is_pri_fault_word(word) || rd32(reg)? != word {
            return None;
        }
        Some(word)
    };
    let vendor = read(VENDOR)?;
    let fab = read(FAB)?;
    let lot0 = read(LOT_0)?;
    let lot1 = read(LOT_1)?;
    let wafer = read(WAFER)?;
    let x = read(X)?;
    let y = read(Y)?;
    if lot0 | lot1 == 0 || wafer | x | y == 0 {
        return None;
    }

    let mut hash = 0xcbf2_9ce4_8422_2325u64;
    for word in [vendor, fab, lot0, lot1, wafer, x, y] {
        for byte in word.to_le_bytes() {
            hash = (hash ^ u64::from(byte)).wrapping_mul(0x100_0000_01b3);
        }
    }
    out[0] = b'E';
    out[1] = b'C';
    out[2] = b'I';
    out[3] = b'D';
    for digit in out[4..20].iter_mut().rev() {
        *digit = b"0123456789ABCDEF"[(hash & 15) as usize];
        hash >>= 4;
    }
    out[20] = 0;
    Some(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const WORDS: [u32; 7] = [2, 17, 0x1234_5678, 0, 9, 0x100, 0x11];

    fn key(words: [u32; 7]) -> Option<[u8; 21]> {
        let mut out = [0xff; 21];
        let mut calls = 0;
        read_ecid_serial(
            |reg| {
                let slot = calls / 2;
                assert_eq!(reg, 0x2125c + 4 * slot as u64);
                calls += 1;
                Some(words[slot])
            },
            &mut out,
        )?;
        assert_eq!(calls, 14);
        Some(out)
    }

    #[test]
    fn canonical_map_key_and_all_seven_fuses() {
        let expected = *b"ECID4C75AC7B220986A5\0";
        assert_eq!(key(WORDS), Some(expected));
        for i in 0..WORDS.len() {
            let mut changed = WORDS;
            changed[i] ^= 1;
            let other = key(changed).unwrap();
            assert_ne!(other, expected);
            assert_eq!(key(changed), Some(other));
            assert!(other[4..20].iter().all(u8::is_ascii_hexdigit));
            assert_eq!(other[20], 0);
        }
    }

    #[test]
    fn blank_lot_or_die_is_not_an_identity() {
        assert_eq!(key([0; 7]), None);
        assert_eq!(key([2, 17, 0, 0, 9, 1, 2]), None);
        assert_eq!(key([2, 17, 1, 0, 0, 0, 0]), None);
        assert!(key([2, 17, 1, 0, 9, 0, 0]).is_some());
    }

    #[test]
    fn read_failure_fault_or_instability_never_publishes_a_partial_key() {
        for at in 0..14 {
            for fault in [
                None,
                Some(u32::MAX),
                Some(0xbad0_0000),
                Some(0xbadf_ffff),
                Some(3),
            ] {
                let mut out = [0x55; 21];
                let mut calls = 0;
                let result = read_ecid_serial(
                    |_| {
                        let i = calls;
                        calls += 1;
                        if i == at {
                            fault
                        } else {
                            Some(WORDS[i / 2])
                        }
                    },
                    &mut out,
                );
                assert_eq!(result, None);
                assert_eq!(out, [0x55; 21]);
                assert_eq!(
                    calls,
                    if fault == Some(3) {
                        (at | 1) + 1
                    } else {
                        at + 1
                    }
                );
            }
        }
    }
}
