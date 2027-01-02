/* Included once by pci_adapter.c. Probe has already matched pci_target.
 * Destructive only on an explicit Zebra opt-in and a qualified GV100. */
#include <linux/bitmap.h>
#include <linux/vmalloc.h>
#include <linux/sched/signal.h>
#include <linux/crc32.h>
#include <linux/firmware.h>
#include <linux/sysfs.h>
#include <linux/ktime.h>

#include "zebra_format.h"
#define Z_MAX_GPUS 16
#define Z_BATCH_MB 128U
#define Z_MIB (1U << 20)
#define Z_WINDOW 0x1700
#define Z_PRAMIN 0x700000

static bool v100_zebra_mask, v100_zebra_cache = true, v100_zebra_rescan;
static bool v100_zebra_auto_fastcheck = true;
/* Zebra-only lab injection: skip the selected PROM reads, never fake fuses. */
static unsigned int v100_zebra_sim_inforom_fault;
static unsigned int v100_nvlink_disable_mask = 0;
module_param(v100_nvlink_disable_mask, uint, 0444);
MODULE_PARM_DESC(v100_nvlink_disable_mask, "GV100 disabled NVLink ports, bits 0..5 (default 0)");
static unsigned int v100_zebra_quarantine_test_pfn = U32_MAX;
module_param(v100_zebra_quarantine_test_pfn, uint, 0444);
MODULE_PARM_DESC(v100_zebra_quarantine_test_pfn, "Self-test: exclude one physical PFN from each applicable Zebra RM heap (UINT_MAX=off)");
module_param(v100_zebra_sim_inforom_fault, uint, 0444);
static unsigned int v100_zebra_frame_share = 100;
module_param(v100_zebra_frame_share, uint, 0444);
MODULE_PARM_DESC(v100_zebra_frame_share, "Zebra: percent of the free clean 64 KiB frames one bulk allocation may take, leaving the rest to later ones (1..100, default 100)");
MODULE_PARM_DESC(v100_zebra_sim_inforom_fault, "Simulate InfoROM faults: 1=OBD, 2=PBL, 3=both (default 0)");
static char *v100_zebra_rescan_serial = "";
module_param(v100_zebra_auto_fastcheck, bool, 0444);
module_param(v100_zebra_rescan_serial, charp, 0400);
module_param(v100_zebra_mask, bool, 0444);
module_param(v100_zebra_cache, bool, 0444);
module_param(v100_zebra_rescan, bool, 0444);
MODULE_PARM_DESC(v100_zebra_mask, "GV100 16/32 GiB per-device retirement; destructive on miss (off by default)");
MODULE_PARM_DESC(v100_zebra_cache, "Read per-OBD or fallback ECID .zmap from firmware (default on)");
MODULE_PARM_DESC(v100_zebra_rescan, "Bypass .zmap for a full destructive scan (default off)");

MODULE_PARM_DESC(v100_zebra_auto_fastcheck, "Sample idle VRAM before deep scan on first boot");
MODULE_PARM_DESC(v100_zebra_rescan_serial, "Force deep scan of just one OBD serial or fallback ECID");

/* V6.1: immutable, parallel arrays. Separate selectors allow XBAR-only cards. */
static char *v100_no_pmgr_sn[Z_MAX_GPUS], *v100_zebra_fabric_sn[Z_MAX_GPUS];
static unsigned int v100_zebra_fabric_ndiv[Z_MAX_GPUS], v100_zebra_fabric_mask[Z_MAX_GPUS];
static unsigned int z_npm, z_nsn, z_ndiv, z_nmask;
module_param_array(v100_no_pmgr_sn, charp, &z_npm, 0400);
module_param_array(v100_zebra_fabric_sn, charp, &z_nsn, 0400);
module_param_array(v100_zebra_fabric_ndiv, uint, &z_ndiv, 0400);
module_param_array(v100_zebra_fabric_mask, uint, &z_nmask, 0400);
MODULE_PARM_DESC(v100_no_pmgr_sn, "OBD list: omit optional PMGR on boot rail; no measured power");
MODULE_PARM_DESC(v100_zebra_fabric_sn, "OBD list for follower ceilings (legacy single OBD defaults to no_pmgr_sn)");
MODULE_PARM_DESC(v100_zebra_fabric_ndiv, "Follower ceilings 74..163, one per selected OBD");
MODULE_PARM_DESC(v100_zebra_fabric_mask, "Domain bits per ceiling: XBAR=1 NVD=2 SYS=4; omitted=7");

static int zebra_profile(struct nv_rs_pci *p, const char *serial)
{
    unsigned int i, j;
    char **sns = z_nsn ? v100_zebra_fabric_sn : v100_no_pmgr_sn;
    bool omit = false;
    u32 packed = 0;

    if (z_nsn != z_ndiv && !(z_nsn == 0 && z_ndiv == 1 && z_npm == 1))
        return -EINVAL;
    if (z_nmask && z_nmask != z_ndiv)
        return -EINVAL;
    for (i = 0; i < z_npm; ++i)
        omit |= !strcmp(serial, v100_no_pmgr_sn[i]);
    for (i = 0; i < z_ndiv; ++i) {
        u32 cap = v100_zebra_fabric_ndiv[i];
        u32 mask = z_nmask ? v100_zebra_fabric_mask[i] : 7;

        if (!*sns[i] || cap < 74 || cap > 163 || !mask || mask > 7)
            return -EINVAL;
        for (j = 0; j < i; ++j)
            if (!strcmp(sns[i], sns[j]))
                return -EINVAL;
        if (!strcmp(serial, sns[i]))
            packed = cap | (mask << 16);
    }
    p->zebra_no_pmgr = omit;
    p->zebra_fabric = packed;
    return 0;
}

