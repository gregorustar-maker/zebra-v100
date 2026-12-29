//! Immutable bad-PFN map published once, before the device becomes accessible.
//! Bits are indexed in native unsigned-long order on 64-bit kernels.
pub type BadPfns = [u64];

use crate::le::{idx, set};

const HEADER: usize = 64;
const PFNS_16G: u32 = 1 << 22;
const PFNS_32G: u32 = 1 << 23;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ZmapError {
    Header,
    Geometry,
    Serial,
    Checksum,
    Weight,
}

// Reflected IEEE CRC-32, like zebra_format.h: crc32_le(~0U, bits, len) ^ ~0U.
pub(super) fn bitmap_crc32(bits: &[u8]) -> u32 {
    let mut crc = u32::MAX;
    for &byte in bits {
        crc ^= u32::from(byte);
        for _ in 0..8 {
            crc = (crc >> 1) ^ (0xedb8_8320 & (crc & 1).wrapping_neg());
        }
    }
    !crc
}

fn validate_zmap(file: &[u8]) -> Result<(), ZmapError> {
    let header = file.get(..HEADER).ok_or(ZmapError::Header)?;
    if idx::u32(header, 12) != 0 || header[52..].iter().any(|&v| v != 0) {
        return Err(ZmapError::Header);
    }
    let total = idx::u32(header, 48);
    let pfns = match idx::u32(header, 8) {
        1 if idx::eq(&header[..8], b"NVRSZMP6") && total == 0 => PFNS_32G,
        2 if idx::eq(&header[..8], b"NVRSZMP7") => total,
        _ => return Err(ZmapError::Header),
    };
    let bits = &file[HEADER..];
    if !matches!(pfns, PFNS_16G | PFNS_32G) || bits.len() != pfns as usize / 8 {
        return Err(ZmapError::Geometry);
    }
    let sn = &header[16..40];
    let n = sn.iter().position(|&b| b == 0).ok_or(ZmapError::Serial)?;
    // Same alphabet as the OBD reader. Two identical malformed serials are
    // not evidence that these scans belong to the same physical board.
    if !(6..=20).contains(&n)
        || sn[..n]
            .iter()
            .any(|&b| !b.is_ascii_alphanumeric() && !matches!(b, b'_' | b'-'))
        || sn[n..].iter().any(|&b| b != 0)
    {
        return Err(ZmapError::Serial);
    }
    if bitmap_crc32(bits) != idx::u32(header, 44) {
        return Err(ZmapError::Checksum);
    }
    if bits.iter().map(|b| b.count_ones()).sum::<u32>() != idx::u32(header, 40) {
        return Err(ZmapError::Weight);
    }
    Ok(())
}

/// Stock divergence (580.178.04): retain every bad PFN across Zebra scans.
/// Accept complete V6/V7 files, including mixed 32 GiB versions. Emit the newer
/// header in caller-owned storage. On any validation error `out` is untouched.
/// The caller must still check the serial against the physical board at load.
pub fn union_zmap_bitmaps(a: &[u8], b: &[u8], out: &mut [u8]) -> Result<u32, ZmapError> {
    if a.len() != b.len() || a.len() != out.len() {
        return Err(ZmapError::Geometry);
    }
    validate_zmap(a)?;
    validate_zmap(b)?;
    if !idx::eq(&a[16..40], &b[16..40]) {
        return Err(ZmapError::Serial);
    }
    let source = if idx::u32(a, 8) >= idx::u32(b, 8) {
        a
    } else {
        b
    };
    let (header, bits) = out.split_at_mut(HEADER);
    idx::copy(header, &source[..HEADER]);
    let mut weight = 0;
    for ((dst, &x), &y) in bits.iter_mut().zip(&a[HEADER..]).zip(&b[HEADER..]) {
        *dst = x | y;
        weight += dst.count_ones();
    }
    set::u32(header, 40, weight);
    set::u32(header, 44, bitmap_crc32(bits));
    Ok(weight)
}

