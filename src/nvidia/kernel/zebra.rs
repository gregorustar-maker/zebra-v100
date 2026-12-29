//! Kernel side of the optional GV100 quarantine.
use core::ffi::c_void;
use nv_rs_core::mmu::placement::zebra::Zebra;

#[cfg(test)]
std::thread_local!(static MOCK: core::cell::Cell<usize> = const { core::cell::Cell::new(0) });
#[cfg(test)]
pub(crate) struct TestMask;
#[cfg(test)]
impl TestMask {
    pub(crate) fn install(pci: *mut c_void) -> Self {
        MOCK.set(pci as usize);
        Self
    }
}
#[cfg(test)]
impl Drop for TestMask {
    fn drop(&mut self) {
        MOCK.set(0);
    }
}

#[cfg(not(test))]
unsafe extern "C" {
    fn nv_rs_pci_read32(pci: *mut c_void, offset: u64, value: *mut u32) -> i32;
    fn nv_rs_vram_zebra_active(pci: *mut c_void) -> bool;
    fn nv_rs_vram_bad_map(pci: *mut c_void) -> *const u64;
    fn nv_rs_vram_total_pfns(pci: *mut c_void) -> u32;
    fn nv_rs_vram_range_is_clean(pci: *mut c_void, start: u64, count: u64) -> bool;
    fn nv_rs_vram_find_clean_range_down(
        pci: *mut c_void,
        top: u64,
        floor: u64,
        count: u64,
        align: u64,
    ) -> u64;
}

/// Safety: the caller keeps the probe's initialized PCI lease live for all reads.
#[cfg(not(test))]
unsafe fn bar0_reader(pci: *mut c_void) -> impl FnMut(u64) -> Option<u32> {
    move |offset| {
        let mut word = 0;
        // SAFETY: the probe owns the live lease; C checks BAR0 bounds and writes one local u32.
        let rc = unsafe { nv_rs_pci_read32(pci, offset, &mut word) };
        (rc == 0).then_some(word)
    }
}

/// Safety: C provides a qualified GV100, live PCI lease and exclusive initialized
/// 21-byte buffer. OBD reads also require zebra_prom_lock. Both sources use
/// the same probe entry retained by the linker.
#[cfg(not(test))]
#[unsafe(no_mangle)]
unsafe extern "C" fn nv_rs_zebra_read_serial(
    pci: *mut c_void,
    out: *mut [u8; 21],
    use_ecid: bool,
) -> i32 {
    use nv_rs_core::gpu::{gp100_inforom, gv100_ecid};
    // SAFETY: zebra_prepare owns the lease and serial[21] until this synchronous read returns.
    let (read, out) = unsafe { (bar0_reader(pci), &mut *out) };
    let result = if use_ecid {
        gv100_ecid::read_ecid_serial(read, out)
    } else {
        static mut OBD: [u8; 224] = [0; 224];
        // SAFETY: zebra_prepare holds zebra_prom_lock for every use of this private OBD scratch.
        let raw = unsafe { &mut *core::ptr::addr_of_mut!(OBD) };
        gp100_inforom::read_obd_serial(read, raw, out)
    };
    result.map_or(-5, |()| 0)
}

