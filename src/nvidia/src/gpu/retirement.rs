//! Atomic lifetime shared by driver release, client puts and deferred cleanup.
//! No device I/O and no allocation. Only the last put can hand off a token.
use core::sync::atomic::{AtomicU32, Ordering};

pub const MANAGED: u32 = 1 << 29;
pub const REMOVED: u32 = 1 << 30;
pub const CLOSED: u32 = 1 << 31;
pub const REFERENCES: u32 = MANAGED - 1;

#[inline]
pub fn release_driver(state: &AtomicU32) -> bool {
    state.fetch_or(REMOVED, Ordering::AcqRel);
    put(state)
}

#[inline]
pub fn put(state: &AtomicU32) -> bool {
    let previous = state.fetch_sub(1, Ordering::AcqRel);
    previous & REFERENCES == 1 && previous & REMOVED != 0
}

/// The worker owns a returned last-reference token, never a base or client
/// reference. Refuse an invalid transition rather than decrementing twice.
#[inline]
pub fn retry_cleanup(state: &AtomicU32) -> bool {
    state
        .compare_exchange(
            MANAGED | REMOVED | 1,
            MANAGED | REMOVED,
            Ordering::AcqRel,
            Ordering::Acquire,
        )
        .is_ok()
}

#[inline]
pub fn claim(state: &AtomicU32) -> Option<u32> {
    state
        .try_update(Ordering::AcqRel, Ordering::Acquire, |old| {
            (old & (CLOSED | REMOVED | REFERENCES) == REMOVED).then_some(old | CLOSED)
        })
        .ok()
        .map(|old| old & MANAGED)
}

#[inline]
pub fn retain(state: &AtomicU32, managed: u32) {
    state.store(managed | REMOVED | 1, Ordering::Release);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn surprise_down_release_driver_honors_live_lease() {
        let state = AtomicU32::new(MANAGED | 2);
        assert!(!release_driver(&state));
        assert_eq!(claim(&state), None);
        assert!(put(&state));
        assert_eq!(claim(&state), Some(MANAGED));
        assert_eq!(claim(&state), None);
    }

    #[test]
    fn surprise_down_retry_cleanup_keeps_exactly_one_token_until_drain() {
        let state = AtomicU32::new(MANAGED | 1);
        assert!(release_driver(&state));
        let managed = claim(&state).unwrap();
        retain(&state, managed);
        // Retry already queued when the link vanishes. No second base put.
        assert!(retry_cleanup(&state));
        assert!(!retry_cleanup(&state));
        let managed = claim(&state).unwrap();
        retain(&state, managed);
        assert_eq!(state.load(Ordering::Acquire), MANAGED | REMOVED | 1);
        // Event after isolation, not a busy loop.
        assert!(retry_cleanup(&state));
        assert_eq!(claim(&state), Some(MANAGED));
        assert!(!retry_cleanup(&state));
    }
}