struct zebra_entry {
    struct pci_dev *pdev;
    char serial[21];
    bool from_cache, force, healthy, info_ready;
    u32 pfns, fb, elapsed_ms;
    struct device_attribute info;
    struct device_attribute metrics;
    bool metrics_ready, ecid, open_loop;
    int pbl;
    u32 links, test, xbar_cap, xbar, sys, nvd, mem;
    u64 bios, session_faults;
    u32 steps;
    unsigned int raw, added, total;
    unsigned long *bad;
    struct zebra_zmap *image;
    struct bin_attribute attr;
};
static DEFINE_MUTEX(zebra_lock);
static DEFINE_MUTEX(zebra_prom_lock); /* only the Rust PROM scratch, never the sweep */
static struct zebra_entry zebra_slots[Z_MAX_GPUS];
/* Zebra(&'static BadPfns) can outlive .remove(). No published map is
 * overwritten or freed on rebind. Bound memory even under repeated manual
 * bind/unbind: unload before the 65th publication. No BDF-based map reuse. */
static unsigned long *zebra_frozen[64];
static unsigned int zebra_generations;
extern int nv_rs_zebra_read_serial(struct nv_rs_pci *p, char *out, bool use_ecid);
extern int nv_rs_zebra_read_pbl(struct nv_rs_pci *p, u32 *out, u32 capacity, u32 pfns);
extern bool nv_rs_disable_ecc(void);

/* The PCI token pins the devm slot during callbacks. Sysfs only reads
 * snapshots and never acquires the RM lock or dereferences a PCI token. */
u32 nv_rs_nvlink_disable_mask(void);
u32 nv_rs_zebra_test_pfn(void);
u32 nv_rs_zebra_frame_share(void);
void nv_rs_zebra_test_result(struct nv_rs_pci *p, u32 pfn, bool added);
void nv_rs_nvlink_publish(struct nv_rs_pci *p, u32 active, u32 masked, u32 failed);
void nv_rs_zebra_open_loop(struct nv_rs_pci *p);
void nv_rs_zebra_hbm_stats(struct nv_rs_pci *p, u64 delta, u32 steps);
void nv_rs_zebra_bios(struct nv_rs_pci *p, u32 version, u8 oem);
void nv_rs_zebra_clocks(struct nv_rs_pci *p, u32 xbar, u32 sys, u32 nvd, u32 mem);

u32 nv_rs_nvlink_disable_mask(void) { return v100_nvlink_disable_mask & 63; }
u32 nv_rs_zebra_test_pfn(void) { return v100_zebra_quarantine_test_pfn; }
u32 nv_rs_zebra_frame_share(void) { return v100_zebra_frame_share; }

void nv_rs_zebra_test_result(struct nv_rs_pci *p, u32 pfn, bool added)
{
    if (p->zebra_stats) {
        WRITE_ONCE(p->zebra_stats->test, (pfn + 1) | ((u32)added << 31));
        dev_info(&p->pdev->dev, "Zebra RM quarantine self-test PFN=%u added=%u\n", pfn, added);
    }
}

void nv_rs_nvlink_publish(struct nv_rs_pci *p, u32 active, u32 masked, u32 failed)
{
    u32 bits = active | (masked << 8) | (failed << 16);
    unsigned int i;

    if (p->zebra_stats) {
        if (READ_ONCE(p->zebra_stats->links) == bits)
            return;
        WRITE_ONCE(p->zebra_stats->links, bits);
    }
    for (i = 0; i < 6; i++)
        dev_info(&p->pdev->dev, "NVLink L%u: %s\n", i,
                 (active >> i) & 1 ? "ACTIVE" : (failed >> i) & 1 ? "FAILED" :
                 (masked >> i) & 1 ? "MASKED" : "OFF");
}

/* Single writer: the device's 1 Hz PMU poller. */
void nv_rs_zebra_hbm_stats(struct nv_rs_pci *p, u64 delta, u32 steps)
{
    struct zebra_entry *e = p->zebra_stats;
    if (e) {
        u64 old = READ_ONCE(e->session_faults);
        WRITE_ONCE(e->session_faults, delta > U64_MAX - old ? U64_MAX : old + delta);
        WRITE_ONCE(e->steps, steps);
    }
}

void nv_rs_zebra_open_loop(struct nv_rs_pci *p)
{
    if (p->zebra_stats)
        WRITE_ONCE(p->zebra_stats->open_loop, true);
}

void nv_rs_zebra_bios(struct nv_rs_pci *p, u32 version, u8 oem)
{
    if (p->zebra_stats)
        WRITE_ONCE(p->zebra_stats->bios, ((u64)version << 8) | oem);
}

void nv_rs_zebra_clocks(struct nv_rs_pci *p, u32 xbar, u32 sys, u32 nvd, u32 mem)
{
    struct zebra_entry *e = p->zebra_stats;
    if (e) {
        WRITE_ONCE(e->xbar, xbar);
        WRITE_ONCE(e->sys, sys);
        WRITE_ONCE(e->nvd, nvd);
        WRITE_ONCE(e->mem, mem);
    }
}

