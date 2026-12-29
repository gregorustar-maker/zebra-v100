// Included in memory::tests. The production tree need not carry private
// snapshots. Run with NV_RS_ZEBRA_FIXTURES=$PWD/target/zebra-a01/v6/fixtures.
#[test]
fn zebra_runtime_quarantine_is_per_lease_and_survives_refresh() {
    let mut t = Table::<DefaultAlloc>::new();
    let (a, b) = (0x10500, 0x20500);
    let boot = Zebra(&[1, 0]);
    for gpu in [a, b] {
        t.set_zebra(gpu, Some(boot)).unwrap();
    }
    assert_eq!(t.video_allocated_bytes(a), Ok(PAGE_4K));
    let epoch = t.video_epoch();
    for (gpu, pfn) in [(7, 0), (a, 128), (a, u32::MAX)] {
        assert_eq!(
            t.quarantine_pfn(gpu, pfn, true),
            Err(status::INVALID_ARGUMENT)
        );
    }
    t.quarantine_pfn(a, 0, false).unwrap();
    assert_eq!(t.video_epoch(), epoch);
    t.quarantine_pfn(a, 63, false).unwrap();
    assert_eq!(t.video_allocated_bytes(a), Ok(2 * PAGE_4K));
    let changed = t.video_epoch();
    assert_ne!(changed, epoch);
    t.quarantine_pfn(a, 63, false).unwrap();
    assert_eq!(t.video_epoch(), changed);
    t.quarantine_pfn(a, 63, true).unwrap();
    t.quarantine_pfn(a, 64, false).unwrap();
    t.quarantine_pfn(a, 127, true).unwrap();
    t.quarantine_pfn(b, 0, true).unwrap();
    assert_eq!(t.video_allocated_bytes(b), Ok(FRAME));
    t.set_retired_pfns(a, &[0, 62, 64, 65]).unwrap();
    assert_eq!(t.video_allocated_bytes(a), Ok(35 * PAGE_4K));
    t.set_retired_pfns(a, &[]).unwrap();
    t.set_zebra(a, Some(boot)).unwrap();
    assert!(t.set_zebra(a, Some(Zebra(&[0, 0]))).is_err());
    assert!(t.set_zebra(a, Some(Zebra(&[1]))).is_err());
    assert_eq!(t.video_allocated_bytes(a), Ok(34 * PAGE_4K));
    assert_eq!(boot.0, &[1, 0]);
    t.set_zebra(a, None).unwrap();
    t.set_zebra(a, Some(Zebra(&[0]))).unwrap();
    assert_eq!(t.video_allocated_bytes(a), Ok(0));
    assert_eq!(t.video_allocated_bytes(b), Ok(FRAME));
}

#[test]
fn zebra_runtime_quarantine_after_free_blocks_fixed_and_frame_reuse() {
    let mut t = Table::<DefaultAlloc>::new();
    let region = VideoRegion {
        base: 0,
        last: 2 * FRAME - 1,
    };
    for gpu in [7, 8] {
        t.set_zebra(gpu, Some(Zebra(&[0]))).unwrap();
    }
    let obj = video_object(7, 1, 0, FRAME, 0);
    t.insert(obj).unwrap();
    assert_eq!(t.video_allocated_bytes(7), Ok(FRAME));
    t.quarantine_pfn(7, 0, false).unwrap();
    t.quarantine_pfn(7, 14, false).unwrap();
    assert_eq!(t.video_allocated_bytes(7), Ok(FRAME));
    assert_eq!(t.remove(1, 1), Some(obj));
    assert_eq!(t.video_allocated_bytes(7), Ok(2 * PAGE_4K));
    let gap = t.free_video_gap(7, region, 0).unwrap().unwrap();
    assert_eq!((gap.base, gap.last), (PAGE_4K, 14 * PAGE_4K - 1));
    let mut fixed = make_video_block(FRAME, 2, FLAG_FIXED, 0);
    assert!(t.video_alloc(7, &mut fixed, &region).is_err());
    assert_eq!(t.video_alloc(8, &mut fixed, &region).unwrap().offset, 0);
    let mut req = make_video_block(FRAME, 2, 0, 0);
    assert_eq!(t.video_alloc(7, &mut req, &region).unwrap().offset, FRAME);
}

