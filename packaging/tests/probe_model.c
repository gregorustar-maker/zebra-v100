/* Execute the production probe code against deterministic MMIO and firmware.
 * No claim of PCI performance: only protected/range/logic invariants. */
#include <assert.h>
#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <zlib.h>
#ifdef __APPLE__
typedef int64_t loff_t;
#endif
typedef uint32_t __le32, u32;
typedef uint8_t u8;
typedef uint64_t u64, ktime_t;
#define le32_to_cpu(x) (x)
#define cpu_to_le32(x) (x)
#define crc32_le(c,b,n) ((u32)crc32((c)^~0U,(b),(n))^~0U)
#define bitmap_zero(b,n) memset(b,0,(n)/8)
#define bitmap_empty(b,n) (!bitmap_weight(b,n))
#define bitmap_or(d,a,b,n) do { for(u32 q_=0;q_<(n)/64;q_++) (d)[q_]=(a)[q_]|(b)[q_]; } while(0)
#define bitmap_set(b,p,n) do { for(u32 q_=0;q_<(n);q_++) __set_bit((p)+q_,b); } while(0)
static u32 bitmap_weight(const unsigned long *p, u32 n) {
    u32 sum = 0;
    for (u32 j = 0; j < n / 64; ++j) sum += __builtin_popcountl(p[j]);
    return sum;
}
static bool memchr_inv(const u8 *p, u8 v, size_t n) {
    while (n--) if (*p++ != v) return true;
    return false;
}
#define BITS_PER_LONG 64
#define U32_MAX UINT32_MAX
#define U64_MAX UINT64_MAX
#define __iomem
#define noinline __attribute__((noinline))
#define module_param(...)
#define module_param_array(...)
#define MODULE_PARM_DESC(...)
#define DEFINE_MUTEX(x) int x
#define mutex_lock(x) do { assert(!*(x)); *(x)=1; } while(0)
#define mutex_unlock(x) do { assert(*(x)); *(x)=0; } while(0)
#define dev_info(dev,fmt,...) do {if(0) printf(fmt,##__VA_ARGS__);} while(0)
#define dev_warn dev_info
#define dev_err dev_info
#define strscpy(d,s,n) snprintf(d,n,"%s",s)
#define ARRAY_SIZE(x) (sizeof(x)/sizeof((x)[0]))
#define IS_ENABLED(x) 0
#define unlikely(x) (x)
#define min_t(t,x,y) ((t)(x)<(t)(y)?(t)(x):(t)(y))
#define is_power_of_2(x) ((x) && !((x)&((x)-1)))
#define ilog2(x) (31-__builtin_clz(x))
#define cond_resched() ((void)0)
#define fatal_signal_pending(x) 0
#define ERR_PTR(x) ((void *)(intptr_t)(x))
#define PTR_ERR(x) ((intptr_t)(x))
#define IS_ERR(x) (PTR_ERR(x)<0)
#define PCI_SLOT(x) ((x)>>3)
#define PCI_CLASS_DISPLAY_VGA 0x300
#define PCI_CLASS_DISPLAY_3D 0x302
#define pci_dev_is_disconnected(x) 0
#define nv_rs_pci_io_blocked(x) 0
#define nv_rs_pci_is_primary_display(x) 0
#define container_of(p,t,f) ((t *)((char *)(p)-offsetof(t,f)))
#define sysfs_emit(buf,...) snprintf(buf,512,__VA_ARGS__)
#define LINUX_VERSION_CODE 700
#define KERNEL_VERSION(a,b,c) (100*(a)+(b))
#define vzalloc(x) calloc(1,x)
#define vfree(x) free(x)
#define sysfs_bin_attr_init(x)
#define sysfs_attr_init(x)
#define device_create_bin_file(d,a) 0
#define device_create_file(d,a) 0
#define device_remove_bin_file(d,a) ((void)0)
#define device_remove_file(d,a) ((void)0)
#define devm_add_action_or_reset(d,f,e) 0
#define ktime_get() 0
#define ktime_ms_delta(a,b) ((a)-(b))
struct file; struct kobject {int x;}; struct device {struct kobject kobj;};
struct pci_dev {struct device dev; unsigned bus,devfn,device,vendor,class,subsystem_vendor,subsystem_device;};
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x,v) ((x)=(v))
struct nv_rs_pci {struct pci_dev *pdev; void *bar0; u64 length; const unsigned long *zebra; u32 zebra_pfns; bool zebra_no_pmgr; u32 zebra_fabric; struct zebra_entry *zebra_stats;};
struct attribute {const char *name; int mode;};
struct device_attribute {struct attribute attr; ssize_t (*show)(struct device*,struct device_attribute*,char*);};
struct bin_attribute {struct attribute attr; size_t size; void *private; ssize_t (*read)(struct file*,struct kobject*,const struct bin_attribute*,char*,loff_t,size_t);};
struct firmware {size_t size; const u8 *data;};
static struct firmware fw;
static char requested[80];
static int request_firmware_direct(const struct firmware **out, const char *path,struct device *dev){
    assert(strlen(path)<sizeof(requested));
    strcpy(requested,path);
    *out=&fw;return fw.data?0:-ENOENT;
}
#define release_firmware(x)
static bool test_bit(u64 i,const unsigned long *p){return (p[i/64]>>(i%64))&1;}
static void __set_bit(u64 i,unsigned long *p){p[i/64]|=1UL<<(i%64);}
static bool __test_and_set_bit(u64 i,unsigned long *p){bool v=test_bit(i,p); __set_bit(i,p);return v;}
static u64 find_next_bit(const unsigned long *p,u64 end,u64 i){while(i<end&&!test_bit(i,p))i++;return i;}
static u64 find_next_zero_bit(const unsigned long *p,u64 end,u64 i){while(i<end&&test_bit(i,p))i++;return i;}
static u32 readl(const void *p);
static void writel(u32 v,void *p);
#include "../../kernel-open/nvidia/v100_zebra.h"

