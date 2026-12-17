/* Refract offline host ABI. ARM payload bytes are never executable on this host. */
#ifndef REFRACT_KPF_OFFLINE_H
#define REFRACT_KPF_OFFLINE_H
#include <pongo.h>
extern uint32_t *refract_select_shellcode(uint32_t count);
extern void refract_audit_match(xnu_pf_patch_t *patch, void *stream);
extern void refract_audit_result(xnu_pf_patch_t *patch);
extern void refract_audit_policy(bool ssv, bool livefs, bool optional_arv);
extern void refract_audit_finish(void);
#endif
