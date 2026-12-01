#!/usr/bin/env python3
"""Parser for the Annex 3 validation tables (A3.1-A3.6) of JRC EUROMOD country reports.

scripts/build_euromod_jrc_checkpoints.py uses it to extract the EUROMOD cells of the
JRC EUROMOD country reports 2026 (Y16).

Input: a `pdftotext -layout` text file of a JRC EUROMOD country report.
Output: a CSV with one line per printed numeric cell (NaN cells omitted), plus
optional diagnostics (JSON) and a row-level ratio self-consistency check.

Stdlib only. Usage:
    python3 scripts/jrc_euromod_annex.py FILE.txt [--out cells.csv] [--diag diag.json]
                                     [--country XX] [--report Y16]

Layout facts this relies on (checked across 27 Y16 reports + BE Y15):
  * Tables start with "Table A3.N. <standard title>" (with a period after N).
    Some reports also have an unrelated "Annex 3" (database description) whose
    tables are titled "Table A3.N <text>" without the period; those are skipped
    because their titles do not match the standard validation titles.
  * A3.1/A3.2 header: Simulated(Y/N) | EUROMOD x4 | External x4 | Ratio x4.
    A3.3-A3.6 header: Simulated(Y/N) | EUROMOD x4 | SILC x4 | Ratio x4 |
    External x4 | Ratio x4.  Years come from the "(Y / N) 2022 ..." line.
  * A data line ends with exactly 12 (A3.1/2) or 20 (A3.3-6) value tokens,
    each either a number with comma thousands separators or "NaN". Component
    rows carry a Y/N flag before the values; aggregate rows (ils_* groups) in
    many countries carry values but no flag.
  * Wrapped labels: the values sit on the FIRST line of the cell; the rest of
    the label (often the "(code)") follows on the next line(s).  A label is
    complete when its parentheses balance and it ends with ")".
  * "Source"/"Comments" are printed in a separate block after the table:
    "... continued Table A3.1" (Y16) or "Continued..." (Y15).  The A3.1 block
    serves A3.1+A3.2, A3.3 serves A3.3+A3.4, A3.5 serves A3.5+A3.6.
"""

import argparse
import csv
import json
import os
import re
import sys

TITLE_RE = re.compile(
    r"^\s*Table A3\.(\d+)\.\s+("
    r"Original income in EUROMOD - (?:Number of recipients|Annual amounts)"
    r"|Direct taxes and SIC - (?:Number of payers|Annual amounts)"
    r"|Benefits - (?:Number of recipients|Annual amounts)"
    r"|Distribution of equivalised disposable income"
    r"|At-risk-of-poverty rates"
    r"|Consumption taxes \((?:non-)?calibrated\)"
    r")(.*)$"
)
CONT_RE = re.compile(
    r"^\s*(?:\.\.\.\s*)?continued(?:\s+Table\s+A3\.(\d+))?\s*(?:\.\.\.)?\s*$", re.I
)
VAL_RE = re.compile(r"^(?:-?\d{1,3}(?:,\d{3})*(?:\.\d+)?|-?\d+(?:\.\d+)?|NaN)$")
YEAR_RE = re.compile(r"^(19|20)\d\d$")
PAGE_RE = re.compile(r"^\s*\d{1,4}\s*$")
CODE_RE = re.compile(r"\(\s*([a-z][A-Za-z0-9_]*(?:\s*-\s*[a-z][A-Za-z0-9_]*)?)\s*\)")
GROUP_WORDS = {
    "Simulated",
    "EUROMOD",
    "SILC",
    "Ratio",
    "External",
    "Source",
    "Comments",
}

SERIES_12 = ["euromod", "external", "external_ratio"]
SERIES_20 = ["euromod", "silc", "silc_ratio", "external", "external_ratio"]
HEADER_TO_SERIES = {"EUROMOD": "euromod", "SILC": "silc", "External": "external"}

