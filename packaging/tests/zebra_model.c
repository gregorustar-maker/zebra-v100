/* Host harness for the exact shared kernel geometry, cache and triage code. */
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <zlib.h>
typedef uint32_t __le32, u32;
typedef uint8_t u8;
#define le32_to_cpu(x) (x)
#define crc32_le(c,b,n) ((u32)crc32((c)^~0U,(b),(n))^~0U)
#define bitmap_zero(b,n) memset(b,0,(n)/8)
static u32 bitmap_weight(unsigned long *p, u32 n) {
    u32 sum = 0;
    for (u32 j = 0; j < n / 64; ++j) sum += __builtin_popcountl(p[j]);
    return sum;
}
static bool memchr_inv(const u8 *p, u8 v, size_t n) {
    while (n--) if (*p++ != v) return true;
    return false;
}
#include "../../kernel-open/nvidia/zebra_format.h"

static void check(struct zebra_zmap *z, size_t size, u32 n, const char *sn) {
    unsigned long *b = calloc(1,n/8);
    assert(b && zebra_decode(z,size,sn,n,b));
    assert(!memcmp(b,z->bits,n/8));
    assert(!zebra_decode(z,size-1,sn,n,b));
    assert(!zebra_decode(z,size+1,sn,n,b));
    assert(!zebra_decode(z,0,sn,n,b));
    assert(!zebra_decode(z,size,"DIFFERENT",n,b));
    assert(!zebra_decode(z,size,sn,n==Z_16?Z_32:Z_16,b));
    for (size_t i=0;i<64;i++) {
        ((u8 *)z)[i] ^= 0x80;
        assert(!zebra_decode(z,size,sn,n,b));
        ((u8 *)z)[i] ^= 0x80;
    }
    z->bits[n/8-1] ^= 1;
    assert(!zebra_decode(z,size,sn,n,b));
    free(b);
}
int main(int argc, char **argv) {
    assert(sizeof(long)==8);
    assert(zebra_geometry(0x209,8)==Z_16 && zebra_geometry(0x209,16)==Z_16);
    assert(zebra_geometry(0x20a,16)==Z_32 && !zebra_geometry(0x20a,8));
    assert(!zebra_geometry(0x40000209,16) && !zebra_geometry(0x209,0));
    assert(!zebra_geometry(0xffffffff,16) && !zebra_geometry(0x209,0xbad00010));
    assert(!zebra_sku(0x1dba,Z_32,0xffffffff) && !zebra_sku(0x2684,Z_32,0x140000a1));
    assert(zebra_sku(0x1db1,Z_16,0x140000a1) && zebra_sku(0x1dba,Z_32,0x140000a1));
    for(int flags=0;flags<16;flags++)
        assert(zebra_try_fast(flags&1,flags&2,flags&4,flags&8)==(flags==1));
    for(u32 n=Z_16;n<=Z_32;n*=2) {
        u32 limit=n/256;
        for (u32 m=0;m<limit;m+=4096) {
            assert(zebra_sample(m,limit) && zebra_sample(m+1,limit));
            assert(zebra_sample(m+2048,limit) && zebra_sample(m+2049,limit));
        }
        for(u32 m=limit-64;m<limit;m++) assert(zebra_sample(m,limit));
        assert(!zebra_sample(limit,limit));
        for(u32 version=(n==Z_16 ? 2:1);version<=2;version++) {
            struct zebra_zmap *z=calloc(1,zebra_size(n));
            assert(z);
            memcpy(z->magic,version==1?"NVRSZMP6":"NVRSZMP7",8);
            z->version=version; z->total_pfns=version==1?0:n;
            strcpy(z->serial,"SERIAL1");
            z->bits[n/8-1]=0x81; z->raw_bad_pfns=2;
            z->crc=zebra_crc(z,n);
            check(z,zebra_size(n),n,"SERIAL1");
            if(n==Z_16) {
                memcpy(z->magic,"NVRSZMP6",8); z->version=1; z->total_pfns=0;
                z->bits[n/8-1]^=1;
                assert(!zebra_decode(z,zebra_size(n),"SERIAL1",n,NULL));
            }
            free(z);
        }
    }
    for (int i=1;i<argc;i++) {
        FILE *f=fopen(argv[i],"rb");
        if(!f){perror(argv[i]);return 2;}
        size_t max=zebra_size(Z_32)+1;
        struct zebra_zmap *z=malloc(max); assert(z);
        size_t size=fread(z,1,max,f); fclose(f);
        const char *name=strrchr(argv[i],'/'); name=name?name+1:argv[i];
        char sn[21]={0}; assert(sscanf(name,"zebra-%20[0-9A-Za-z_-]",sn)==1);
        u32 n=size==zebra_size(Z_16)?Z_16:Z_32;
        check(z,size,n,sn);
        printf("verified %s v%u pfns=%u bad=%u\n",sn,z->version,n,z->raw_bad_pfns); free(z);
    }
    puts("OK: geometry, triage, windows, v1/v2, all header bytes, bitmap corruption and truncation");
    return 0;
}
