"""Read-only Metro 2033 Redux VFX/VFS archive reader.

Automatically locates the local Metro 2033 Redux installation via find_game.py
(or METRO_GAME_DIR). Uses ctypes liblz4 when available and falls back cleanly
to the Python `lz4.block` package for full Linux/macOS/Windows portability.
Caches the parsed directory index on disk keyed by content.vfx mtime + size.
"""
import ctypes
import os
import pickle
import struct
import sys
import tempfile

_TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

from find_game import find_game

_LZ4_C = None
for _lib_name in ("liblz4.so.1", "liblz4.so", "liblz4.dylib", "lz4.dll", "liblz4.dll"):
    try:
        _lib = ctypes.CDLL(_lib_name)
        _lib.LZ4_decompress_safe_usingDict.argtypes = [
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        _lib.LZ4_decompress_safe_usingDict.restype = ctypes.c_int
        _LZ4_C = _lib
        break
    except OSError:
        continue

try:
    import lz4.block as _lz4_block
except ImportError:
    _lz4_block = None


def _default_cache_dir():
    root = os.path.dirname(_TOOLS_DIR)
    world_dir = os.path.join(root, "world")
    if os.path.isdir(world_dir):
        cd = os.path.join(world_dir, ".cache")
        try:
            os.makedirs(cd, exist_ok=True)
            return cd
        except OSError:
            pass
    return tempfile.gettempdir()


class VFX:
    def __init__(self, name="content.vfx", game_dir=None, cache_dir=None):
        self.game_dir = (
            os.path.abspath(os.path.expanduser(game_dir)).rstrip("/\\") + os.sep
            if game_dir
            else find_game()
        )
        fp = name if os.path.isabs(name) else os.path.join(self.game_dir, name)
        st = os.stat(fp)
        cd = cache_dir or _default_cache_dir()
        safe_name = name.replace("/", "_").replace("\\", "_").replace(":", "_")
        cf = os.path.join(cd, f"vfx_{safe_name}_{int(st.st_mtime)}_{st.st_size}.pkl")
        if os.path.exists(cf):
            try:
                with open(cf, "rb") as fh:
                    self.ver, self.comp, self.paks, self.files, self.paths = pickle.load(fh)
                return
            except Exception:
                pass

        with open(fp, "rb") as fh:
            self.d = fh.read()
        self.p = 0
        self.ver, self.comp = self.u("<II")
        self.guid = self.raw(16)
        np_, nf, nd = self.u("<III")
        self.paks = []
        for _ in range(np_):
            n = self.z()
            (k,) = self.u("<I")
            lv = [self.z() for _ in range(k)]
            (c,) = self.u("<I")
            self.paks.append((n, lv, c))
        self.files = []
        for _ in range(nf):
            (fl,) = self.u("<H")
            if fl & 8:
                cnt, first = self.u("<HI")
                self.files.append(dict(dir=True, flags=fl, count=cnt, first=first, name=self.nm()))
            else:
                pk, off, us, cs = self.u("<HIII")
                self.files.append(
                    dict(dir=False, flags=fl, pak=pk, off=off, usize=us, csize=cs, name=self.nm())
                )
        self.end = self.p
        self.ndup = nd
        self.d = None
        self.paths = {}
        child = set()
        for f in self.files:
            if f["dir"]:
                child.update(range(f["first"], f["first"] + f["count"]))

        def walk(i, pre):
            f = self.files[i]
            n = pre + f["name"].replace("\\", "/")
            if not f["dir"]:
                self.paths[n] = i
                return
            for j in range(f["first"], f["first"] + f["count"]):
                walk(j, n + "/" if n else "")

        for i in range(len(self.files)):
            if i not in child:
                walk(i, "")

        try:
            os.makedirs(cd, exist_ok=True)
            tmp = f"{cf}.{os.getpid()}"
            with open(tmp, "wb") as fh:
                pickle.dump((self.ver, self.comp, self.paks, self.files, self.paths), fh, protocol=5)
            os.replace(tmp, cf)
        except OSError:
            pass

    def u(self, fmt):
        r = struct.unpack_from(fmt, self.d, self.p)
        self.p += struct.calcsize(fmt)
        return r

    def raw(self, n):
        r = self.d[self.p : self.p + n]
        self.p += n
        return r

    def z(self):
        e = self.d.index(b"\0", self.p)
        r = self.d[self.p : e].decode("latin1")
        self.p = e + 1
        return r

    def nm(self):
        ln, x = self.u("<BB")
        b = self.raw(ln)
        return bytes(c ^ x for c in b[:-1]).decode("latin1")

    def read(self, path):
        f = self.files[self.paths[path]]
        pak_path = os.path.join(self.game_dir, self.paks[f["pak"]][0])
        with open(pak_path, "rb") as h:
            h.seek(f["off"])
            c = h.read(f["csize"])
        if f["csize"] == f["usize"]:
            return c
        if _LZ4_C is not None:
            out = ctypes.create_string_buffer(f["usize"] + 64)
            o = 0
            p = 0
            base = ctypes.addressof(out)
            while o < f["usize"] and p < len(c):
                bs, us = struct.unpack_from("<II", c, p)
                dl = min(o, 65536)
                r = _LZ4_C.LZ4_decompress_safe_usingDict(
                    c[p + 8 : p + bs], base + o, bs - 8, us, base + o - dl, dl
                )
                if r < 0:
                    raise IOError(f"lz4 fail at {p} bs={bs} us={us} r={r}")
                o += r
                p += bs
            assert o == f["usize"], (o, f["usize"])
            return out.raw[:o]
        if _lz4_block is not None:
            out = bytearray(f["usize"])
            o = 0
            p = 0
            while o < f["usize"] and p < len(c):
                bs, us = struct.unpack_from("<II", c, p)
                dl = min(o, 65536)
                dict_bytes = bytes(out[o - dl : o]) if dl > 0 else b""
                chunk = _lz4_block.decompress(c[p + 8 : p + bs], uncompressed_size=us, dict=dict_bytes)
                out[o : o + len(chunk)] = chunk
                o += len(chunk)
                p += bs
            assert o == f["usize"], (o, f["usize"])
            return bytes(out)
        raise RuntimeError(
            "Neither system liblz4 nor Python `lz4` package is installed. "
            "Install via `pip install lz4` or your OS liblz4 package."
        )


if __name__ == "__main__":
    v = VFX(sys.argv[1] if len(sys.argv) > 1 else "content.vfx")
    print(f"game={v.game_dir} ver={v.ver} files={len(v.files)} paths={len(v.paths)} paks={len(v.paks)}")