UNITS = {
    1: "thousand persons",
    2: "million national currency per year",
    3: "thousand persons",
    4: "million national currency per year",
    5: "thousand persons",
    6: "million national currency per year",
    9: "million national currency per year",
    10: "million national currency per year",
}
# Currency of amount tables (A3.2/A3.4/A3.6/A3.9/A3.10).  No report states it in the annex; DK (Y16 txt
# l.2712-2713) and PL (l.3902-3903) state that EUROMOD amounts are in national currency, the rest is inferred
# from magnitudes (e.g. HU yem 2022 = 17,670,859 million).  HR (euro since 2023) prints EUR for 2022 as well.
# BG joined the euro on 2026-01-01 but the Y16 report still prints BGN (inferred: PIT 2022 ~ 5,225 million).
NON_EURO = {
    "BG": "BGN",
    "CZ": "CZK",
    "DK": "DKK",
    "HU": "HUF",
    "PL": "PLN",
    "RO": "RON",
    "SE": "SEK",
}
SOURCE_BLOCK_OF = {1: 1, 2: 1, 3: 3, 4: 3, 5: 5, 6: 5, 9: 9, 10: 10}
WANTED = {
    1,
    2,
    3,
    4,
    5,
    6,
}  # --consumption adds 9 and 10 (same 12-value layout, no Source block)


def n_values(tn):
    return 20 if tn in (3, 4, 5, 6) else 12


def tokens_with_cols(line):
    return [(m.group(0), m.start()) for m in re.finditer(r"\S+", line)]


def label_complete(label):
    """Group-header text: complete when parentheses balance and it ends with ')'."""
    s = label.rstrip()
    return s.endswith(")") and s.count("(") <= s.count(")")


CODE_PAT = r"\(\s*([a-z][A-Za-z0-9_]*(?:\s*-\s*[a-z][A-Za-z0-9_]*)?)\s*\)"
CODE_END_RE = re.compile(CODE_PAT + r"$")


def code_terminated(label):
    """Label ends with a EUROMOD-style (code), e.g. '(yem)', '(ils_sicse)', '(il_ext_simANF)'."""
    return bool(CODE_END_RE.search(label.rstrip()))


def label_done(label):
    s = label.rstrip()
    if code_terminated(s):
        return True  # even when the printed label has unbalanced parentheses
    if s.count("(") > s.count(")"):
        return False
    return s.endswith(")") and bool(
        find_code(s)
    )  # "... (ils_sicee) (NOTE: some components are hidden!)"


def needs_continuation(label, nxt, kind="component"):
    """Does text line `nxt` continue the label of the data row above it?

    Values sit on the first line of a wrapped cell, so continuation lines
    follow the data line.  Group headers ("Pensions (ils_pen)") must not be
    swallowed.
    """
    s = label.rstrip()
    if label_done(s):
        if code_terminated(s):
            # "(workbonus)" looks like a code: accept "(tsceerd_s)" / "(admin data) (code)" /
            # "(NOTE: ...)" or a lowercase continuation that ends with a code
            if nxt.startswith("(") and not nxt.startswith("(ils_"):
                return True
            if nxt[:1].islower() and code_terminated(nxt) and "(ils_" not in nxt:
                return True
        return False
    if "(ils_" in nxt and not nxt.startswith("(ils_"):
        # wrapped mid-phrase ("Deduction for Socia Insurance" + "Contributions (SicSE) (ils_sicse)") continues;
        # after a closed phrase it is a new group header ("Pensions (ils_pen)")
        return not s.endswith(")")
    return True


def join_wrap(a, b):
    a = a.rstrip()
    b = b.strip()
    if not a:
        return b
    if re.search(r"[A-Za-z]-$", a) and b[:1].islower():
        return a + b
    return a + " " + b


def find_code(label):
    codes = CODE_RE.findall(label)
    if not codes:
        return ""
    return re.sub(r"\s+", " ", codes[-1]).strip()


def parse_value(tok):
    if tok == "NaN":
        return None
    return float(tok.replace(",", ""))


def nows(s):
    return re.sub(r"\s+", "", s)


class Row:
    __slots__ = (
        "table",
        "label",
        "flag",
        "raw",
        "line_no",
        "page",
        "group",
        "kind",
        "source",
        "comments",
        "source_status",
        "idx",
        "ncont",
    )

    def __init__(self, table, label, flag, raw, line_no, page, group, idx):
        self.table = table
        self.label = label
        self.flag = flag
        self.raw = raw
        self.line_no = line_no
        self.page = page
        self.group = group
        self.kind = "component" if flag else "aggregate"
        self.source = ""
        self.comments = ""
        self.source_status = "no_block"
        self.idx = idx