/// Read ECC-off PFNs *before* first-open placement, not just at RM activation.
/// Safety: the C caller holds zebra_prom_lock, owns a live, unpublished PCI handle
/// with p->access initialized, and supplies capacity writable u32s. Private
/// scratch is serialized by that lock (never shared with the RM scratch).
#[cfg(not(test))]
#[unsafe(no_mangle)]
unsafe extern "C" fn nv_rs_zebra_read_pbl(
    pci: *mut c_void,
    out: *mut u32,
    capacity: u32,
    total_pfns: u32,
) -> i32 {
    use nv_rs_core::gpu::{
        gp100_inforom,
        vbios_devinit::{self, PblEntries},
    };
    static mut BUF: [u8; 1536] = [0; 1536];
    static mut PBL: PblEntries = PblEntries::EMPTY;
    // SAFETY: zebra_prom_lock excludes every other user of this private PROM scratch.
    let buf = unsafe { &mut *core::ptr::addr_of_mut!(BUF) };
    // SAFETY: the same lock exclusively protects this separate decoded-entry scratch.
    let pbl = unsafe { &mut *core::ptr::addr_of_mut!(PBL) };
    pbl.clear();
    // SAFETY: zebra_build retains the initialized PCI lease throughout this read.
    let read = unsafe { bar0_reader(pci) };
    let Some(n) = gp100_inforom::read_pbl_into(read, buf) else {
        return -5;
    };
    // The block filesystem validates its outer checksum, not the inner byte.
    if vbios_devinit::parse_inforom_pbl_entries_with_checksum(&buf[..n], false, pbl).is_err()
        || pbl.count > capacity as usize
    {
        return -5;
    }
    for (i, &pfn) in pbl.ecc_off[..pbl.count].iter().enumerate() {
        if pfn >= total_pfns {
            return -5;
        }
        // SAFETY: i < count <= capacity, and C supplies that many exclusive writable u32s.
        unsafe {
            out.add(i).write(pfn);
        }
    }
    pbl.count as i32
}

#[inline]
pub(crate) fn active(pci: *mut c_void) -> bool {
    #[cfg(test)]
    {
        !pci.is_null() && MOCK.get() == pci as usize
    }
    #[cfg(not(test))]
    unsafe {
        nv_rs_vram_zebra_active(pci)
    }
}

pub(crate) fn map(pci: *mut c_void) -> Option<Zebra> {
    #[cfg(test)]
    {
        let _ = pci;
        None
    }
    // The PCI probe publishes only complete maps; the owner is the module,
    // not the open file or PCI binding. Module teardown frees it last.
    #[cfg(not(test))]
    unsafe {
        let bits = nv_rs_vram_bad_map(pci);
        let pfns = nv_rs_vram_total_pfns(pci);
        if bits.is_null() || !matches!(pfns, 4_194_304 | 8_388_608) {
            return None;
        }
        Some(Zebra(core::slice::from_raw_parts(bits, pfns as usize / 64)))
    }
}

pub(crate) fn clean(pci: *mut c_void, base: u64, len: u64) -> bool {
    #[cfg(test)]
    {
        let _ = (pci, base, len);
        true
    }
    #[cfg(not(test))]
    unsafe {
        nv_rs_vram_range_is_clean(
            pci,
            base >> 12,
            len.saturating_add(base & 4095).div_ceil(4096),
        )
    }
}

/// Apply both InfoROM retirement and scan exclusions, including BAR1 PTs.
#[inline(never)]
pub(crate) fn block(
    pci: *mut c_void,
    retired: &nv_rs_core::mmu::vram::RetiredPages,
    mut top: u64,
    size: u64,
    align: u64,
    floor: u64,
) -> Option<u64> {
    if !active(pci) {
        return retired.block_below(top, size, align, floor);
    }
    if size == 0 || !align.is_power_of_two() {
        return None;
    }
    let align = align.max(4096);
    let pages = size.div_ceil(4096);
    if pages > top >> 12 {
        return None;
    }
    loop {
        if top <= floor {
            return None;
        }
        #[cfg(not(test))]
        let pfn = unsafe {
            nv_rs_vram_find_clean_range_down(
                pci,
                top >> 12,
                floor.div_ceil(4096),
                pages,
                align >> 12,
            )
        };
        #[cfg(test)]
        let pfn = retired.block_below(top, pages * 4096, align, floor)? >> 12;
        if pfn == u64::MAX {
            return None;
        }
        let base = pfn << 12;
        let checked = retired.block_below(base + pages * 4096, pages * 4096, align, floor)?;
        if checked == base {
            return Some(base);
        }
        top = checked + pages * 4096;
    }
}