static ssize_t zebra_metrics(struct device *dev, struct device_attribute *attr, char *buf)
{
    struct zebra_entry *e = container_of(attr, struct zebra_entry, metrics);
    u32 links = READ_ONCE(e->links), test = READ_ONCE(e->test);

    return sysfs_emit(buf, "ecid=%u pbl=%d pbl_added=%u test_pfn=%u test_added=%u "
                      "active=%u masked=%u failed=%u open_loop=%u xbar_cap=%u "
                      "xbar_khz=%u sys_khz=%u nvd_khz=%u mem_khz=%u bios=%llu gr_kib=64 "
                      "session_faults=%llu hbm_steps=%u\n",
                      e->ecid, e->pbl, e->added, (test & 0x7fffffffU) - 1, test >> 31,
                      links & 63, (links >> 8) & 63, (links >> 16) & 63,
                      READ_ONCE(e->open_loop), e->xbar_cap, READ_ONCE(e->xbar),
                      READ_ONCE(e->sys), READ_ONCE(e->nvd), READ_ONCE(e->mem),
                      (unsigned long long)READ_ONCE(e->bios),
                      (unsigned long long)READ_ONCE(e->session_faults), READ_ONCE(e->steps));
}

void nv_rs_zebra_exit(void)
{
    while (zebra_generations)
        vfree(zebra_frozen[--zebra_generations]);
}

static ssize_t zebra_info(struct device *dev, struct device_attribute *attr, char *buf)
{
    struct zebra_entry *e = container_of(attr, struct zebra_entry, info);
    return sysfs_emit(buf, "%s %s %u %u %u\n", e->serial,
                      e->from_cache ? "CACHED" : e->healthy ? "HEALTHY" : "CALIBRATED",
                      e->pfns, e->total, e->elapsed_ms);
}

static bool zebra_load(struct zebra_entry *e)
{
    const struct firmware *fw;
    const struct zebra_zmap *z;
    char path[80];
    int rc;
    bool ok = false;

    if (!v100_zebra_cache || e->force)
        return false;
    snprintf(path, sizeof(path), "nvidia-rs/zebra/zebra-%s.zmap", e->serial);
    rc = request_firmware_direct(&fw, path, &e->pdev->dev);
    if (rc) {
        dev_info(&e->pdev->dev, "Zebra V100 firmware %s: %d\n", path, rc);
        if (rc != -ENOENT)
            e->force = true;
        return false;
    }
    z = (const struct zebra_zmap *)fw->data;
    ok = zebra_decode(z, fw->size, e->serial, e->pfns, e->bad);
    if (ok) {
        e->raw = le32_to_cpu(z->raw_bad_pfns);
        memcpy(e->image, z, fw->size);
    } else {
        e->force = true; /* never downgrade a corrupt map to a clean sample */
        dev_warn(&e->pdev->dev, "Zebra V100 invalid firmware %s; rejecting\n", path);
    }
    release_firmware(fw);
    return ok;
}

static void zebra_snapshot(struct zebra_entry *e)
{
    struct zebra_zmap *z = e->image; /* vzalloc: canonical zero padding */
    memcpy(z->magic, "NVRSZMP7", 8);
    z->version = cpu_to_le32(2);
    z->total_pfns = cpu_to_le32(e->pfns);
    strscpy(z->serial, e->serial, sizeof(z->serial));
    e->raw = bitmap_weight(e->bad, e->pfns);
    z->raw_bad_pfns = cpu_to_le32(e->raw);
    memcpy(z->bits, e->bad, e->pfns / 8);
    z->crc = cpu_to_le32(zebra_crc(z, e->pfns));
}

static ssize_t zebra_read(struct file *file, struct kobject *kobj,
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 13, 0)
                          const struct bin_attribute *attr, char *buf,
#else
                          struct bin_attribute *attr, char *buf,
#endif
                          loff_t off, size_t count)
{
    const struct zebra_entry *e = attr->private;
    if (off < 0 || kobj != &e->pdev->dev.kobj)
        return -EINVAL;
    if (off >= attr->size)
        return 0;
    count = min_t(size_t, count, attr->size - off);
    memcpy(buf, (const char *)e->image + off, count);
    return count;
}

/* Visible only after a validated image is ready. Remove drains readers
 * before going anywhere near the binding's raw bytes or reusing its slot. */
static void zebra_release(void *data)
{
    struct zebra_entry *e = data;
    if (e->metrics_ready)
        device_remove_file(&e->pdev->dev, &e->metrics);
    if (e->info_ready)
        device_remove_file(&e->pdev->dev, &e->info);
    if (e->attr.private)
        device_remove_bin_file(&e->pdev->dev, &e->attr);
    vfree(e->image);
    mutex_lock(&zebra_lock);
    memset(e, 0, sizeof(*e));
    mutex_unlock(&zebra_lock);
}

static struct zebra_entry *zebra_reserve(struct pci_dev *d, const char *serial)
{
    struct zebra_entry *e = NULL;
    unsigned int i;
    mutex_lock(&zebra_lock);
    for (i = 0; i < ARRAY_SIZE(zebra_slots); ++i) {
        struct zebra_entry *s = &zebra_slots[i];
        if (!s->pdev) {
            e = s;
            continue;
        }
        /* The stock-compatible RM ID encodes domain:bus:slot, not
         * function. Never let two functions alias a single RM ID. */
        if ((s->pdev->bus == d->bus && PCI_SLOT(s->pdev->devfn) == PCI_SLOT(d->devfn)) ||
            !strcmp(s->serial, serial)) {
            e = ERR_PTR(-EEXIST);
            goto out;
        }
    }
    if (!e || zebra_generations == ARRAY_SIZE(zebra_frozen)) {
        e = ERR_PTR(-ENOSPC);
        goto out;
    }
    e->pdev = d;
    strscpy(e->serial, serial, sizeof(e->serial));
out:
    mutex_unlock(&zebra_lock);
    return e;
}