#[cfg(test)]
extern crate std;
#[cfg(test)]
pub(crate) fn test_pbl() -> std::vec::Vec<u32> {
    let Some(path) = std::env::var_os("NV_RS_TEST_ZEBRA_PBL") else {
        return std::vec::Vec::new();
    };
    let mut list = std::vec::Vec::new();
    for line in std::fs::read_to_string(path).unwrap().lines().skip(1) {
        let (pfn, _) = line.split_once(',').unwrap();
        let pfn = u32::from_str_radix(pfn.trim().trim_start_matches("0x"), 16).unwrap();
        assert!(pfn < (1 << 23));
        if !list.contains(&pfn) {
            list.push(pfn);
        }
    }
    list
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Zebra(pub &'static BadPfns);

impl Zebra {
    pub fn total_pfns(self) -> u64 {
        self.0.len() as u64 * 64
    }
    pub fn bytes(self) -> u64 {
        self.total_pfns() << 12
    }

    // Search in traversal order. Reflect both words and bits for top-down
    // placement, so a run straddling a word boundary is still one segment.
    fn next(self, mut p: u64, end: u64, bad: bool, reverse: bool) -> u64 {
        while p < end {
            let i = (p >> 6) as usize;
            let i = if reverse { self.0.len() - 1 - i } else { i };
            let mut word = self.0[i];
            if !bad {
                word = !word;
            }
            if reverse {
                word = word.reverse_bits();
            }
            word &= u64::MAX << (p & 63);
            let base = p & !63;
            if word != 0 {
                return (base + u64::from(word.trailing_zeros())).min(end);
            }
            p = base + 64;
        }
        end
    }

    /// Visit maximal runs of whole good pages inside an inclusive byte gap.
    /// No allocations, no writes, and no search past the caller's first fit.
    #[inline(never)]
    pub fn runs<R>(
        self,
        lo: u64,
        hi: u64,
        reverse: bool,
        mut visit: impl FnMut(u64, u64) -> Option<R>,
    ) -> Option<R> {
        let start = lo.div_ceil(4096);
        let pfns = self.total_pfns();
        let end = (hi.saturating_add(1) >> 12).min(pfns);
        if start >= end {
            return None;
        }
        let (mut p, limit) = if reverse {
            (pfns - end, pfns - start)
        } else {
            (start, end)
        };
        loop {
            let a = self.next(p, limit, false, reverse);
            if a == limit {
                return None;
            }
            let b = self.next(a, limit, true, reverse);
            let (low, high) = if reverse {
                (pfns - b, pfns - a)
            } else {
                (a, b)
            };
            if let Some(result) = visit(low << 12, (high << 12) - 1) {
                return Some(result);
            }
            p = b;
        }
    }

    /// Only for occupancy summaries, never for a PTE or CE command.
    pub fn all_bad(self, lo: u64, end: u64) -> bool {
        lo <= end
            && end <= self.bytes()
            && (lo | end) & 4095 == 0
            && self.next(lo >> 12, end >> 12, false, false) == end >> 12
    }

    /// Highest clean block below an exclusive limit. Do not retain the gaps:
    /// the first-open heap is short lived and has room for only four holes.
    #[inline(never)]
    pub fn below(self, top: u64, floor: u64, size: u64, align: u64) -> Option<u64> {
        if top > self.bytes() || size == 0 || align == 0 || (align | size) & 4095 != 0 {
            return None;
        }
        let mut end = top;
        loop {
            let start = end.checked_sub(size)? / align * align;
            if start < floor {
                return None;
            }
            let mut pfn = (start + size) >> 12;
            loop {
                if pfn == start >> 12 {
                    return Some(start);
                }
                pfn -= 1;
                if self.0[(pfn >> 6) as usize] & (1u64 << (pfn & 63)) != 0 {
                    end = pfn << 12;
                    break;
                }
            }
        }
    }

    pub fn clean(self, base: u64, size: u64) -> bool {
        base.checked_add(size)
            .and_then(|end| self.below(end, base, size, 4096))
            == Some(base)
    }

    /// Physical clients require contiguity, not a particular MiB parity.
    pub fn physical(self, top: u64, floor: u64, size: u64, align: u64) -> Option<u64> {
        self.below(top, floor, size, align)
    }

    /// A frame with even one bad 4K page must never back a 64K PTE.
    pub fn bad_frame(self, frame: usize) -> bool {
        self.0
            .get(frame >> 2)
            .is_none_or(|word| word & (0xffff << ((frame & 3) * 16)) != 0)
    }
}