#[test]
fn zebra_runtime_quarantine_bulk_scatter_both_directions() {
    let mut t = Table::<DefaultAlloc>::new();
    let map = Zebra(&[0; 32]);
    let region = VideoRegion {
        base: 0,
        last: map.bytes() - 1,
    };
    t.set_zebra(7, Some(map)).unwrap();
    t.quarantine_pfn(7, 1024, true).unwrap();
    t.quarantine_pfn(7, 511, false).unwrap();
    let size = map.bytes() - 17 * PAGE_4K;
    for flags in [0, FLAG_REVERSE] {
        let mut req = make_video_block(size, 2, flags, 0);
        t.prepare_zebra_user(7, &mut req);
        let v = t.video_alloc(7, &mut req, &region).unwrap();
        assert_ne!(v.scatter_id, 0);
        let mut total = 0;
        t.visit_video_extents(v.offset, v.size, v.scatter_id, |e| {
            assert!(e.last < 511 * PAGE_4K || e.base >= 512 * PAGE_4K);
            assert!(e.last < 1024 * PAGE_4K || e.base >= 1040 * PAGE_4K);
            total += e.last - e.base + 1;
            Ok(())
        })
        .unwrap();
        assert_eq!(total, size);
        t.release_video_scatter(video_object(7, 1, v.offset, v.size, v.scatter_id).backing);
    }
}

#[test]
fn zebra_runtime_quarantine_serialized_faults_do_not_lose_bits() {
    let mut t = Table::<DefaultAlloc>::new();
    let gpus = [0x510, 0x10510];
    for gpu in gpus {
        t.set_zebra(gpu, Some(Zebra(&[0; 128]))).unwrap();
    }
    // Same mutual exclusion as the RM node lock. Four producers overlap
    // inside each frame, crossing the 128-entry limit of the startup PBL.
    let shared = std::sync::Mutex::new(t);
    std::thread::scope(|scope| {
        for lane in 0..4 {
            let shared = &shared;
            scope.spawn(move || {
                for frame in 0..256 {
                    let mut t = shared.lock().unwrap();
                    for gpu in gpus {
                        t.quarantine_pfn(gpu, frame * 16 + lane, false).unwrap();
                    }
                    t.quarantine_pfn(gpus[0], frame * 16 + 4, true).unwrap();
                }
            });
        }
    });
    let mut t = shared.into_inner().unwrap();
    assert_eq!(t.video_allocated_bytes(gpus[0]), Ok(256 * FRAME));
    assert_eq!(t.video_allocated_bytes(gpus[1]), Ok(1024 * PAGE_4K));
}

#[test]
fn zebra_runtime_quarantine_oom_fails_closed_only_on_faulting_gpu() {
    struct NoGrowth;
    impl RmAlloc for NoGrowth {
        type Slots<T> = <DefaultAlloc as RmAlloc>::Slots<T>;
        type Vec<T> = crate::rmapi::slab::EmptyVec<T>;
    }
    let mut t = Table::<NoGrowth>::new();
    for gpu in [7, 8] {
        t.set_zebra(gpu, Some(Zebra(&[0]))).unwrap();
    }
    assert_eq!(t.video_allocated_bytes(7), Ok(0));
    assert_eq!(t.quarantine_pfn(7, 3, true), Err(status::NO_MEMORY));
    assert_eq!(t.video_allocated_bytes(7), Err(status::NO_MEMORY));
    assert_eq!(t.video_allocated_bytes(8), Ok(0));
}

#[test]
fn zebra_sparse_ids_one_through_sixteen() {
    use crate::mmu::placement::zebra::BadPfns;
    use std::boxed::Box;
    let mut t = Table::<DefaultAlloc>::new();
    let ids = [
        0x510,
        0x605,
        0x703,
        0x10000 | 0x510,
        0x20510,
        0x4141b,
        0xfffa01,
        0xff01,
        0x800,
        0x901,
        0xa00,
        0xb00,
        0xc00,
        0xd00,
        0xe00,
        0xf00,
    ];
    for (i, &id) in ids.iter().enumerate() {
        let bits: &'static mut BadPfns =
            Box::leak(std::vec![0; 1 << (16 + i % 2)].into_boxed_slice());
        bits[0] = 1 << i;
        t.set_zebra(id, Some(Zebra(bits))).unwrap();
        for (j, &other) in ids[..=i].iter().enumerate() {
            let mask = t.zebra_for(other).unwrap();
            assert_eq!(mask.0[0], 1 << j);
            assert_eq!(mask.total_pfns(), 1 << (22 + j % 2));
            assert!(mask.bad_frame((mask.bytes() >> 16) as usize));
            assert!(!mask.clean(mask.bytes(), 4096));
        }
    }
    let first = t.zebra_for(ids[0]);
    assert!(t.set_zebra(0x700, first).is_err());
    for (i, &id) in ids.iter().enumerate() {
        assert_eq!(t.zebra_for(id).unwrap().0[0], 1 << i);
    }
    t.set_zebra(ids[3], None).unwrap();
    t.set_zebra(0x700, first).unwrap();
    assert!(!t.zebra_active(ids[3]));
    assert!(t.zebra_active(ids[0]) && t.zebra_active(0x700));
}