static u8 bar[0xa00000];
static u32 range, window, index_reg, limit, pbl, injections, wpr, ltc, ecc, polarity;
static u64 writes, reads, wpr_hits;
static bool fail_window;
static bool fail_obd, fail_ecid, fail_pbl, reverse_error;
static unsigned int obd_calls, ecid_calls, pbl_calls;
#define MODEL_ECID "ECID4C75AC7B220986A5"
static u32 *sample[32768];
static bool use_mem;
static u64 physical(const void *p) {
    u32 off=(const u8*)p-bar-Z_PRAMIN, m=window>>4;
    assert(m<limit && off<Z_MIB);
    if(wpr && m==limit-1 && off<131072) wpr_hits++;
    return ((u64)m<<20)+off;
}
static void writel(u32 v,void *p) {
    size_t off=(u8*)p-bar;
    if(off==Z_WINDOW){window=v;return;}
    if(off==0x100cd4){index_reg=v;return;}
    u64 pa=physical(p);writes++;
    if(!(pa % Z_MIB)) polarity=v^zebra_word(pa,0);
    if(use_mem) {
        u32 m=pa>>20;
        assert(sample[m]); sample[m][(pa%Z_MIB)/4]=v;
    }
}
static u32 readl(const void *p) {
    size_t off=(const u8*)p-bar;
    switch(off){
    case 0: return 0x140000a1;
    case Z_WINDOW: return (fail_window && writes)?window^1:window;
    case 0x100ce0: return range;
    case 0x12006c: return ltc;
    case 0x9a050c: return ecc;
    case 0x409660: return 0;
    case 0x100cd4:
        if(wpr && index_reg<4) return index_reg|(((limit-1)*256)<<4);
        return index_reg|((index_reg&1)?0:512);
    }
    u64 pa=physical(p);reads++;
    if(use_mem) return sample[pa>>20][(pa%Z_MIB)/4];
    /* Simulate known patterns outside the sample; isolated transient in +28. */
    if(injections && pa==28){injections--;return zebra_word(pa,0)^1;}
    if(reverse_error && pa==4096 && polarity==U32_MAX) return zebra_word(pa,polarity)^1;
    return zebra_word(pa,polarity);
}
bool nv_rs_disable_ecc(void){return true;}
int nv_rs_zebra_read_serial(struct nv_rs_pci *p,char *s,bool use_ecid){
    assert(zebra_prom_lock==!use_ecid);
    if(use_ecid) {
        ecid_calls++;
        if(fail_ecid) return -EIO;
        strcpy(s,MODEL_ECID);
    } else {
        obd_calls++;
        if(fail_obd) return -EIO;
        strcpy(s,"MODEL01");
    }
    return 0;
}
int nv_rs_zebra_read_pbl(struct nv_rs_pci *p,u32 *out,u32 capacity,u32 n){
    assert(zebra_prom_lock);
    pbl_calls++;
    if(pbl)out[0]=pbl;
    if(fail_pbl) return -EIO; /* partial output must not survive */
    return pbl?1:0;
}
static struct pci_dev dev={.vendor=0x10de,.class=0x30200};
static struct nv_rs_pci pci;
static void setup(u32 mib){
    requested[0]=0; obd_calls=ecid_calls=pbl_calls=0;
    limit=mib; window=0x10; reads=writes=polarity=0;range=limit==16384?0x209:0x20a;
    dev.device=limit==16384?0x1db1:0x1db5;ltc=limit==16384?8:16;
    pci=(struct nv_rs_pci){.pdev=&dev,.length=sizeof(bar),.bar0=bar};
}
static struct zebra_entry *entry(void){return &zebra_slots[Z_MAX_GPUS-1];}
static void healthy(u32 mib){
    setup(mib); use_mem=true;
    u32 n=mib*256, windows=0;
    for(u32 i=0;i<limit;i++)if(zebra_sample(i,limit)){sample[i]=malloc(Z_MIB);windows++;}
    assert(zebra_prepare(&pci)==0 && entry()->healthy && !entry()->total);
    char stats[512];
    assert(nv_rs_zebra_test_pfn()==U32_MAX && !nv_rs_nvlink_disable_mask());
    assert(nv_rs_zebra_frame_share() == 60);
    v100_zebra_frame_share = 0;
    assert(nv_rs_zebra_frame_share() == 0);
    v100_zebra_frame_share = 60;
    nv_rs_nvlink_publish(&pci, 15, 16, 32);
    nv_rs_zebra_test_result(&pci, 0, true);
    nv_rs_zebra_clocks(&pci,555000,450000,450000,702000);
    nv_rs_zebra_open_loop(&pci);
    nv_rs_zebra_hbm_stats(&pci, 3, 0);
    nv_rs_zebra_hbm_stats(&pci, 2, 1);
    assert(zebra_metrics(&dev.dev,&entry()->metrics,stats)<512);
    assert(strstr(stats,"session_faults=5 hbm_steps=1"));
    assert(strstr(stats,"test_pfn=0 test_added=1 active=15 masked=16 failed=32 open_loop=1"));
    assert(strstr(stats,"mem_khz=702000"));
    assert(obd_calls==1 && !ecid_calls && pbl_calls==1);
    assert(reads==writes && reads==(u64)windows*Z_MIB/4 && window==0x10);
    assert(nv_rs_vram_total_pfns(&pci)==n && !nv_rs_vram_pfn_is_clean(&pci,n));
    assert(nv_rs_vram_range_is_clean(&pci,n-16,16) && !nv_rs_vram_range_is_clean(&pci,n-16,17));
    assert(nv_rs_vram_find_clean_range_down(&pci,n,0,16,16)==n-16);
    assert(nv_rs_vram_find_clean_range_down(&pci,n+1,0,16,16)==U64_MAX);
    for(u32 i=0;i<limit;i++){free(sample[i]);sample[i]=NULL;}
    fw.size=entry()->attr.size;fw.data=malloc(fw.size);
    assert(fw.size==zebra_size(n) && entry()->image->total_pfns==n);
    assert(zebra_read(NULL,&dev.dev.kobj,&entry()->attr,(char*)fw.data,0,fw.size+1)==(ssize_t)fw.size);
    zebra_release(entry()); use_mem=false;
    setup(mib);pbl=n-1;wpr=1;
    assert(!zebra_prepare(&pci) && entry()->from_cache && !writes && !reads);
    assert(entry()->total==33 && !nv_rs_vram_pfn_is_clean(&pci,n-1));
    assert(!memcmp(fw.data,entry()->image,fw.size) && !entry()->raw);
    zebra_release(entry());
    setup(mib);pbl=n;
    assert(zebra_prepare(&pci)==-EIO && !pci.zebra);
    pbl=wpr=0;
    setup(mib);v100_zebra_rescan_serial="MODEL01";fail_window=true;
    assert(zebra_prepare(&pci)==-EIO && writes==32768 && !pci.zebra);
    setup(mib);v100_zebra_rescan_serial="ANOTHER";
    assert(!zebra_prepare(&pci) && entry()->from_cache && !writes);
    zebra_release(entry());v100_zebra_rescan_serial="";
    setup(mib);((u8 *)fw.data)[64]^=1;
    assert(zebra_prepare(&pci)==-EIO && writes==32768 && !pci.zebra);
    fail_window=false;free((void*)fw.data);fw.data=NULL;
    printf("OK actual probe: %u MiB, %u full sample windows; HIT + PBL/WPR; no OOB\n",mib,windows);
}
static void recovery(unsigned int mask){
    /* A reverse-only defect and both sector pilots, no fast sample. The
     * pilots skip the PFN just retired by pass two. */
    const u64 sweeps=2ULL*(160*32768+(16384-160)*4096);
    const u64 pilot_pages=2*14*256-1;
    const bool silicon=mask&1;
    const char *key=silicon ? MODEL_ECID : "MODEL01";
    v100_zebra_sim_inforom_fault=mask;
    setup(16384); reverse_error=true;
    assert(!zebra_prepare(&pci) && !entry()->healthy && !entry()->from_cache);
    assert(obd_calls==!silicon && ecid_calls==silicon && pbl_calls==!(mask&2));
    assert(!strcmp(requested,silicon ? "nvidia-rs/zebra/zebra-" MODEL_ECID ".zmap" :
                                       "nvidia-rs/zebra/zebra-MODEL01.zmap"));
    assert(!strcmp(entry()->serial,key) && !strcmp(entry()->image->serial,key));
    assert(entry()->image->version==2 && entry()->raw==1 && entry()->total==1);
    assert(test_bit(1,entry()->bad) && window==0x10);
    assert(writes==sweeps+pilot_pages*1024 && reads==sweeps+pilot_pages*128);
    reverse_error=false;
    fw.size=entry()->attr.size;
    fw.data=malloc(fw.size); assert(fw.data);
    memcpy((void *)fw.data,entry()->image,fw.size);
    zebra_release(entry());

    /* A real decoder failure on HIT must not turn it into a destructive
     * miss. A valid independent PBL still overlays the same ECID map. */
    v100_zebra_sim_inforom_fault=0;
    fail_obd=silicon; pbl=77;
    for(unsigned int failed=0;failed<2;failed++) {
        setup(16384); fail_pbl=failed;
        assert(!zebra_prepare(&pci) && entry()->from_cache && !writes && !reads);
        assert(obd_calls==1 && ecid_calls==silicon && pbl_calls==1);
        assert(test_bit(1,entry()->bad) && test_bit(pbl,entry()->bad)==!failed);
        assert(entry()->added==!failed && !memcmp(entry()->image,fw.data,fw.size));
        zebra_release(entry());
    }
    fail_obd=fail_pbl=false; pbl=0;
    free((void *)fw.data); fw=(struct firmware){};
    printf("OK InfoROM mask=%u: two sweeps, sector pilots, v2 HIT, PBL overlay\n",mask);
}

