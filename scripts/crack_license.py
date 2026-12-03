#!/usr/bin/env python3
"""
ThroughTek PPCS license-checksum algorithm, cracked from libPPCS_API.so
(MIPS copy embedded in the hub firmware's rootfs_full.bin, ELF #32,
extracted to work/firmware/libPPCS_API.so).

Three structurally-identical implementations exist in the library
(APILicenseCalculate / _PPPP / _RTOS), differing only in their embedded
25-byte substitution table. `PPPP_Listen_Do` tries all three against a
SINGLE client-supplied license value in sequence (accepts if any one
matches) -- this is version-compat fallback for validating one license,
NOT three different per-subsystem license schemes. See
docs/findings.md ("push_license/ndt_license scope" entry, 2026-12-03)
for why that matters: push_license/ndt_license are therefore not
expected to need the _PPPP/_RTOS tables at all.

Verified: calculate(PLAIN, p2p_did.split('-')[0], int(p2p_did.split('-')[1]))
reproduces a real captured p2p_license byte-for-byte (see
work/ble-relay/real_p2p_response.json: p2p_did "USPRAMD-333113-MYCGG" ->
p2p_license "QTERXB").
"""

PLAIN_MATRIX = bytes.fromhex('030d023b3d4f171d43471f2b132529075311050b2f35596149')
PPPP_MATRIX = bytes.fromhex('02252907535961030d11050b2f353b3d13494f171d43471f2b')
RTOS_MATRIX = bytes.fromhex('07530311050b2f612b1325291d4749430d023b3d4f171f3559')


def pick_one(matrix25: bytes, s: bytes, p2: int, pos: int) -> int:
    v = 0
    for c in s:
        v = matrix25[(v + c) % 25] + p2 + pos
    for i in range(pos):
        v = i + p2 + (v % matrix25[v % 25])
    return v % 25


def calculate(matrix25: bytes, s: str, p2: int) -> str:
    out = []
    for pos in range(1, 7):  # positions 1..6, confirmed off-by-one in all 3 variants
        v = pick_one(matrix25, s.encode()[:8], p2, pos)
        out.append('Z' if v == 14 else chr(v + ord('A')))
    return ''.join(out)


def license_from_did(did: str, matrix25: bytes = PLAIN_MATRIX) -> str:
    """did like 'USPRAMD-333113-MYCGG' -> 6-char license."""
    prefix, middle = did.split('-')[0], int(did.split('-')[1])
    return calculate(matrix25, prefix, middle)


if __name__ == '__main__':
    real_did = "USPRAMD-333113-MYCGG"
    real_license = "QTERXB"
    got = license_from_did(real_did)
    print(f"p2p_license check: {got} (expect {real_license}) -> {'OK' if got == real_license else 'MISMATCH'}")

    # push_did/ndt_did were identical to p2p_did in the one real capture on
    # file, with push_license/ndt_license both empty -- almost certainly
    # because those features are inactive for this device, not because the
    # formula differs. Candidates below for if/when a non-empty capture
    # ever turns up to test against (see docs/findings.md).
    real_prefix_field = "USPRAMB"  # response's own "prefix" key, NOT equal to p2p_did's prefix "USPRAMD"
    print("\nCandidates if a push_license/ndt_license ever appears non-empty, try matching against:")
    for name, matrix in [("plain", PLAIN_MATRIX), ("_PPPP", PPPP_MATRIX), ("_RTOS", RTOS_MATRIX)]:
        print(f"  calculate({name}, did-prefix 'USPRAMD', 333113) = {calculate(matrix, 'USPRAMD', 333113)}")
        print(f"  calculate({name}, resp 'prefix' field 'USPRAMB', 333113) = {calculate(matrix, real_prefix_field, 333113)}")