def parse_text(text, wanted=None):
    wanted = WANTED if wanted is None else wanted
    raw_lines = text.split("\n")
    # page tracking: pdftotext writes \f at each page boundary (normally at the start of a line).
    # Keep one entry per file line so txt_line matches `sed -n` numbering.
    lines, pages = [], []
    page = 1
    for raw_line in raw_lines:
        nff = raw_line.count("\f")
        if nff:
            lead = len(raw_line) - len(raw_line.lstrip("\f"))
            page += lead
            lines.append(raw_line.replace("\f", ""))
            pages.append(page)
            page += nff - lead
        else:
            lines.append(raw_line)
            pages.append(page)
    issues = []
    tables = {}  # table number -> dict(years, series, rows, title)
    blocks = {}  # source-block table number -> list of (line_no, page, line, src_col, com_col)
    state = None  # 'data' | 'post' | 'source'
    cur = None  # current table number
    cur_block = None
    open_row = None
    pending_group = ""
    group = ""
    src_cols = None
    for i, line in enumerate(lines):
        ln = i + 1
        pg = pages[i]
        m = TITLE_RE.match(line)
        if m and "...." not in line:
            n = int(m.group(1))
            open_row = None
            pending_group = ""
            group = ""
            cur = n
            if n not in wanted:
                state = None
                continue
            if n in tables:
                issues.append({"type": "duplicate_table_title", "table": n, "line": ln})
            tables[n] = {
                "title": (m.group(2) + m.group(3)).strip(),
                "line": ln,
                "page": pg,
                "years": None,
                "series": None,
                "rows": [],
            }
            state = "data"
            continue
        if cur is None or cur not in wanted:
            continue
        stripped = line.strip()
        cm = CONT_RE.match(line)
        if cm:
            bn = int(cm.group(1)) if cm.group(1) else cur
            if bn != cur:
                issues.append(
                    {
                        "type": "continued_table_mismatch",
                        "line": ln,
                        "continued": bn,
                        "current": cur,
                    }
                )
            cur_block = bn
            blocks.setdefault(bn, [])
            open_row = None
            state = "source"
            src_cols = None
            continue
        if not stripped or PAGE_RE.match(line):
            continue
        toks = tokens_with_cols(line)
        words = [t for t, _ in toks]
        if state == "source":
            if "Source" in words and "Comments" in words and len(words) <= 3:
                src_cols = (line.index("Source"), line.index("Comments"))
                continue
            if stripped.startswith("Source:") or re.match(r"^Notes?\s*:", stripped):
                state = "post"
                continue
            if src_cols is None:
                issues.append(
                    {
                        "type": "source_line_before_header",
                        "line": ln,
                        "text": stripped[:120],
                    }
                )
                continue
            blocks[cur_block].append((ln, pg, line, src_cols[0], src_cols[1]))
            continue
        # header lines (first table header or repeated after a page break)
        if "(Y / N)" in line or all(
            w in GROUP_WORDS or w == "(Y" or w == "/" or w == "N)" for w in words
        ):
            years = [w for w in words if YEAR_RE.match(w)]
            if years:
                t = tables[cur]
                if t["years"] is None:
                    t["years"] = years
                elif t["years"] != years:
                    issues.append(
                        {
                            "type": "header_years_differ",
                            "table": cur,
                            "line": ln,
                            "years": years,
                        }
                    )
            elif "EUROMOD" in words or "External" in words:
                t = tables[cur]
                grp = [w for w in words if w in HEADER_TO_SERIES]
                if t["series"] is None:
                    t["series"] = grp
            if state == "post":
                state = "data"
            continue
        if all(YEAR_RE.match(w) for w in words):
            continue
        if state == "post":
            continue
        if stripped.startswith("Source:") or re.match(r"^Notes?\s*:", stripped):
            open_row = None
            state = "post"
            continue
        # data line?
        nexp = n_values(cur)
        k = len(toks)
        while k > 0 and VAL_RE.match(toks[k - 1][0]):
            k -= 1
        nvals = len(toks) - k
        if nvals >= nexp:
            vstart = len(toks) - nexp
            flag = ""
            lab_end = vstart
            if vstart > 0 and toks[vstart - 1][0] in ("Y", "N"):
                flag = toks[vstart - 1][0]
                lab_end = vstart - 1
            if nvals > nexp:
                issues.append(
                    {
                        "type": "extra_numeric_tokens_in_label",
                        "table": cur,
                        "line": ln,
                        "text": stripped[:160],
                    }
                )
            label = line[: toks[lab_end][1]].strip() if lab_end < len(toks) else ""
            raw = [t for t, _ in toks[vstart:]]
            if pending_group and not label_complete(pending_group):
                # an unterminated text line right before a data line: treat as label prefix
                issues.append(
                    {
                        "type": "label_prefix_line",
                        "table": cur,
                        "line": ln,
                        "prefix": pending_group,
                        "label": label,
                    }
                )
                label = join_wrap(pending_group, label)
                pending_group = ""
            if not label:
                issues.append(
                    {
                        "type": "empty_label",
                        "table": cur,
                        "line": ln,
                        "text": stripped[:160],
                    }
                )
            row = Row(cur, label, flag, raw, ln, pg, group, len(tables[cur]["rows"]))
            if not flag:
                group = label  # updated when label completes
            tables[cur]["rows"].append(row)
            open_row = row
            continue
        if nvals > 0 and nvals != nexp and k > 0 and toks[k - 1][0] in ("Y", "N"):
            issues.append(
                {
                    "type": "value_count_mismatch",
                    "table": cur,
                    "line": ln,
                    "nvals": nvals,
                    "expected": nexp,
                    "text": stripped[:160],
                }
            )
        # plain text line: label continuation or group header
        if open_row is not None and needs_continuation(
            open_row.label, stripped, open_row.kind
        ):
            open_row.label = join_wrap(open_row.label, stripped)
            open_row.ncont = getattr(open_row, "ncont", 0) + 1
            if open_row.ncont == 10:
                issues.append(
                    {
                        "type": "long_label_continuation",
                        "table": cur,
                        "line": open_row.line_no,
                        "label": open_row.label[:200],
                    }
                )
            if open_row.kind == "aggregate":
                group = open_row.label
            continue
        open_row = None
        tables[cur].setdefault("text_lines", []).append((ln, stripped))
        pending_group = (
            join_wrap(pending_group, stripped) if pending_group else stripped
        )
        if label_complete(pending_group):
            group = pending_group
            pending_group = ""
    for tn, t in tables.items():
        for r in t["rows"]:
            if not find_code(r.label):
                issues.append(
                    {
                        "type": "row_label_without_code",
                        "table": tn,
                        "line": r.line_no,
                        "label": r.label,
                    }
                )
    return tables, blocks, issues, lines


