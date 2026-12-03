import ctypes
import json
import mmap
import os
import sqlite3

DB = os.environ["PROD_RO_DB"]
libc = ctypes.CDLL(None, use_errno=True)
PAGE = os.sysconf("SC_PAGE_SIZE")


def resident(path):
    size = os.path.getsize(path)
    if not size:
        return size, 0
    with open(path, "rb") as f:
        m = mmap.mmap(f.fileno(), size, prot=mmap.PROT_READ)
        n = (size + PAGE - 1) // PAGE
        vec = (ctypes.c_ubyte * n)()
        addr = ctypes.c_void_p.from_buffer(ctypes.c_char.from_buffer(m)) if False else None
        buf = (ctypes.c_char * size).from_buffer_copy(b"") if False else None
        base = ctypes.addressof(ctypes.c_char.from_buffer(m))
        rc = libc.mincore(ctypes.c_void_p(base), ctypes.c_size_t(size), vec)
        hit = sum(v & 1 for v in vec) if rc == 0 else -1
        del base
        m.close()
    return size, hit * PAGE


def main():
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    page_size, = con.execute("PRAGMA page_size").fetchone()
    page_count, = con.execute("PRAGMA page_count").fetchone()
    out = {"page_size": page_size, "page_count": page_count, "mem_total_mb": os.sysconf("SC_PHYS_PAGES") * PAGE // 2**20}
    for suffix in ("", "-wal"):
        try:
            size, hot = resident(DB + suffix)
            out[f"file{suffix or '-db'}"] = {"mb": size // 2**20, "in_page_cache_mb": hot // 2**20}
        except (OSError, BufferError, ValueError) as exc:
            out[f"file{suffix or '-db'}"] = str(exc)
    for line in open("/proc/meminfo"):
        k = line.split(":")[0]
        if k in ("MemAvailable", "Cached", "Active(file)", "Inactive(file)"):
            out[k] = int(line.split()[1]) // 1024
    print(json.dumps(out))


if __name__ == "__main__":
    main()
