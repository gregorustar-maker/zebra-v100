/* Shared by the kernel probe and the portable host test. Little endian only. */
#ifndef NV_RS_ZEBRA_FORMAT_H
#define NV_RS_ZEBRA_FORMAT_H
#define Z_16 (1U << 22)
#define Z_32 (1U << 23)
struct zebra_zmap {
    char magic[8];
    __le32 version, flags;
    char serial[24];
    __le32 raw_bad_pfns, crc, total_pfns;
    u8 reserved[12];
    u8 bits[];
};
static_assert(sizeof(struct zebra_zmap) == 64);
static_assert(offsetof(struct zebra_zmap, bits) == 64);

/* Same base/exponent as mmu::vram::usable_bytes. Do not extrapolate a
 * full aperture from ECC-reduced, reserved or dead register values. */
static inline u32 zebra_geometry(u32 raw, u32 ltc)
{
    u32 mib = ((raw >> 4) & 63) << (raw & 15);
    if ((raw & ~1023U) || (ltc >> 20) == 0xbad)
        return 0;
    ltc &= 31;
    if (mib == 16384 && (ltc == 8 || ltc == 16))
        return Z_16;
    return mib == 32768 && ltc == 16 ? Z_32 : 0;
}

static inline bool zebra_sku(u32 device, u32 pfns, u32 boot)
{
    if (boot != 0x140000a1 || (pfns != Z_16 && pfns != Z_32))
        return false;
    switch (device) {
    case 0x1db1: case 0x1db3: case 0x1db4: return pfns == Z_16;
    case 0x1db7: return true; /* DGXS in NVIDIA 580; size from FB_RANGE */
    case 0x1db5: case 0x1db6: case 0x1db8: case 0x1df6: case 0x1dba:
        return pfns == Z_32;
    default: return false;
    }
}

static inline size_t zebra_size(u32 pfns) { return 64U + pfns / 8; }
static inline u32 zebra_crc(const struct zebra_zmap *z, u32 pfns)
{
    return crc32_le(~0U, z->bits, pfns / 8) ^ ~0U;
}

/* Never trust firmware length, geometry, C string termination or popcount.
 * Compare against the live OBD and the measured aperture before copying. */
static inline bool zebra_decode(const struct zebra_zmap *z, size_t size,
                                const char *serial, u32 pfns, unsigned long *bad)
{
    char sn[24] = {};
    size_t n = strlen(serial);
    if ((pfns != Z_16 && pfns != Z_32) || size != zebra_size(pfns) || n < 6 || n > 20)
        return false;
    memcpy(sn, serial, n);
    if (z->flags || memcmp(sn, z->serial, sizeof(sn)) ||
        memchr_inv(z->reserved, 0, sizeof(z->reserved)))
        return false;
    if (le32_to_cpu(z->version) == 1) {
        if (pfns != Z_32 || z->total_pfns || memcmp(z->magic, "NVRSZMP6", 8))
            return false;
    } else if (le32_to_cpu(z->version) != 2 || memcmp(z->magic, "NVRSZMP7", 8) ||
               le32_to_cpu(z->total_pfns) != pfns) {
        return false;
    }
    if (le32_to_cpu(z->crc) != zebra_crc(z, pfns))
        return false;
    memcpy(bad, z->bits, pfns / 8);
    if (bitmap_weight(bad, pfns) != le32_to_cpu(z->raw_bad_pfns)) {
        bitmap_zero(bad, pfns);
        return false;
    }
    return true;
}

static inline bool zebra_sample(u32 m, u32 limit)
{
    /* Both parities at the start and midpoint of every 4 GiB window. */
    return m < limit && (m >= limit - 64 || (m & 2047U) < 2);
}
static inline bool zebra_try_fast(bool enabled, bool forced, u32 count, u32 skipped)
{
    return enabled && !forced && !count && !skipped;
}
#endif
