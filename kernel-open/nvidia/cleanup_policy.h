/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef NV_RS_CLEANUP_POLICY_H
#define NV_RS_CLEANUP_POLICY_H

/* One budget per binding, shared by the DMA and last-reference paths.
 * Zero means retain until an event, never zero-delay self-requeue. */
static inline unsigned int nv_rs_cleanup_delay(unsigned int attempts, bool lost,
                                                bool stopping, bool expired)
{
    if (lost || stopping || expired || attempts >= 5)
        return 0;
    return 100U << attempts;
}
#endif