bool nv_rs_vram_zebra_active(struct nv_rs_pci *p)
{
    return v100_zebra_mask && p && p->zebra;
}

bool nv_rs_zebra_no_pmgr(struct nv_rs_pci *p)
{
    return nv_rs_vram_zebra_active(p) && p->zebra_no_pmgr;
}

u32 nv_rs_zebra_fabric_cap(struct nv_rs_pci *p)
{
    return nv_rs_vram_zebra_active(p) ? p->zebra_fabric : 0;
}

const unsigned long *nv_rs_vram_bad_map(struct nv_rs_pci *p)
{
    return nv_rs_vram_zebra_active(p) ? p->zebra : NULL;
}

u32 nv_rs_vram_total_pfns(struct nv_rs_pci *p)
{
    return nv_rs_vram_zebra_active(p) ? p->zebra_pfns : 0;
}

bool nv_rs_vram_pfn_is_clean(struct nv_rs_pci *p, u64 pfn)
{
    return pfn < nv_rs_vram_total_pfns(p) && !test_bit(pfn, p->zebra);
}

bool nv_rs_vram_range_is_clean(struct nv_rs_pci *p, u64 start, u64 count)
{
    u32 limit = nv_rs_vram_total_pfns(p);
    if (start >= limit || !count || count > limit - start)
        return false;
    return find_next_bit(p->zebra, start + count, start) == start + count;
}

/* Exclusive top. Skip directly below the highest obstruction. */
u64 nv_rs_vram_find_clean_range_down(struct nv_rs_pci *p, u64 top, u64 floor,
                                     u64 count, u64 align)
{
    if (!is_power_of_2(align) || !count || top > nv_rs_vram_total_pfns(p))
        return U64_MAX;
    while (top >= count) {
        u64 base = (top - count) & ~(align - 1), end = base + count;
        if (base < floor)
            break;
        while (end > base && !test_bit(end - 1, p->zebra))
            end--;
        if (end == base)
            return base;
        top = end - 1;
    }
    return U64_MAX;
}

static u32 zebra_word(u64 addr, u32 invert)
{
    u64 x = addr ^ 0xa5a55a5adeadbeefULL;
    x = (x ^ (x >> 33)) * 0xff51afd7ed558ccdULL;
    return (u32)(x ^ (x >> 33)) ^ invert;
}

/* V5.1: full-sector excitation, second half readback. The original two
 * global scans remain unchanged. Some GV100s pass sparse dword writes but
 * corrupt bytes +16..31 after a whole sector has been written. Never touch
 * a WPR or a previous exclusion; 'bad' already contains both here. */
static bool zebra_sector_page(void __iomem *b, u32 pfn, bool verify, u32 inv)
{
    u32 off, k, base = (pfn & 255) << 12;
    u64 pa = (u64)pfn << 12;
    for (off = 0; off < 4096; off += 32) {
        void __iomem *s = b + Z_PRAMIN + base + off;
        if (verify) {
            if (readl(s + 16) != zebra_word(pa + off + 16, inv))
                return true;
        } else {
            for (k = 0; k < 32; k += 4)
                writel(zebra_word(pa + off + k, inv), s + k);
        }
    }
    return false;
}

static bool zebra_live(struct nv_rs_pci *p)
{
    return !nv_rs_pci_io_blocked(p) && readl(p->bar0) == 0x140000a1;
}

static bool zebra_sector_window(struct nv_rs_pci *p, u32 saved, u32 mib)
{
    void __iomem *b = p->bar0;
    u32 w = (saved & 0xfc000000U) | (mib << 4);
    if (!zebra_live(p) || fatal_signal_pending(current))
        return false;
    writel(w, b + Z_WINDOW);
    return readl(b + Z_WINDOW) == w;
}

/* Idle device only. WPR present => do not attempt a clean fast path. Write
 * all samples before reading, so 4 GiB aliases and L2 hits cannot mask a
 * failed lane. Keep evidence separate until after the deep sector pilot. */
static noinline int zebra_fastcheck(struct nv_rs_pci *p, struct zebra_entry *e, u32 saved)
{
    u32 rd, m, off, k, limit = e->pfns >> 8;
    int errors = 0;
    for (rd = 0; rd < 2; ++rd) {
        for (m = 0; m < limit; ++m) {
            if (!zebra_sample(m, limit))
                continue;
            if (!zebra_sector_window(p, saved, m))
                return -EIO;
            for (off = 0; off < Z_MIB; off += 32) {
                if (!(off & 4095) && !zebra_live(p)) return -ENODEV;
                void __iomem *s = p->bar0 + Z_PRAMIN + off;
                u64 pa = ((u64)m << 20) + off;
                for (k = 0; k < 32; k += 4) {
                    u32 want = zebra_word(pa + k, 0);
                    if (!rd)
                        writel(want, s + k);
                    else if (readl(s + k) != want) {
                        __set_bit(pa >> 12, (unsigned long *)e->image->bits);
                        ++errors;
                    }
                }
            }
            cond_resched();
        }
    }
    return errors;
}

/* A 16/32 GiB aperture has 2^13/2^14 pairs of MiB. For each parity,
 * measure group 0 and the unit vectors. Learn a translated quartet
 * only when every sample is exactly a coset of the same four slots.
 * No serial, channel number, address constants or imported maps. */
