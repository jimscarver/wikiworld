"""Read row data out of a mysqldump (.sql.gz), one database at a time.

Handles quoted strings with backslash escapes, NULL, numbers, and the
`CONVERT(0x… USING binary)` hex form mysqldump uses for binary columns.
Text comes back as latin-1 str so the original bytes survive; callers decode.
"""
import gzip
import re

ESC = {"0": "\0", "n": "\n", "r": "\r", "t": "\t", "Z": "\x1a", "b": "\b"}


def parse_values(s, i):
    """Yield each '(...)' tuple of an INSERT … VALUES list starting at s[i]."""
    n = len(s)
    while i < n:
        while i < n and s[i] in " ,\n;":
            i += 1
        if i >= n or s[i] != "(":
            return
        i += 1
        row = []
        while True:
            c = s[i]
            if c == "'":
                i += 1
                buf = []
                while True:
                    c = s[i]
                    if c == "\\":
                        nx = s[i + 1]
                        buf.append(ESC.get(nx, nx))
                        i += 2
                    elif c == "'":
                        if i + 1 < n and s[i + 1] == "'":
                            buf.append("'")
                            i += 2
                        else:
                            i += 1
                            break
                    else:
                        j = i
                        while s[j] not in "\\'":
                            j += 1
                        buf.append(s[i:j])
                        i = j
                row.append("".join(buf))
            elif s.startswith("CONVERT(0x", i):
                j = s.index(" USING ", i)
                row.append(bytes.fromhex(s[i + 10:j]).decode("latin-1"))
                i = s.index(")", j) + 1
            elif s.startswith("0x", i):
                j = i + 2
                while s[j] not in ",)":
                    j += 1
                row.append(bytes.fromhex(s[i + 2:j]).decode("latin-1"))
                i = j
            else:
                j = i
                while s[j] not in ",)":
                    j += 1
                tok = s[i:j].strip()
                row.append(None if tok == "NULL" else tok)
                i = j
            if s[i] == ",":
                i += 1
                continue
            if s[i] == ")":
                i += 1
                break
        yield row


def load(path, tables):
    """{db: {table: [row dict, …]}} for the named tables only."""
    dbs, db, cols, cur = {}, None, {}, None
    col_re = re.compile(r"^\s+`(\w+)`")
    with gzip.open(path, "rt", encoding="latin-1") as f:
        for line in f:
            if line.startswith("USE `"):
                db = line[5:line.index("`", 5)]
                dbs[db] = {}
                cols = {}
            elif line.startswith("CREATE TABLE `"):
                cur = line[14:line.index("`", 14)]
                cols[cur] = []
            elif cur and col_re.match(line):
                cols[cur].append(col_re.match(line).group(1))
            elif line.startswith(")"):
                cur = None
            elif line.startswith("INSERT INTO `"):
                t = line[13:line.index("`", 13)]
                if t not in tables:
                    continue
                k = line.index(" VALUES ") + 8
                rows = dbs[db].setdefault(t, [])
                rows.extend(dict(zip(cols[t], r)) for r in parse_values(line, k))
    return dbs
