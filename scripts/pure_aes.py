"""Minimal pure-Python AES-128 ECB decrypt, no dependencies. Textbook implementation,
not constant-time / not for anything beyond this one-off reverse-engineering use."""

Sbox = [
0x63,0x7c,0x77,0x7b,0xf2,0x6b,0x6f,0xc5,0x30,0x01,0x67,0x2b,0xfe,0xd7,0xab,0x76,
0xca,0x82,0xc9,0x7d,0xfa,0x59,0x47,0xf0,0xad,0xd4,0xa2,0xaf,0x9c,0xa4,0x72,0xc0,
0xb7,0xfd,0x93,0x26,0x36,0x3f,0xf7,0xcc,0x34,0xa5,0xe5,0xf1,0x71,0xd8,0x31,0x15,
0x04,0xc7,0x23,0xc3,0x18,0x96,0x05,0x9a,0x07,0x12,0x80,0xe2,0xeb,0x27,0xb2,0x75,
0x09,0x83,0x2c,0x1a,0x1b,0x6e,0x5a,0xa0,0x52,0x3b,0xd6,0xb3,0x29,0xe3,0x2f,0x84,
0x53,0xd1,0x00,0xed,0x20,0xfc,0xb1,0x5b,0x6a,0xcb,0xbe,0x39,0x4a,0x4c,0x58,0xcf,
0xd0,0xef,0xaa,0xfb,0x43,0x4d,0x33,0x85,0x45,0xf9,0x02,0x7f,0x50,0x3c,0x9f,0xa8,
0x51,0xa3,0x40,0x8f,0x92,0x9d,0x38,0xf5,0xbc,0xb6,0xda,0x21,0x10,0xff,0xf3,0xd2,
0xcd,0x0c,0x13,0xec,0x5f,0x97,0x44,0x17,0xc4,0xa7,0x7e,0x3d,0x64,0x5d,0x19,0x73,
0x60,0x81,0x4f,0xdc,0x22,0x2a,0x90,0x88,0x46,0xee,0xb8,0x14,0xde,0x5e,0x0b,0xdb,
0xe0,0x32,0x3a,0x0a,0x49,0x06,0x24,0x5c,0xc2,0xd3,0xac,0x62,0x91,0x95,0xe4,0x79,
0xe7,0xc8,0x37,0x6d,0x8d,0xd5,0x4e,0xa9,0x6c,0x56,0xf4,0xea,0x65,0x7a,0xae,0x08,
0xba,0x78,0x25,0x2e,0x1c,0xa6,0xb4,0xc6,0xe8,0xdd,0x74,0x1f,0x4b,0xbd,0x8b,0x8a,
0x70,0x3e,0xb5,0x66,0x48,0x03,0xf6,0x0e,0x61,0x35,0x57,0xb9,0x86,0xc1,0x1d,0x9e,
0xe1,0xf8,0x98,0x11,0x69,0xd9,0x8e,0x94,0x9b,0x1e,0x87,0xe9,0xce,0x55,0x28,0xdf,
0x8c,0xa1,0x89,0x0d,0xbf,0xe6,0x42,0x68,0x41,0x99,0x2d,0x0f,0xb0,0x54,0xbb,0x16]

InvSbox = [0]*256
for i, v in enumerate(Sbox):
    InvSbox[v] = i

Rcon = [0x01,0x02,0x04,0x08,0x10,0x20,0x40,0x80,0x1b,0x36]


def xtime(a):
    a <<= 1
    if a & 0x100:
        a ^= 0x11b
    return a & 0xff


def gmul(a, b):
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        hi = a & 0x80
        a = (a << 1) & 0xff
        if hi:
            a ^= 0x1b
        b >>= 1
    return p