static noinline int zebra_sector_scan(struct nv_rs_pci *p, unsigned long *bad,
                                      u32 saved, u32 parity, u32 groups)
{
    void __iomem *b = p->bar0;
    u8 origin[15] = {}, shape[4] = {}, idx[4];
    u32 rd, row, n, k, m, pf, j, group, inv, pass, start, base;
    unsigned int sampled = 0, matched = 0, hits = 0, prior = 0, inferred = 0;
    bool fit = true;
    u32 dimensions = ilog2(groups);

    for (rd = 0; rd < 2; ++rd) {
        for (row = 0; row <= dimensions; ++row) {
            m = parity | (row ? (1U << row) : 0U);
            if (!zebra_sector_window(p, saved, m))
                return -EIO;
            n = 0;
            for (k = 0; k < 256; ++k) {
                pf = (m << 8) | k;
                if (test_bit(pf, bad))
                    continue;
                if (!zebra_live(p)) return -ENODEV;
                if (zebra_sector_page(b, pf, rd, 0)) {
                    __set_bit(pf, bad);
                    if (n < 4)
                        idx[n] = k;
                    ++n;
                }
            }
            cond_resched();
            if (!rd)
                continue;
            sampled += n;
            dev_info(&p->pdev->dev, "zebra sector pilot MiB=%u new=%u\n", m, n);
            if (n != 4) {
                fit = false;
                continue;
            }
            ++matched;
            origin[row] = idx[0];
            if (!row) {
                for (j = 0; j < 4; ++j)
                    shape[j] = idx[j] ^ idx[0];
                if ((shape[1] ^ shape[2]) != shape[3])
                    fit = false;
            }
            for (j = 0; j < 4; ++j)
                if ((idx[j] ^ idx[0]) != shape[j])
                    fit = false;
        }
    }
    dev_info(&p->pdev->dev, "zebra sector parity=%u new=%u quartets=%u fit=%u\n",
             parity, sampled, matched, fit);
    if (!fit)
        return matched >= 8 ? -EIO : 0;

    /* Predictions select probes, not usable pages. Each sweep writes the
     * whole candidate set before verification to evict the earlier data.
     * Retry clean readbacks inverted. A supported quartet is quarantined
     * as a whole; refuse to publish if any group lacks local evidence. */
    for (pass = 0; pass < 2; ++pass) {
        inv = pass ? U32_MAX : 0;
        for (rd = 0; rd < 2; ++rd) {
            for (start = 0; start < groups; ++start) {
                group = pass ? groups - 1 - start : start;
                m = (group << 1) | parity;
                base = origin[0];
                for (j = 0; j < dimensions; ++j)
                    if (group & (1U << j))
                        base ^= origin[j + 1] ^ origin[0];
                if (!zebra_sector_window(p, saved, m))
                    return -EIO;
                n = 0;
                for (j = 0; j < 4; ++j) {
                    pf = (m << 8) | (base ^ shape[j]);
                    if (test_bit(pf, bad)) {
                        if (!pass && !rd)
                            ++prior;
                        ++n;
                        continue;
                    }
                    if (!zebra_live(p)) return -ENODEV;
                    if (zebra_sector_page(b, pf, rd, inv)) {
                        __set_bit(pf, bad);
                        ++hits;
                        ++n;
                    }
                }
                if (pass && rd && n < 4) {
                    if (!n)
                        return -EIO;
                    for (j = 0; j < 4; ++j)
                        __set_bit((m << 8) | (base ^ shape[j]), bad);
                    inferred += 4 - n;
                }
                if (!(start & 127))
                    cond_resched();
            }
        }
    }
    dev_info(&p->pdev->dev, "zebra sector validated parity=%u prior=%u hits=%u inferred=%u\n",
             parity, prior, hits, inferred);
    if (prior + hits + inferred != groups * 4 || hits * 100 < groups * 396)
        return -EIO;

    /* Full-bandwidth, variable-data CUDA traffic also implicated the
     * PFN-bit-1 partner of the measured quartet. Only after strong local
     * confirmation of this shape quarantine its companions too. Count
     * these separately: a guard is not a PRAMIN mismatch. */
    if (shape[1] == 4 && shape[2] == 89 && shape[3] == 93) {
        unsigned int guards = 0;
        for (group = 0; group < groups; ++group) {
            m = (group << 1) | parity;
            base = origin[0];
            for (j = 0; j < dimensions; ++j)
                if (group & (1U << j))
                    base ^= origin[j + 1] ^ origin[0];
            for (j = 0; j < 4; ++j) {
                pf = (m << 8) | (base ^ shape[j]);
                if (!test_bit(pf, bad))
                    return -EIO;
                if (!__test_and_set_bit(pf ^ 2U, bad))
                    ++guards;
            }
        }
        dev_info(&p->pdev->dev, "zebra companion parity=%u guard4k=%u\n",
                 parity, guards);
    }
    return 0;
}

/* V5.2: an ECC-corrected read is not proof of a healthy PFN. On a
 * dense alternating half-band, one polarity of data can hide many
 * members. Validate each MiB independently, before the PBL union.
 * Partition the 256 slots by bit 1 XOR bit 7. Learn the bad side in
 * each MiB; never infer the side of another MiB from its neighbours.
 * No write to ECC control, no change in address geometry or PBL units.
 * Return a separate quarantine count, not a count of measured errors. */
