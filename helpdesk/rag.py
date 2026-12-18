"""RAG engine: document loading, section-level chunking with page numbers, BM25 retrieval,
sentence extraction and cross-document conflict detection. Pure python (no vector DB needed)."""
from __future__ import annotations
import math
import re
from collections import Counter
from dataclasses import dataclass, asdict
from pathlib import Path

STOP = set("""a an the and or of to in on at for from by with is are was were be been being am do does did
can could should would will may might shall must i my me we our you your it its this that these those as
if then than so not no any all what which who whom how when where why there their them they he she his her
about into up out over under per rs has have had get got also only such""".split())


def stem(w: str) -> str:
    for suf in ("ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[: -len(suf)]
    return w


def tokens(text: str) -> list[str]:
    return [stem(w) for w in re.findall(r"[a-z]+", text.lower()) if w not in STOP and len(w) > 1]


@dataclass
class Passage:
    pid: str
    doc_id: str
    title: str
    doc_type: str
    date: str
    topics: list
    page: int
    section: str       # e.g. "3.1"
    heading: str
    text: str

    def cite(self) -> str:
        return f"{self.title} ({self.doc_id}), Section {self.section} {self.heading}, p.{self.page}"


def _parse_txt(path: Path) -> list[Passage]:
    raw = path.read_text(encoding="utf-8-sig").splitlines()
    meta, i = {}, 0
    while i < len(raw) and raw[i].strip():
        if ":" not in raw[i]:
            break
        k, _, v = raw[i].partition(":")
        meta[k.strip().upper()] = v.strip()
        i += 1
    doc_id = meta.get("DOC-ID", path.stem.upper())
    base = dict(doc_id=doc_id, title=meta.get("TITLE", path.stem.replace("_", " ").title()),
                doc_type=meta.get("TYPE", "document"), date=meta.get("DATE", ""),
                topics=[t.strip().lower() for t in meta.get("TOPICS", "").split(",") if t.strip()])
    out, page, cur = [], 1, None
    fallback_lines: list[str] = []

    def flush():
        if cur and cur["lines"]:
            out.append(Passage(pid=f"{doc_id}#{cur['sec']}", page=cur["page"], section=cur["sec"], heading=cur["head"],
                               text=" ".join(cur["lines"]).strip(), **base))

    for line in raw[i:]:
        line = line.strip()
        m = re.match(r"=== PAGE (\d+) ===", line, flags=re.I)
        if m:
            page = int(m.group(1)); continue
        m = re.match(r"Section\s+([\d.]+)\s+(.*)", line, flags=re.I)
        if m:
            flush(); cur = {"sec": m.group(1), "head": m.group(2), "page": page, "lines": []}; continue
        if line:
            if cur is not None:
                cur["lines"].append(line)
            else:
                fallback_lines.append(line)
    flush()
    if not out and fallback_lines:
        out.append(Passage(pid=f"{doc_id}#1", page=1, section="1", heading=base["title"],
                           text=" ".join(fallback_lines).strip(), **base))
    return out


def _parse_pdf(path: Path) -> list[Passage]:
    """Optional PDF support: sections begin with 'Section X.Y Heading' on their own line (falls back per-page)."""
    from pypdf import PdfReader
    out = []
    base = dict(doc_id=path.stem.upper(), title=path.stem.replace("_", " ").title(), doc_type="document", date="", topics=[])
    for pno, pg in enumerate(PdfReader(str(path)).pages, start=1):
        cur = None
        loose: list[str] = []
        for raw_line in (pg.extract_text() or "").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            m = re.match(r"Section\s+([\d.]+)\s+(.*)", line, flags=re.I)
            if m:
                if cur: out.append(cur)
                cur = Passage(pid=f"{base['doc_id']}#{m.group(1)}", page=pno, section=m.group(1), heading=m.group(2), text="", **base)
            elif cur:
                cur.text = (cur.text + " " + line).strip()
            else:
                loose.append(line)
        if cur:
            out.append(cur)
        elif loose:
            out.append(Passage(pid=f"{base['doc_id']}#p{pno}", page=pno, section=str(pno), heading=f"Page {pno}",
                               text=" ".join(loose).strip(), **base))
    return out


def load_corpus(docs_dir: Path) -> list[Passage]:
    docs_dir = Path(docs_dir)
    if not docs_dir.exists():
        return []
    passages: list[Passage] = []
    for p in sorted(docs_dir.glob("*")):
        if not p.is_file():
            continue
        if p.suffix.lower() in (".txt", ".md"):
            passages += _parse_txt(p)
        elif p.suffix.lower() == ".pdf":
            passages += _parse_pdf(p)
    return passages


class Index:
    """BM25 over sections with a small topic boost."""
    def __init__(self, passages: list[Passage], k1=1.4, b=0.75):
        self.passages, self.k1, self.b = passages, k1, b
        self.toks = [tokens(p.heading + " " + p.heading + " " + p.text) for p in passages]
        self.avg = sum(map(len, self.toks)) / max(1, len(self.toks))
        df = Counter(t for ts in self.toks for t in set(ts))
        n = len(passages)
        self.idf = {t: math.log(1 + (n - d + 0.5) / (d + 0.5)) for t, d in df.items()}

    def search(self, query: str, k=6, topic: str | None = None) -> list[dict]:
        q = tokens(query)
        qset = set(q)
        res = []
        for p, ts in zip(self.passages, self.toks):
            tf, score = Counter(ts), 0.0
            for t in q:
                if t in tf:
                    f = tf[t]
                    score += self.idf.get(t, 0) * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * len(ts) / self.avg))
            if score <= 0:
                continue
            if topic and topic in p.topics:
                score *= 1.25
            cov = len(qset & set(ts)) / max(1, len(qset))
            res.append({"score": round(score, 3), "coverage": round(cov, 2), "passage": p})
        res.sort(key=lambda r: r["score"], reverse=True)
        return res[:k]