def parse_source_block(block_lines, rows, issues, table_no):
    """Align a Source/Comments block with the rows of its table.

    Each row label (whitespace removed) is consumed token by token from the
    left of each block line; tokens left over go to Source or Comments by
    their column relative to the 'Comments' header.
    """
    exp = [(r, nows(r.label)) for r in rows]
    p = 0  # next expected row index
    cur = None  # [row, label_nows, pos_consumed]
    last = None
    unmatched = 0
    for ln, pg, line, src_col, com_col in block_lines:
        toks = tokens_with_cols(line)
        consumed = 0
        target = None
        in_label_zone = bool(toks) and toks[0][1] < src_col - 1
        # 1) continue consuming the open row's label
        if in_label_zone and cur is not None and cur[2] < len(cur[1]):
            pos = cur[2]
            j = 0
            while j < len(toks) and cur[1].startswith(toks[j][0], pos):
                pos += len(toks[j][0])
                j += 1
            if j > 0:
                cur[2] = pos
                consumed = j
                target = cur[0]
        # 2) start a not-yet-matched row: prefer the longest label match, ties -> nearest at/after p
        if target is None and in_label_zone:
            best = None
            order = list(range(p, len(exp))) + list(range(0, p))
            for q in order:
                r, e = exp[q]
                if r.source_status == "matched":
                    continue
                pos = 0
                j = 0
                while j < len(toks) and e.startswith(toks[j][0], pos):
                    pos += len(toks[j][0])
                    j += 1
                if j == 0:
                    continue
                left_in_label_zone = [t for t, c in toks[j:] if c < src_col - 1]
                full = pos == len(e)
                # label column overflow: source text may start left of the 'Source' header
                ok = (
                    full
                    or not left_in_label_zone
                    or (len(left_in_label_zone) <= 1 and j >= 2)
                    or (j >= 3 and pos >= 20)
                )
                if not ok:
                    continue
                if best is None or pos > best[1]:
                    best = (q, pos, j)
            if best is not None:
                q, pos, j = best
                r, e = exp[q]
                if q != p:
                    issues.append(
                        {
                            "type": "source_block_order_differs",
                            "table": table_no,
                            "line": ln,
                            "expected": exp[p][0].label[:80] if p < len(exp) else None,
                            "matched": r.label[:80],
                        }
                    )
                cur = [r, e, pos]
                p = q + 1
                while p < len(exp) and exp[p][0].source_status == "matched":
                    p += 1
                consumed = j
                target = r
                r.source_status = "matched"
        rest = toks[consumed:]
        if target is None:
            # wrapped source/comment text (starts in the source zone) or a group header
            if toks and toks[0][1] >= src_col - 2 and last is not None:
                target = last
            else:
                unmatched += 1
                continue
        src = [t for t, c in rest if c < com_col - 1]
        com = [t for t, c in rest if c >= com_col - 1]
        if src:
            target.source = join_src(target.source, " ".join(src))
        if com:
            target.comments = join_src(target.comments, " ".join(com))
        last = target
    for r, _ in exp:
        if r.source_status != "matched":
            r.source_status = "missing_in_block"
            issues.append(
                {
                    "type": "row_missing_in_source_block",
                    "table": table_no,
                    "line": r.line_no,
                    "label": r.label[:120],
                }
            )
    return unmatched