def key_expansion(key):
    Nk = 4
    Nr = 10
    w = [list(key[4*i:4*i+4]) for i in range(Nk)]
    for i in range(Nk, 4*(Nr+1)):
        temp = list(w[i-1])
        if i % Nk == 0:
            temp = temp[1:] + temp[:1]
            temp = [Sbox[b] for b in temp]
            temp[0] ^= Rcon[i//Nk - 1]
        w.append([w[i-Nk][j] ^ temp[j] for j in range(4)])
    return w


def add_round_key(state, w, rnd):
    for c in range(4):
        for r in range(4):
            state[r][c] ^= w[rnd*4 + c][r]


def inv_sub_bytes(state):
    for r in range(4):
        for c in range(4):
            state[r][c] = InvSbox[state[r][c]]


def inv_shift_rows(state):
    for r in range(1, 4):
        state[r] = state[r][-r:] + state[r][:-r]


def sub_bytes(state):
    for r in range(4):
        for c in range(4):
            state[r][c] = Sbox[state[r][c]]


def shift_rows(state):
    for r in range(1, 4):
        state[r] = state[r][r:] + state[r][:r]


def mix_columns(state):
    for c in range(4):
        col = [state[r][c] for r in range(4)]
        state[0][c] = gmul(col[0],2)^gmul(col[1],3)^col[2]^col[3]
        state[1][c] = col[0]^gmul(col[1],2)^gmul(col[2],3)^col[3]
        state[2][c] = col[0]^col[1]^gmul(col[2],2)^gmul(col[3],3)
        state[3][c] = gmul(col[0],3)^col[1]^col[2]^gmul(col[3],2)


def encrypt_block(block, w):
    state = [[block[r + 4*c] for c in range(4)] for r in range(4)]
    Nr = 10
    add_round_key(state, w, 0)
    for rnd in range(1, Nr):
        sub_bytes(state)
        shift_rows(state)
        mix_columns(state)
        add_round_key(state, w, rnd)
    sub_bytes(state)
    shift_rows(state)
    add_round_key(state, w, Nr)
    return bytes(state[r][c] for c in range(4) for r in range(4))


def aes128_ecb_encrypt(data: bytes, key: bytes) -> bytes:
    assert len(key) == 16
    assert len(data) % 16 == 0
    w = key_expansion(key)
    out = bytearray()
    for i in range(0, len(data), 16):
        out += encrypt_block(data[i:i+16], w)
    return bytes(out)


def inv_mix_columns(state):
    for c in range(4):
        col = [state[r][c] for r in range(4)]
        state[0][c] = gmul(col[0],0x0e)^gmul(col[1],0x0b)^gmul(col[2],0x0d)^gmul(col[3],0x09)
        state[1][c] = gmul(col[0],0x09)^gmul(col[1],0x0e)^gmul(col[2],0x0b)^gmul(col[3],0x0d)
        state[2][c] = gmul(col[0],0x0d)^gmul(col[1],0x09)^gmul(col[2],0x0e)^gmul(col[3],0x0b)
        state[3][c] = gmul(col[0],0x0b)^gmul(col[1],0x0d)^gmul(col[2],0x09)^gmul(col[3],0x0e)


def decrypt_block(block, w):
    state = [[block[r + 4*c] for c in range(4)] for r in range(4)]
    Nr = 10
    add_round_key(state, w, Nr)
    for rnd in range(Nr-1, 0, -1):
        inv_shift_rows(state)
        inv_sub_bytes(state)
        add_round_key(state, w, rnd)
        inv_mix_columns(state)
    inv_shift_rows(state)
    inv_sub_bytes(state)
    add_round_key(state, w, 0)
    return bytes(state[r][c] for c in range(4) for r in range(4))


def aes128_ecb_decrypt(data: bytes, key: bytes) -> bytes:
    assert len(key) == 16
    w = key_expansion(key)
    out = bytearray()
    for i in range(0, len(data), 16):
        out += decrypt_block(data[i:i+16], w)
    return bytes(out)


def _xor16(a: bytes, b: bytes) -> bytes:
    return bytes(x ^ y for x, y in zip(a, b))


def aes128_cbc_encrypt_nopad(data: bytes, iv: bytes, key: bytes) -> bytes:
    """CBC encrypt with no padding added -- caller must supply a
    16-byte-multiple length already (matches Cipher.getInstance with
    padding disabled / data pre-padded by the caller, as the Eufy app's
    own getAlignData() does before calling into AES/CBC/PKCS5Padding --
    see docs/findings.md's OldProductBleEncryptHelper writeup)."""
    assert len(key) == 16 and len(iv) == 16
    assert len(data) % 16 == 0
    w = key_expansion(key)
    out = bytearray()
    prev = iv
    for i in range(0, len(data), 16):
        block = _xor16(data[i:i+16], prev)
        enc = encrypt_block(block, w)
        out += enc
        prev = enc
    return bytes(out)


def aes128_cbc_decrypt_nopad(data: bytes, iv: bytes, key: bytes) -> bytes:
    """CBC decrypt with no padding stripped -- see aes128_cbc_encrypt_nopad."""
    assert len(key) == 16 and len(iv) == 16
    assert len(data) % 16 == 0
    w = key_expansion(key)
    out = bytearray()
    prev = iv
    for i in range(0, len(data), 16):
        block = data[i:i+16]
        dec = decrypt_block(block, w)
        out += _xor16(dec, prev)
        prev = block
    return bytes(out)


def pkcs5_pad(data: bytes, block_size: int = 16) -> bytes:
    pad_len = block_size - (len(data) % block_size)
    return data + bytes([pad_len]) * pad_len


def pkcs5_unpad(data: bytes) -> bytes:
    pad_len = data[-1]
    if pad_len < 1 or pad_len > 16 or data[-pad_len:] != bytes([pad_len]) * pad_len:
        raise ValueError("bad PKCS5/PKCS7 padding")
    return data[:-pad_len]


def aes128_cbc_pkcs5_encrypt(data: bytes, iv: bytes, key: bytes) -> bytes:
    """Standard javax.crypto 'AES/CBC/PKCS5Padding' encrypt, matching
    a6.d.k() in the real app -- used for messages the real app pads with
    PKCS5 itself (as opposed to OldProductBleEncryptHelper.getEncryptBytes,
    which zero-pads to a 16-byte boundary *before* calling a6.d.k, so the
    PKCS5 padding a6.d.k adds on top ends up being a full extra 16-byte
    block of 0x10 bytes -- see getAlignData() in the findings writeup)."""
    return aes128_cbc_encrypt_nopad(pkcs5_pad(data), iv, key)


def aes128_cbc_pkcs5_decrypt(data: bytes, iv: bytes, key: bytes) -> bytes:
    return pkcs5_unpad(aes128_cbc_decrypt_nopad(data, iv, key))