# ---------- sentences, quantities, conflicts ----------
def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text) if s.strip()]


_Q = [("%", r"(\d+(?:\.\d+)?)\s*(?:%|percent)"),
      ("Rs", r"(?:rs\.?|₹)\s*(\d[\d,]*)"),
      ("days", r"(\d+)\s*(?:working\s+|calendar\s+)?days?\b"),
      ("books", r"(\d+)\s*books?")]


def quantities(s: str) -> dict[str, set]:
    out = {}
    for unit, rx in _Q:
        vals = {m.replace(",", "") for m in re.findall(rx, s, flags=re.I)}
        if vals:
            out[unit] = vals
    return out


def fmt_vals(unit: str, vals) -> str:
    v = "/".join(sorted(vals, key=lambda x: float(x)))
    return {"%": f"{v}%", "Rs": f"Rs {v}"}.get(unit, f"{v} {unit}")


def best_sentences(passage: Passage, query: str, n=2) -> list[str]:
    q = set(tokens(query))
    scored = [(len(q & set(tokens(s))), s) for s in split_sentences(passage.text)]
    scored = [x for x in scored if x[0] > 0]
    scored.sort(key=lambda x: -x[0])
    return [s for _, s in scored[:n]]


def find_conflicts(passages: list[Passage], min_overlap=0.4) -> list[dict]:
    """Two sentences from DIFFERENT documents that talk about the same thing (token overlap) but state
    different numbers for the same unit are a conflict. Overlapping pairs are merged into one multi-source
    conflict. The latest-dated source is proposed as governing, but a human must confirm."""
    items = []
    for p in passages:
        for s in split_sentences(p.text):
            q = quantities(s)
            if q:
                items.append((p, s, q, set(tokens(s))))
    pairs = []  # (unit, {pid: (passage, sentence, values)}, shared tokens)
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            (p1, s1, q1, t1), (p2, s2, q2, t2) = items[i], items[j]
            if p1.doc_id == p2.doc_id or len(t1 & t2) / max(1, len(t1 | t2)) < min_overlap:
                continue
            for unit in set(q1) & set(q2):
                if q1[unit] != q2[unit]:
                    pairs.append((unit, {p1.pid: (p1, s1, q1[unit]), p2.pid: (p2, s2, q2[unit])}, t1 & t2))
    clusters = []  # merge pairs of the same unit that share a passage
    for unit, members, shared in pairs:
        for c in clusters:
            if c["unit"] == unit and set(c["members"]) & set(members):
                c["members"].update(members); c["shared"] |= shared; break
        else:
            clusters.append({"unit": unit, "members": dict(members), "shared": set(shared)})
    found = []
    for c in clusters:
        srcs = sorted(c["members"].values(), key=lambda x: (x[0].date, x[0].doc_id))
        newest = srcs[-1][0]
        tie = len(srcs) > 1 and srcs[-2][0].date == newest.date
        found.append({
            "unit": c["unit"],
            "subject": " / ".join(dict.fromkeys(p.heading for p, _, _ in srcs)),
            "sources": [{"doc_id": p.doc_id, "title": p.title, "type": p.doc_type, "date": p.date, "page": p.page,
                         "section": p.section, "sentence": s, "values": sorted(v)} for p, s, v in srcs],
            "proposed_governing": None if tie else newest.doc_id,
            "basis": ("Same date - cannot decide automatically." if tie else
                      f"Latest-dated source ({newest.doc_id}, {newest.date}) normally overrides earlier ones, "
                      f"but all of them are on record until staff confirm."),
        })
    return found