def join_src(a, b):
    if not a:
        return b
    if (a.endswith("-") or a.endswith("/") or a.endswith("_")) and (
        "http" in a.split()[-1] or "/" in a.split()[-1]
    ):
        return a + b
    return a + " " + b


def assign_sources(tables, blocks, issues):
    stats = {}
    for bn, bl in blocks.items():
        if bn not in tables:
            issues.append({"type": "source_block_without_table", "table": bn})
            continue
        unmatched = parse_source_block(bl, tables[bn]["rows"], issues, bn)
        stats[bn] = {"block_lines": len(bl), "unmatched_text_lines": unmatched}
    # copy to partner tables (A3.2 <- A3.1, A3.4 <- A3.3, A3.6 <- A3.5) by (code, occurrence) then label
    for tn, t in tables.items():
        sb = SOURCE_BLOCK_OF[tn]
        if sb == tn:
            continue
        if sb not in tables or sb not in blocks:
            continue
        src_rows = tables[sb]["rows"]
        by_code, by_label = {}, {}
        for r in src_rows:
            by_code.setdefault(find_code(r.label), []).append(r)
            by_label.setdefault(nows(r.label).lower(), []).append(r)
        used = {}
        for r in t["rows"]:
            c = find_code(r.label)
            key = ("c", c)
            cand = by_code.get(c, []) if c else []
            if not cand:
                key = ("l", nows(r.label).lower())
                cand = by_label.get(key[1], [])
            k = used.get(key, 0)
            if k < len(cand):
                s = cand[k]
                r.source, r.comments = s.source, s.comments
                r.source_status = ("from_A3.%d:" % sb) + s.source_status
                used[key] = k + 1
            else:
                r.source_status = "no_partner_row_in_A3.%d" % sb
    return stats


def report_and_country(path, country=None, report=None):
    b = os.path.basename(path)
    m = re.match(r"^(Y\d\d)_CR_([A-Z]{2})", b)
    if m:
        return country or m.group(2), report or m.group(1)
    m = re.match(r"^([A-Z]{2})_(Y\d\d)", b)
    if m:
        return country or m.group(1), report or m.group(2)
    return country or "", report or ""