#[test]
fn zebra_four_boards_both_orders() {
    use crate::mmu::placement::{
        first_open_filtered, init_locked, zebra::BadPfns, InitLockedRequests, Inputs,
        WPR_REQUEST_GV100,
    };
    use std::{
        boxed::Box,
        sync::{mpsc, Barrier},
        thread,
        vec::Vec,
    };
    let Some(dir) = std::env::var_os("NV_RS_ZEBRA_FIXTURES") else {
        std::println!("fixture run requires NV_RS_ZEBRA_FIXTURES");
        return;
    };
    let dir = std::path::Path::new(&dir);
    let mut cards = Vec::new();
    let names = std::env::var("NV_RS_ZEBRA_SERIALS")
        .unwrap_or_else(|_| std::string::String::from("BOARD01,BOARD02,BOARD03,BOARD04"));
    let serials: Vec<_> = names.split(',').collect();
    assert_eq!(serials.len(), 4);
    for (sn, weight, count) in [
        (serials[0], 262397, 52),
        (serials[1], 1049941, 64),
        (serials[2], 1181766, 64),
        (serials[3], 1083337, 0),
    ] {
        let preliminary = count == 0 && !dir.join(std::format!("{sn}.bin")).exists();
        let suffix = if preliminary {
            ".test-only.bin"
        } else {
            ".bin"
        };
        let bytes = std::fs::read(dir.join(std::format!("{sn}{suffix}"))).unwrap();
        assert_eq!(bytes.len(), 1 << 20);
        let words: &'static mut BadPfns = Box::leak(std::vec![0; 1 << 17].into_boxed_slice());
        for (word, &b) in words.iter_mut().zip(bytes.as_chunks::<8>().0) {
            *word = u64::from_le_bytes(b);
        }
        if count != 0 || preliminary {
            assert_eq!(words.iter().map(|w| w.count_ones()).sum::<u32>(), weight);
        }
        let mut pbl = Vec::<u32>::new();
        if !preliminary {
            for row in std::fs::read_to_string(dir.join(std::format!("{sn}.csv")))
                .unwrap()
                .lines()
                .skip(1)
            {
                let p = u32::from_str_radix(
                    row.split_once(',').unwrap().0.trim_start_matches("0x"),
                    16,
                )
                .unwrap();
                assert!(p < 1 << 23);
                pbl.push(p);
            }
            if count != 0 {
                assert_eq!(pbl.len(), count);
            }
        } else {
            // Never call a missing PBL empty. Explicit test-only sentinel
            // on a previously clean PFN exercises the union on board four.
            let n = words.iter().position(|&w| w != u64::MAX).unwrap();
            pbl.push(n as u32 * 64 + words[n].trailing_ones());
            std::println!(
                "{sn}: PRELIMINARY bitmap; real PBL unavailable; synthetic sentinel {pbl:?}"
            );
        }
        for &p in &pbl {
            words[(p >> 6) as usize] |= 1 << (p & 63);
        }
        cards.push((sn, Zebra(words), pbl));
    }
    let region = VideoRegion {
        base: 0,
        last: (32 << 30) - (512 << 20) - 1,
    };
    let window = Extent {
        base: 0,
        last: region.last,
    };
    const ROUNDS: u32 = 8;
    let ids = [0x500, 0x600, 0x700, 0x800];
    for reverse in [false, true] {
        if reverse {
            cards.reverse();
        }
        let mut table = Table::<DefaultAlloc>::new();
        for (&gpu, &(_, z, ref pbl)) in ids.iter().zip(&cards) {
            table.set_retired_pfns(gpu, pbl).unwrap();
            table.set_zebra(gpu, Some(z)).unwrap();
        }
        let ready = Barrier::new(4);
        // Four independent first opens and request streams. As with the
        // kernel RM lock, only the shared Table mutator is serialized.
        // Service in rounds to force constant changes of video_cache_gpu.
        thread::scope(|scope| {
            let mut queues = Vec::new();
            for (&gpu, &(sn, mask, ref pbl)) in ids.iter().zip(&cards) {
                let (tx, rx) = mpsc::sync_channel(0);
                let (reply, responses) = mpsc::channel::<Vec<Extent>>();
                queues.push((gpu, rx, reply));
                let barrier = &ready;
                let z = table.zebra_for(gpu).unwrap();
                assert!(core::ptr::eq(z.0, mask.0));
                scope.spawn(move || {
                    barrier.wait();
                    let p = first_open_filtered(Inputs { framebuffer_range: 0x20a, hidden_bytes: 0x809_1000,
                        ltc_geometry: 0x401c_0002, ltc_count: 16, workaround: false,
                        attribute_bytes: 0, other_heap_bytes: 0 }, None, None, Some(z)).unwrap();
                    let mut heap = p.heap_after_test().unwrap();
                    let a = init_locked(&mut heap, InitLockedRequests { wpr: Some(WPR_REQUEST_GV100),
                        wpr_shadow: true, pmu_instance_block: true, pmu_surface_bytes: Some(0x20_7a00) }).unwrap();
                    let mut seen = std::vec![0u64; 1 << 17];
                    let mut check = |base: u64, len: u64| {
                        assert!(mask.clean(base, len));
                        for pf in (base >> 12)..((base + len) >> 12) {
                            let v = &mut seen[(pf >> 6) as usize];
                            let bit = 1u64 << (pf & 63);
                            assert_eq!(*v & bit, 0);
                            *v |= bit;
                        }
                    };
                    check(p.reserved_base, p.reserved_size);
                    for part in [a.wpr_primary, a.wpr_shadow, a.pmu_instance_block] {
                        let r = part.unwrap(); check(r.address, r.bytes);
                    }
                    let base = a.pmu_surface.unwrap().address;
                    for i in 0..3 { check(a.surface_map.page(base, 0x207a00, base + (i << 20)), 1 << 20); }
                    for _ in 0..ROUNDS {
                        tx.send(256u64 << 20).unwrap();
                        let mut total = 0;
                        for e in responses.recv().unwrap() {
                            let size = e.last - e.base + 1;
                            check(e.base, size);
                            total += size;
                        }
                        assert_eq!(total, 256 << 20);
                    }
                    for &p in pbl { assert_eq!(seen[(p >> 6) as usize] & (1 << (p & 63)), 0); }
                    std::println!("reverse={reverse} 0000:{:02x}:00.0 {sn} BAR2={:#x} WPR={:#x} PMU={base:#x} chunks={ROUNDS}",
                        gpu >> 8, p.reserved_base, a.wpr_primary.unwrap().address);
                });
            }
            for round in 0..ROUNDS {
                for (gpu, rx, reply) in &queues {
                    let len = rx.recv().unwrap();
                    let mut b = make_video_block(len, 2, FLAG_ALIGNMENT_FORCE, PAGE_2M);
                    put(&mut b, 24, (2 << 27) | (3 << 23));
                    table.prepare_zebra_user(*gpu, &mut b);
                    let v = table.video_alloc(*gpu, &mut b, &region).unwrap();
                    assert_eq!((v.size, v.page), (len, PAGE_4K));
                    let mut obj = video_object(*gpu, *gpu + round, v.offset, len, v.scatter_id);
                    if let Backing::Video { page, .. } = &mut obj.backing {
                        *page = v.page;
                    }
                    table.insert(obj).unwrap();
                    let mut ext = Vec::new();
                    table
                        .visit_video_extents(v.offset, len, v.scatter_id, |e| {
                            ext.push(e);
                            Ok(())
                        })
                        .unwrap();
                    reply.send(ext).unwrap();
                }
            }
        });
        for (&gpu, &(_, z, _)) in ids.iter().zip(&cards) {
            let holes: u64 = z.0[..((region.last + 1) >> 18) as usize]
                .iter()
                .map(|w| u64::from(w.count_ones()) << 12)
                .sum();
            assert_eq!(
                table.video_heap_stats(gpu, window).unwrap().0,
                holes + (u64::from(ROUNDS) << 28)
            );
            for round in 0..ROUNDS {
                let obj = table.remove(1, gpu + round).unwrap();
                table.release_video_scatter(obj.backing);
            }
            assert_eq!(table.video_heap_stats(gpu, window).unwrap().0, holes);
            table.set_zebra(gpu, None).unwrap();
            assert!(!table.zebra_active(gpu));
        }
        assert_eq!(table.scatter_segment_count(), 0);
    }
}
#[test]
fn zebra_mixed_three_live_maps_and_broken_subchannel() {
    use crate::mmu::placement::{first_open_filtered, Inputs};
    use std::{boxed::Box, vec::Vec};
    let mut t = Table::<DefaultAlloc>::new();
    let root = std::env::var_os("NV_RS_ZEBRA_MAPS");
    let names = std::env::var("NV_RS_ZEBRA_SERIALS")
        .unwrap_or_else(|_| std::string::String::from("BOARD01,BOARD02,BOARD03,BOARD04"));
    let serials: Vec<_> = names.split(',').collect();
    assert_eq!(serials.len(), 4);
    for (gpu, sn, weight) in [(0x401, serials[0], 262397), (0x600, serials[2], 1181766)] {
        let words = if let Some(dir) = &root {
            let data =
                std::fs::read(std::path::Path::new(dir).join(std::format!("zebra-{sn}.zmap")))
                    .unwrap();
            assert_eq!(&data[0..8], b"NVRSZMP6");
            assert_eq!(&data[16..16 + sn.len()], sn.as_bytes());
            assert_eq!(data.len(), 64 + (1 << 20));
            let bits: Vec<u64> = data[64..]
                .as_chunks::<8>()
                .0
                .iter()
                .copied()
                .map(u64::from_le_bytes)
                .collect();
            assert_eq!(bits.iter().map(|w| w.count_ones()).sum::<u32>(), weight);
            std::println!("V6 {sn}: {weight} raw bad pages");
            bits
        } else {
            std::println!("No private V6 fixtures; using synthetic 32 GiB mask");
            std::vec![0; 1 << 17]
        };
        t.set_zebra(gpu, Some(Zebra(Box::leak(words.into_boxed_slice()))))
            .unwrap();
    }
    let bits = Box::leak(std::vec![0; 1 << 16].into_boxed_slice());
    for band in bits.as_chunks_mut::<8>().0 {
        band[4..].fill(u64::MAX);
    }
    t.set_zebra(0x807, Some(Zebra(bits))).unwrap();
    for gpu in [0x807, 0x401, 0x600, 0x807] {
        let z = t.zebra_for(gpu).unwrap();
        let small = gpu == 0x807;
        assert_eq!(z.bytes(), if small { 16 << 30 } else { 32 << 30 });
        if small {
            assert_eq!(
                z.runs(0, u64::MAX, true, |a, b| Some((a, b))),
                Some((z.bytes() - (2 << 20), z.bytes() - (1 << 20) - 1))
            );
        }
        for ltc_count in if small { [8, 16] } else { [16, 16] } {
            let input = Inputs {
                framebuffer_range: if small { 0x209 } else { 0x20a },
                hidden_bytes: 0x809_1000,
                ltc_geometry: 0x401c_0002,
                ltc_count,
                workaround: false,
                attribute_bytes: 0,
                other_heap_bytes: 0,
            };
            let placed = first_open_filtered(input, None, None, Some(z)).unwrap();
            assert!(z.clean(placed.reserved_base, placed.reserved_size));
        }
        let region = VideoRegion {
            base: 0,
            last: z.bytes() - (512 << 20) - 1,
        };
        let mut b = make_video_block(32 << 20, 2, FLAG_ALIGNMENT_FORCE, PAGE_2M);
        put(&mut b, 24, (2 << 27) | (3 << 23));
        t.prepare_zebra_user(gpu, &mut b);
        let v = t.video_alloc(gpu, &mut b, &region).unwrap();
        let mut n = 0;
        t.visit_video_extents(v.offset, v.size, v.scatter_id, |e| {
            let len = e.last - e.base + 1;
            assert!(z.clean(e.base, len));
            n += len;
            Ok(())
        })
        .unwrap();
        assert_eq!(n, 32 << 20);
        t.release_video_scatter(video_object(gpu, gpu, v.offset, n, v.scatter_id).backing);
    }
}