static noinline int zebra_ecc_half_band(unsigned long *bad, u32 parity, u32 limit)
{
    u32 m, k, fitted = 0, added = 0, dense = 0;
    for (m = parity; m < limit; m += 2) {
        u32 count[2] = { 0, 0 }, side;
        for (k = 0; k < 256; ++k)
            if (test_bit((m << 8) | k, bad))
                ++count[((k >> 1) ^ (k >> 7)) & 1];
        side = count[1] > count[0];
        if (count[side] >= 80)
            ++dense;
        if (count[side] < 80 || count[side ^ 1] > 4)
            continue;
        ++fitted;
        for (k = 0; k < 256; ++k)
            if ((((k >> 1) ^ (k >> 7)) & 1) == side &&
                !__test_and_set_bit((m << 8) | k, bad))
                ++added;
    }
    /* A partial dense fit is ambiguous. Caller discards this unpublished
     * bitmap; never silently publish gaps or a partially inferred band. */
    if (dense && fitted != limit / 2)
        return -EIO;
    return (int)added;
}

static noinline int zebra_build(struct nv_rs_pci *p, struct zebra_entry *e)
{
    unsigned long *bad = e->bad;
    void __iomem *b = p->bar0;
    u32 saved = readl(b + Z_WINDOW), pass, batch, readback, m, off, first, last, step;
    unsigned int clean64 = 0, clean4, bad_mib[2] = {}, clean_runs = 0, bad_runs = 0;
    unsigned int skipped = 0, added = 0, i;
    u32 retired[64], begin[2] = {}, end[2] = {};
    int count, errors = 0;
    u32 limit = e->pfns >> 8;
    u32 ecc = readl(b + 0x9a050c);
    int rc = -EIO;

    if (ecc == U32_MAX || ecc >> 20 == 0xbad || saved == U32_MAX)
        return -EIO;
    count = -EIO;
    if (!(v100_zebra_sim_inforom_fault & 2U)) {
        /* The only shared operation is the scratch used by the PROM decoder. */
        mutex_lock(&zebra_prom_lock);
        count = nv_rs_zebra_read_pbl(p, retired, ARRAY_SIZE(retired), e->pfns);
        mutex_unlock(&zebra_prom_lock);
    }
    if (!zebra_live(p)) return -ENODEV;
    e->pbl = count;
    if (count > (int)ARRAY_SIZE(retired))
        return -EIO; /* decoder contract violation, not a PROM read error */
    if (count < 0) {
        /* Unlike stock, Zebra can measure HBM2 directly. Never merge partial
         * decoder output or treat an unreadable list as evidence of health. */
        if (e->from_cache) {
            dev_warn(&p->pdev->dev, "InfoROM PBL unreadable/corrupt; using cached map without PBL overlay\n");
        } else {
            dev_warn(&p->pdev->dev, "InfoROM PBL unreadable/corrupt; forcing full deep HBM2 calibration\n");
            e->force = true;
        }
        count = 0;
    }
    /* Do not overwrite any protected WPR. MMU WPR_INFO is indexed;
     * unlike the PMU aperture this also works with SEC2 stopped. */
    for (m = 2; m <= 4; m += 2) {
        writel(m, b + 0x100cd4);
        first = readl(b + 0x100cd4);
        if (first == U32_MAX || !zebra_live(p)) return -ENODEV;
        writel(m + 1, b + 0x100cd4);
        last = readl(b + 0x100cd4);
        if (last == U32_MAX) return -ENODEV;
        dev_info(&p->pdev->dev, "zebra WPR%u info=%08x,%08x\n", m / 2, first, last);
        if ((first & 15) != m || (last & 15) != m + 1 || first >> 20 == 0xbad || last >> 20 == 0xbad)
            return -EIO;
        first >>= 4;
        last >>= 4;
        if (first <= last && first < e->pfns) {
            /* Last is the start PFN of the final 128 KiB granule. */
            last = min_t(u32, last + 32, e->pfns);
            begin[m / 2 - 1] = first;
            end[m / 2 - 1] = last;
            bitmap_set(bad, first, last - first);
            dev_info(&p->pdev->dev, "zebra skip WPR%u PFN=[%x,%x)\n", m / 2, first, last);
        }
    }
    skipped = bitmap_weight(bad, e->pfns) - e->raw;
    dev_info(&p->pdev->dev, "zebra ECC-off InfoROM PBL=%d skipped_WPR=%u\n", count, skipped);
    if (e->from_cache)
        goto merge;
    if (zebra_try_fast(v100_zebra_auto_fastcheck, e->force, count, skipped)) {
        errors = zebra_fastcheck(p, e, saved);
        if (errors < 0 || readl(b) != 0x140000a1 || readl(b + 0x100ce0) != e->fb ||
            readl(b + 0x9a050c) != ecc)
            goto out;
        if (!errors) {
            e->healthy = true;
            dev_info(&p->pdev->dev, "Zebra V100: HEALTHY_FASTPATH SN %s\n", e->serial);
            goto snapshot;
        }
    }
    if (errors || count)
        dev_warn(&p->pdev->dev, "Zebra V100: memory defects detected on SN %s, running one-time deep calibration...\n", e->serial);
    else
        dev_info(&p->pdev->dev, "Zebra V100: running deep calibration SN %s\n", e->serial);
    /* A 128 MiB write/read batch misses aliases 4 GiB apart. Complete
     * the ENTIRE write sweep before any verification. On pass 2
     * reverse the MiB order to expose both sides of cross-window aliases.
     * The batch is only a flush/progress interval (>=16 MiB of sectors).
     * Read in write order to displace the tail of the sweep from L2. */
    for (pass = 0; pass < 2; ++pass) {
        for (readback = 0; readback < 2; ++readback) {
            for (batch = 0; batch < limit; batch += Z_BATCH_MB) {
                for (step = batch; step < batch + Z_BATCH_MB; ++step) {
                    u32 window, stride;
                    m = pass ? limit - 1 - step : step;
                    window = (saved & 0xfc000000U) | (m << 4);
                    if (!zebra_live(p) || fatal_signal_pending(current))
                        goto out;
                    writel(window, b + Z_WINDOW);
                    if (readl(b + Z_WINDOW) != window)
                        goto out;
                    /* Sample every sector at the bottom, middle and top,
                     * including the PBL-rich region near the top. */
                    stride = (m < 32 || (m >= limit/2 && m < limit/2 + 32) || m >= limit - 96) ? 32 : 256;
                    for (off = 0; off < Z_MIB; off += stride) {
                        if (!(off & 4095) && !zebra_live(p)) return -ENODEV;
                        u64 addr = ((u64)m << 20) + off;
                        u32 want = zebra_word(addr, pass ? U32_MAX : 0);
                        /* Only WPRs are premarked. Do not suppress the
                         * reverse sweep of a page that failed pass 1. */
                        if (unlikely(skipped) &&
                            (((addr >> 12) >= begin[0] && (addr >> 12) < end[0]) ||
                             ((addr >> 12) >= begin[1] && (addr >> 12) < end[1])))
                            continue;
                        if (!readback)
                            writel(want, b + Z_PRAMIN + off);
                        else if (readl(b + Z_PRAMIN + off) != want)
                            __set_bit(addr >> 12, bad);
                    }
                    cond_resched();
                }
                if (readl(b) != 0x140000a1)
                    goto out;
                if (readback && !((batch + Z_BATCH_MB) % 4096))
                    dev_info(&p->pdev->dev, "zebra pass=%u completed=%u MiB\n", pass + 1, batch + Z_BATCH_MB);
            }
        }
    }
    /* Keep WPR and both V5 sweeps. Extra lane probes are monotone and
     * may only add exclusions. Always restore the window via out. */
    if (zebra_sector_scan(p, bad, saved, 0, limit/2) ||
        zebra_sector_scan(p, bad, saved, 1, limit/2) || readl(b) != 0x140000a1) {
        dev_err(&p->pdev->dev, "zebra sector validation failed\n");
        goto out;
    }
    dev_info(&p->pdev->dev, "zebra V5.2 ECC_CTL=%08x FECS=%08x FB_RANGE=%08x measured_map4k=%u\n",
             ecc, readl(b + 0x409660), readl(b + 0x100ce0),
             bitmap_weight(bad, e->pfns) - skipped);
    if (readl(b + 0x9a050c) != ecc || readl(b + 0x100ce0) != e->fb)
        goto out;
    if (ecc & 1) {
        /* WPR bits must not count as evidence for a dense stripe. */
        if (skipped)
            goto out;
        for (i = 0; i < 2; ++i) {
            int extra = zebra_ecc_half_band(bad, i, limit);
            dev_info(&p->pdev->dev, "zebra ECC band parity=%u guard4k=%d\n", i, extra);
            if (extra < 0)
                goto out;
        }
    }
    /* A skipped WPR was never tested. Keep those unknown pages quarantined
     * even if WPR moves on a subsequent boot. HIT overlays are never exported. */
    if (errors)
        bitmap_or(bad, bad, (unsigned long *)e->image->bits, e->pfns);
snapshot:
    zebra_snapshot(e);
merge:
    for (i = 0; i < count; ++i) {
        dev_info(&p->pdev->dev, "zebra PBL[%u]=%08x\n", i, retired[i]);
        if (retired[i] >= e->pfns)
            goto out;
        if (!__test_and_set_bit(retired[i], bad))
            added++;
    }
    for (m = 0; m < e->pfns; m += 256)
        if (!bitmap_empty(bad + m / BITS_PER_LONG, 256))
            bad_mib[(m >> 8) & 1]++;
    clean4 = e->pfns - bitmap_weight(bad, e->pfns);
    for (m = 0; m < e->pfns; m += 16)
        if (find_next_bit(bad, m + 16, m) == m + 16)
            clean64++;
    for (m = 0; m < e->pfns; ) {
        if (test_bit(m, bad)) {
            ++bad_runs;
            m = find_next_zero_bit(bad, e->pfns, m);
        } else {
            ++clean_runs;
            m = find_next_bit(bad, e->pfns, m);
        }
    }
    dev_info(&p->pdev->dev, "zebra global sweeps raw_bad4k=%u skipped_WPR=%u added_PBL=%u clean_runs=%u bad_runs=%u\n",
             e->raw, skipped, added, clean_runs, bad_runs);
    e->added = added;
    e->total = e->pfns - clean4;
    dev_info(&p->pdev->dev, "zebra clean4k=%u clean64k=%u bad4k=%u even_bad_MiB=%u odd_bad_MiB=%u\n",
             clean4, clean64, e->total, bad_mib[0], bad_mib[1]);
    rc = clean64 >= 32768 ? 0 : -ENOSPC;
out:
    if (!zebra_live(p)) return -ENODEV;
    if (e->from_cache)
        return rc; /* no PRAMIN writes on HIT */
    writel(saved, b + Z_WINDOW);
    if (readl(b + Z_WINDOW) != saved)
        return -EIO;
    return rc;
}