def check_ratios(t, series):
    """Yield (row, year, kind, num, den, printed, computed, ok)."""
    years = t["years"]
    ny = len(set(years)) if years else 4
    for r in t["rows"]:
        vals = {}
        for si, s in enumerate(series):
            for yi in range(ny):
                vals[
                    (
                        s,
                        years[si * ny + yi]
                        if years and len(years) == len(series) * ny
                        else yi,
                    )
                ] = parse_value(r.raw[si * ny + yi])
        yl = sorted({y for (_, y) in vals})
        for y in yl:
            for num_s, den_s, rat_s in (
                ("euromod", "external", "external_ratio"),
                ("euromod", "silc", "silc_ratio"),
            ):
                if rat_s not in series:
                    continue
                a, b, pr = (
                    vals.get((num_s, y)),
                    vals.get((den_s, y)),
                    vals.get((rat_s, y)),
                )
                if a is None or b is None or pr is None:
                    if pr is not None and (a is None or b is None):
                        yield (r, y, rat_s, a, b, pr, None, "ratio_without_operand")
                    continue
                if b == 0:
                    yield (r, y, rat_s, a, b, pr, None, "zero_denominator")
                    continue
                comp = round(a / b, 2)
                if abs(comp - pr) <= 0.011:
                    yield (r, y, rat_s, a, b, pr, comp, "ok")
                    continue
                # can printed rounding (values to the unit) explain it?
                lo_a, hi_a = a - 0.5, a + 0.5
                lo_b, hi_b = (
                    max(b - 0.5, 1e-9) if b > 0 else b - 0.5,
                    b + 0.5 if b > 0 else min(b + 0.5, -1e-9),
                )
                cands = [x / y for x in (lo_a, hi_a) for y in (lo_b, hi_b) if y != 0]
                if min(cands) - 0.006 <= pr <= max(cands) + 0.006:
                    yield (r, y, rat_s, a, b, pr, comp, "mismatch_rounding_explained")
                else:
                    yield (r, y, rat_s, a, b, pr, comp, "mismatch")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("txt")
    ap.add_argument("--out")
    ap.add_argument("--diag")
    ap.add_argument("--country")
    ap.add_argument("--report")
    ap.add_argument(
        "--rows", help="also write a row-level CSV (one line per table row)"
    )
    ap.add_argument(
        "--consumption",
        action="store_true",
        help="also parse A3.9/A3.10 (consumption taxes; same Simulated|EUROMOD|External|Ratio layout)",
    )
    a = ap.parse_args()
    text = open(a.txt, encoding="utf-8", errors="replace").read()
    country, report = report_and_country(a.txt, a.country, a.report)
    wanted = WANTED | ({9, 10} if a.consumption else set())
    tables, blocks, issues, _ = parse_text(text, wanted)
    src_stats = assign_sources(tables, blocks, issues)
    out = open(a.out, "w", newline="", encoding="utf-8") if a.out else sys.stdout
    w = csv.writer(out)
    w.writerow(
        [
            "country",
            "report",
            "table_id",
            "row_label",
            "variable_code",
            "simulated_flag",
            "series",
            "year",
            "raw_value",
            "value",
            "source_text",
            "comments_text",
            "unit",
            "currency",
            "row_kind",
            "group_label",
            "row_index",
            "pdf_page",
            "txt_line",
            "source_status",
        ]
    )
    currency = NON_EURO.get(country, "EUR")
    diag = {
        "file": a.txt,
        "country": country,
        "report": report,
        "tables": {},
        "issues": issues,
        "source_blocks": src_stats,
        "ratio_checks": {},
        "ratio_mismatches": [],
    }
    ncells = 0
    for tn in sorted(tables):
        t = tables[tn]
        nexp = n_values(tn)
        default_series = SERIES_12 if nexp == 12 else SERIES_20
        series = default_series
        if t["series"]:
            # header lists EUROMOD [SILC] External; a Ratio block follows SILC and External
            built = (
                ["euromod"]
                + (["silc", "silc_ratio"] if "SILC" in t["series"] else [])
                + ["external", "external_ratio"]
            )
            if built != default_series:
                issues.append(
                    {
                        "type": "unexpected_header_groups",
                        "table": tn,
                        "groups": t["series"],
                    }
                )
            series = built if len(built) * 4 == nexp else default_series
        years = t["years"]
        ny = 4
        if not years or len(years) != len(series) * ny:
            issues.append(
                {"type": "year_header_unexpected", "table": tn, "years": years}
            )
            years = None
        tcells = 0
        for r in t["rows"]:
            code = find_code(r.label)
            # group: nearest aggregate row or text group header above
            for si, s in enumerate(series):
                for yi in range(ny):
                    tok = r.raw[si * ny + yi]
                    v = parse_value(tok)
                    if v is None:
                        continue
                    y = years[si * ny + yi] if years else str(yi)
                    w.writerow(
                        [
                            country,
                            report,
                            "A3.%d" % tn,
                            r.label,
                            code,
                            r.flag,
                            s,
                            y,
                            tok,
                            repr(v)
                            if not v.is_integer()
                            else str(int(v))
                            if abs(v) < 1e15
                            else repr(v),
                            r.source,
                            r.comments,
                            UNITS[tn],
                            currency if "currency" in UNITS[tn] else "",
                            r.kind,
                            r.group,
                            r.idx,
                            r.page,
                            r.line_no,
                            r.source_status,
                        ]
                    )
                    tcells += 1
        ncells += tcells
        chk = {
            "ok": 0,
            "mismatch": 0,
            "mismatch_rounding_explained": 0,
            "zero_denominator": 0,
            "ratio_without_operand": 0,
        }
        chk_silc = dict(chk)
        if years:
            for r, y, kind, num, den, pr, comp, st in check_ratios(t, series):
                (chk if kind == "external_ratio" else chk_silc)[st] += 1
                if st in (
                    "mismatch",
                    "mismatch_rounding_explained",
                    "ratio_without_operand",
                ):
                    diag["ratio_mismatches"].append(
                        {
                            "table": "A3.%d" % tn,
                            "label": r.label,
                            "year": y,
                            "ratio_series": kind,
                            "euromod": num,
                            "denominator": den,
                            "printed": pr,
                            "computed": comp,
                            "status": st,
                            "txt_line": r.line_no,
                            "pdf_page": r.page,
                        }
                    )
        diag["ratio_checks"]["A3.%d" % tn] = {
            "external_ratio": chk,
            "silc_ratio": chk_silc,
        }
        nsrc = sum(1 for r in t["rows"] if r.source and r.source.strip("- ") != "")
        ncode = sum(1 for r in t["rows"] if find_code(r.label))
        diag["tables"]["A3.%d" % tn] = {
            "title": t["title"],
            "line": t["line"],
            "pdf_page": t["page"],
            "years": t["years"],
            "header_groups": t["series"],
            "rows": len(t["rows"]),
            "component_rows": sum(1 for r in t["rows"] if r.kind == "component"),
            "aggregate_rows": sum(1 for r in t["rows"] if r.kind == "aggregate"),
            "rows_with_code": ncode,
            "cells": tcells,
            "rows_with_nonblank_source": nsrc,
            "source_status_counts": _count(r.source_status for r in t["rows"]),
            "pages": sorted({r.page for r in t["rows"]}),
            "group_header_text_lines": t.get("text_lines", []),
        }
    diag["cells"] = ncells
    if a.rows:
        with open(a.rows, "w", newline="", encoding="utf-8") as f:
            rw = csv.writer(f)
            rw.writerow(
                [
                    "country",
                    "report",
                    "table_id",
                    "row_index",
                    "row_label",
                    "variable_code",
                    "simulated_flag",
                    "row_kind",
                    "group_label",
                    "pdf_page",
                    "txt_line",
                    "source_status",
                    "source_text",
                    "comments_text",
                    "raw_values",
                ]
            )
            for tn in sorted(tables):
                for r in tables[tn]["rows"]:
                    rw.writerow(
                        [
                            country,
                            report,
                            "A3.%d" % tn,
                            r.idx,
                            r.label,
                            find_code(r.label),
                            r.flag,
                            r.kind,
                            r.group,
                            r.page,
                            r.line_no,
                            r.source_status,
                            r.source,
                            r.comments,
                            " ".join(r.raw),
                        ]
                    )
    diag["missing_tables"] = ["A3.%d" % n for n in sorted(wanted) if n not in tables]
    if a.out:
        out.close()
    if a.diag:
        with open(a.diag, "w", encoding="utf-8") as f:
            json.dump(diag, f, indent=1, default=str)
    sys.stderr.write(
        "%s %s: %d cells, tables %s, issues %d, ratio mismatches %d\n"
        % (
            country,
            report,
            ncells,
            ",".join(sorted(diag["tables"])),
            len(issues),
            len(diag["ratio_mismatches"]),
        )
    )


def _count(it):
    d = {}
    for x in it:
        d[x] = d.get(x, 0) + 1
    return d


if __name__ == "__main__":
    main()
