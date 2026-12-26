"""Metro 2033 Redux texture (BC1/BC3/Crunch) and mesh decoding helpers."""
import re
import struct
import numpy as np
import texture2ddecoder as T


def chunks(d, p, e):
    o = []
    while p + 8 <= e:
        i, n = struct.unpack_from("<II", d, p)
        if p + 8 + n > e:
            break
        o.append((i, p + 8, n))
        p += 8 + n
    return o


def parts(d):
    """Static .model -> list of dict(strings, fmt, pos, nrm, ao, uv, tri)."""
    root = {i: (p, n) for i, p, n in chunks(d, 0, len(d))}
    out = []
    if 9 not in root:
        return out
    for i, p, n in chunks(d, root[9][0], sum(root[9])):
        c = {a: (b, m) for a, b, m in chunks(d, p, p + n)}
        if 3 not in c or 4 not in c:
            continue
        st = [s.decode("latin1") for s in d[c[2][0] : sum(c[2])].split(b"\0")[:4]] if 2 in c else []
        q = c[3][0]
        fmt, nv = struct.unpack_from("<II", d, q)
        if (c[3][1] - 8) != nv * 32:
            continue
        v = np.frombuffer(
            d,
            np.dtype([("p", "<f4", 3), ("n", "u1", 4), ("t", "u1", 4), ("b", "u1", 4), ("uv", "<f4", 2)]),
            nv,
            q + 8,
        )
        q = c[4][0]
        (ni,) = struct.unpack_from("<I", d, q)
        tri = np.frombuffer(d, "<u2", ni, q + 4).reshape(-1, 3)
        out.append(
            dict(
                strings=st,
                fmt=fmt,
                pos=v["p"].astype(np.float64),
                nrm=v["n"][:, [2, 1, 0]] / 127.5 - 1,
                ao=v["n"][:, 3] / 255,
                uv=v["uv"].astype(np.float64),
                tri=tri.astype(int),
            )
        )
    return out


def tex_files(v, name):
    r = [k for k in v.paths if re.search(r"/" + re.escape(name) + r"\.(\d+)c?$", k)]
    return sorted(r, key=lambda k: -int(re.search(r"(\d+)c?$", k)[1]))


def decode(v, path, alpha=False):
    """Decode a Metro 2033 Redux texture mip (.512/.1024/.2048[c]) to RGB or RGBA uint8."""
    s = int(re.search(r"(\d+)c?$", path)[1])
    b = v.read(path)
    if path.endswith("c"):
        b = T.unpack_crunch(b)
    if len(b) >= s * s:
        f = T.decode_bc3
        b = b[: s * s]
    else:
        f = T.decode_bc1
        b = b[: s * s // 2]
    a = np.frombuffer(f(b, s, s), np.uint8).reshape(s, s, 4)[..., [2, 1, 0, 3]]
    if alpha and f is T.decode_bc1:
        # 1-bit punch-through alpha in BC1: blocks with color0 <= color1 use index 3 for transparent.
        q = np.frombuffer(b, "<u2").reshape(-1, 4)
        n = s // 4
        w = q[:, 2].astype(np.uint32) | (q[:, 3].astype(np.uint32) << 16)
        clr = ((w[:, None] >> (2 * np.arange(16, dtype=np.uint32))) & 3 == 3) & (q[:, 0] <= q[:, 1])[:, None]
        a = a.copy()
        a[..., 3] = np.where(clr.reshape(n, n, 4, 4).transpose(0, 2, 1, 3).reshape(s, s), 0, 255)
    return a if alpha else a[..., :3]