static int zebra_prepare(struct nv_rs_pci *p)
{
    struct pci_dev *d = p->pdev;
    struct zebra_entry *e;
    char serial[21] = {};
    bool use_ecid;
    u32 pfns, fb, ltc;
    ktime_t started = ktime_get();
    int rc;

    if (!v100_zebra_mask)
        return 0;
    if (!nv_rs_disable_ecc() || d->vendor != 0x10de || nv_rs_pci_is_primary_display(d) ||
        (d->class >> 8 != PCI_CLASS_DISPLAY_3D &&
         !(d->device == 0x1dba && d->class >> 8 == PCI_CLASS_DISPLAY_VGA)) ||
        (d->device == 0x1dba && d->subsystem_vendor == 0x10de && d->subsystem_device == 0x12eb))
        return -ENODEV;
    /* In addition to the 8 MiB PRAMIN check, require safe ECC_CTL access. */
    if (p->length < 0x9a0510 || IS_ENABLED(CONFIG_CPU_BIG_ENDIAN) || BITS_PER_LONG != 64)
        return -ENODEV;
    if (!zebra_live(p)) return -ENODEV;
    fb = readl(p->bar0 + 0x100ce0);
    ltc = readl(p->bar0 + 0x12006c);
    pfns = zebra_geometry(fb, ltc);
    if (!zebra_sku(d->device, pfns, readl(p->bar0)))
        return -ENODEV;
    /* Zebra-only fallback: preserve existing OBD keys and never substitute
     * a PCI location or shared placeholder for a missing chip identity. */
    use_ecid = v100_zebra_sim_inforom_fault & 1U;
    if (!use_ecid) {
        mutex_lock(&zebra_prom_lock);
        use_ecid = nv_rs_zebra_read_serial(p, serial, false) != 0;
        mutex_unlock(&zebra_prom_lock);
    }
    if (!zebra_live(p)) return -ENODEV;
    if (use_ecid) {
        if (nv_rs_zebra_read_serial(p, serial, true)) {
            dev_err(&d->dev, "Zebra V100 neither InfoROM OBD nor silicon fuse identity available\n");
            return -EIO;
        }
        dev_warn(&d->dev, "InfoROM OBD unavailable; falling back to silicon fuse identity %s\n", serial);
    }
    if (zebra_profile(p, serial))
        return -EINVAL;
    e = zebra_reserve(d, serial);
    if (IS_ERR(e))
        return PTR_ERR(e);
    e->pfns = pfns;
    e->ecid = use_ecid;
    e->xbar_cap = p->zebra_fabric & (1U << 16) ? p->zebra_fabric & 0xffff : 0;
    /* Bit 31 ensures the first training snapshot is logged even if all ports are OFF. */
    e->links = (1U << 31) | (nv_rs_nvlink_disable_mask() << 8);
    e->fb = fb;
    e->force = v100_zebra_rescan || !strcmp(serial, v100_zebra_rescan_serial);
    e->bad = vzalloc(pfns / 8);
    e->image = vzalloc(zebra_size(pfns));
    rc = -ENOMEM;
    if (!e->bad || !e->image)
        goto fail;
    e->from_cache = zebra_load(e);
    /* Only force after lookup: an ECID HIT must not write PRAMIN. */
    if (use_ecid && !e->from_cache)
        e->force = true;
    if (!e->from_cache)
        dev_info(&d->dev, "Zebra V100 cache MISS serial=%s MiB=%u LTC=%u\n", serial, pfns >> 8, ltc & 31);
    rc = zebra_live(p) ? zebra_build(p, e) : -ENODEV;
    if (!zebra_live(p)) rc = -ENODEV;
    if (rc) {
        if (rc == -EIO && !e->from_cache)
            dev_err(&d->dev, "Zebra V100 calibration I/O failure serial=%s\n", serial);
        goto fail;
    }
    sysfs_bin_attr_init(&e->attr);
    e->attr.attr.name = "nvidia_rs_zmap";
    e->attr.attr.mode = 0400;
    e->attr.size = zebra_size(pfns);
    e->attr.read = zebra_read;
    e->attr.private = e;
    rc = device_create_bin_file(&d->dev, &e->attr);
    if (rc) {
        e->attr.private = NULL;
        goto fail;
    }
    e->elapsed_ms = ktime_ms_delta(ktime_get(), started);
    sysfs_attr_init(&e->info.attr);
    e->info.attr.name = "nvidia_rs_zebra";
    e->info.attr.mode = 0444;
    e->info.show = zebra_info;
    rc = device_create_file(&d->dev, &e->info);
    if (rc)
        goto fail;
    e->info_ready = true;
    sysfs_attr_init(&e->metrics.attr);
    e->metrics.attr.name = "nvidia_rs_metrics";
    e->metrics.attr.mode = 0444;
    e->metrics.show = zebra_metrics;
    rc = device_create_file(&d->dev, &e->metrics);
    if (rc)
        goto fail;
    e->metrics_ready = true;
    mutex_lock(&zebra_lock);
    if (zebra_generations == ARRAY_SIZE(zebra_frozen)) {
        mutex_unlock(&zebra_lock);
        rc = -ENOSPC;
        goto fail;
    }
    zebra_frozen[zebra_generations++] = e->bad;
    mutex_unlock(&zebra_lock);
    /* Device-managed action covers failed probe as well as normal remove. */
    rc = devm_add_action_or_reset(&d->dev, zebra_release, e);
    if (rc)
        return rc;
    p->zebra_pfns = e->pfns;
    p->zebra_stats = e;
    p->zebra = e->bad;
    if (nv_rs_nvlink_disable_mask())
        dev_info(&d->dev, "NVLink disabled mask=%#x\n", nv_rs_nvlink_disable_mask());
    dev_info(&d->dev, "Zebra V100 cache %s serial=%s cached_bad4k=%u added_PBL=%u total_bad4k=%u clean4k=%u\n",
             e->from_cache ? "HIT" : "SCANNED", e->serial, e->raw, e->added,
             e->total, e->pfns - e->total);
    return 0;
fail:
    vfree(e->bad);
    zebra_release(e);
    return rc;
}
