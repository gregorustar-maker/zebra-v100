//! Virtual GR buffers. The first frame doubles as the internal descriptor;
//! it is never a promise that subsequent frames follow physically.
use super::{LiveEngine, NvStatus, RunlistOwner, ScrubCeOutcome, status};

impl LiveEngine {
    #[inline(never)]
    pub(super) fn alloc_gr(&mut self, bytes: u64, zero_linear: bool) -> Option<u64> {
        if !crate::zebra::active(self.pci) {
            let base = self.alloc_vram(bytes, 4096)?;
            if zero_linear { self.pramin_zero(base, bytes); }
            return Some(base);
        }
        let count = usize::try_from(bytes.div_ceil(65536)).ok()?;
        let saved = self.vram_cursor;
        let n = self.gr_chunks.len();
        if count == 0 || !self.gr_chunks.reserve_total(n.checked_add(count)?) { return None; }
        let mut head = 0;
        for i in 0..count {
            let Some(frame) = self.alloc_vram(65536, 65536) else {
                while self.gr_chunks.len() > n { let _ = self.gr_chunks.pop(); }
                self.vram_cursor = saved;
                return None;
            };
            if i == 0 { head = frame; }
            self.pramin_zero(frame, 65536);
            self.gr_chunks.push((head, frame))?;
        }
        Some(head)
    }

    pub(crate) fn gr_page(&self, head: u64, offset: u64) -> Option<u64> {
        if self.gr_chunks.len() == 0 || head == self.bundle_cb_phys || head == self.pagepool_phys {
            return head.checked_add(offset);
        }
        let entries = self.gr_chunks.as_slice();
        let i = entries.iter().position(|&(h, _)| h == head)?;
        let &(h, frame) = entries.get(i.checked_add((offset >> 16) as usize)?)?;
        (h == head).then_some(frame + (offset & 65535))
    }

    #[inline(never)]
    pub(super) fn clone_gr(&mut self, dst: u64, bytes: u64, runlists: &dyn RunlistOwner) -> Result<ScrubCeOutcome, NvStatus> {
        if self.gr_chunks.len() == 0 {
            return Ok(self.scrub_ce_copy(dst, self.gr_ctx_vram, bytes, runlists));
        }
        let mut off = 0;
        while off < bytes {
            let d = self.gr_page(dst, off).ok_or(status::INVALID_STATE)?;
            let s = self.gr_page(self.gr_ctx_vram, off).ok_or(status::INVALID_STATE)?;
            self.pramin_copy(d, s, 65536);
            off += 65536;
        }
        self.flush_bus_checked()?;
        Ok(ScrubCeOutcome::Done)
    }
}