static void inforom_faults(void){
    assert(!v100_zebra_sim_inforom_fault);
    setup(16384); fail_obd=fail_ecid=true;
    assert(zebra_prepare(&pci)==-EIO && !pci.zebra && !requested[0] && !writes && !reads);
    assert(obd_calls==1 && ecid_calls==1 && !pbl_calls);
    fail_obd=fail_ecid=false;
    /* Real negative return after a partial decode on MISS. Abort the deep
     * scan at window two: no fast sample, no publication on MMIO failure. */
    setup(16384); fail_pbl=fail_window=true; pbl=77;
    assert(zebra_prepare(&pci)==-EIO && writes==32768 && !pci.zebra && pbl_calls==1);
    fail_pbl=fail_window=false; pbl=0;
    for(unsigned int mask=1;mask<=3;mask++) recovery(mask);
}

int main(void){
    struct pci_dev devices[17]={};struct zebra_entry *slots[16];char sn[21];
    for(u32 i=0;i<17;i++) {
        devices[i].bus=i+1; snprintf(sn,sizeof(sn),"BOARD%02u",i);
        struct zebra_entry *e=zebra_reserve(&devices[i],sn);
        if(i==16)assert(PTR_ERR(e)==-ENOSPC);else{assert(!IS_ERR(e));slots[i]=e;}
    }
    assert(PTR_ERR(zebra_reserve(&devices[16],"BOARD00"))==-EEXIST);
    for(u32 i=0;i<16;i++)zebra_release(slots[i]);
    v100_zebra_mask=true;healthy(16384);healthy(32768);
    inforom_faults();
    setup(16384);fail_window=true;
    assert(zebra_prepare(&pci)==-EIO && window==0x10 && !pci.zebra);fail_window=false;
    /* Abort when switching to the second deep window. */
    setup(16384);wpr=1;pbl=1;fail_window=true;
    assert(zebra_prepare(&pci)==-EIO && !pci.zebra && !wpr_hits);wpr=pbl=0;
    setup(16384);v100_zebra_rescan=true;
    assert(zebra_prepare(&pci)==-EIO && writes==32768);v100_zebra_rescan=false;fail_window=false;
    /* Verify an actual fast error enters the two deep passes. For pass 2
       the emulator must return the complement, selected at the reverse sweep. */
    setup(16384); injections=1;
    assert(zebra_prepare(&pci)==0 && !entry()->healthy && !entry()->from_cache);
    assert(!injections && entry()->raw==1 && test_bit(0,entry()->bad));
    assert(window==0x10 && reads>100000000 && !wpr_hits);
    zebra_release(entry());
    setup(16384);wpr=1;pbl=1;
    assert(!zebra_prepare(&pci) && !entry()->healthy && !wpr_hits);
    assert(entry()->raw==32 && entry()->total==33 && entry()->added==1);
    assert(!test_bit(pbl,(unsigned long *)entry()->image->bits));
    assert(test_bit(pbl,entry()->bad));
    zebra_release(entry());
    assert(!nv_rs_zebra_no_pmgr(&pci) && !nv_rs_zebra_fabric_cap(&pci));
    z_npm=z_ndiv=z_nmask=1;
    v100_no_pmgr_sn[0]="MODEL01";
    v100_zebra_fabric_ndiv[0]=74; v100_zebra_fabric_mask[0]=1;
    assert(!zebra_profile(&pci,"MODEL01") && nv_rs_zebra_no_pmgr(&pci));
    assert(nv_rs_zebra_fabric_cap(&pci)==(74|(1<<16)));
    z_nsn=z_ndiv=z_nmask=2;
    v100_zebra_fabric_sn[0]="MODEL02"; v100_zebra_fabric_sn[1]="MODEL03";
    v100_zebra_fabric_ndiv[1]=163; v100_zebra_fabric_mask[1]=6;
    assert(!zebra_profile(&pci,"MODEL01") && pci.zebra_no_pmgr && !pci.zebra_fabric);
    assert(!zebra_profile(&pci,"MODEL03") && !pci.zebra_no_pmgr && pci.zebra_fabric==(163|(6<<16)));
    assert(!zebra_profile(&pci,"MODEL030") && !pci.zebra_no_pmgr && !pci.zebra_fabric);
    v100_zebra_fabric_mask[1]=8; assert(zebra_profile(&pci,"MODEL02")==-EINVAL);
    z_nmask=0; v100_zebra_fabric_ndiv[1]=73; assert(zebra_profile(&pci,"MODEL02")==-EINVAL);
    z_ndiv=1; assert(zebra_profile(&pci,"MODEL02")==-EINVAL);
    nv_rs_zebra_exit();
    puts("OK 16 slots, 17th refused; forced scan, WPR, errors, deep fallback and window restore");
}
