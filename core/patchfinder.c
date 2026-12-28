/* xref64_kernel：说明见 patchfinder.py。整个内核有上千万条指令，逐条跟踪放在这里做。 */
#include <stdint.h>

long xref64_kernel(const uint8_t *buf, long start, long end, uint64_t what)
{
    uint64_t value[32] = {0};
    end &= ~3L;
    for (long i = start & ~3L; i < end; i += 4) {
        uint32_t op = *(const uint32_t *)(buf + i), reg = op & 31, rn = op >> 5 & 31;
        int64_t adr = (int32_t)((op & 0x60000000) >> 18 | (op & 0xFFFFE0) << 8);
        if ((op & 0x9F000000) == 0x90000000) {                  /* ADRP */
            value[reg] = (uint64_t)(adr * 2) + (i & ~0xFFFL);
            continue;
        } else if ((op & 0xFF000000) == 0x91000000) {           /* ADD（立即数） */
            uint32_t shift = op >> 22 & 3;
            if (shift > 1) continue;
            value[reg] = value[rn] + ((uint64_t)(op >> 10 & 0xFFF) << 12 * shift);
        } else if ((op & 0xF9C00000) == 0xF9400000) {           /* LDR（立即数） */
            if (!(op >> 10 & 0xFFF)) continue;
            value[reg] = value[rn] + ((op >> 10 & 0xFFF) << 3);
        } else if ((op & 0x9F000000) == 0x10000000) {           /* ADR */
            value[reg] = (uint64_t)(adr >> 11) + i;
        } else if ((op & 0xFF000000) == 0x58000000) {           /* LDR（字面量） */
            value[reg] = ((op & 0xFFFFE0) >> 3) + i;
        }
        if (value[reg] == what) return i;
    }
    return 0;
}
