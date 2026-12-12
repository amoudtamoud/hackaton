#!/usr/bin/env python3
"""
Learnova data profiler — stdlib only. Profiles all 20 input files for DATA_PROFILE.md.
"""
import csv, io, os, re, sys, zipfile, json
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict

INPUT = "/home/azureuser/klxTraining/data/input"
OUT = "/home/azureuser/klxTraining/docs/DATA_PROFILE.md"

def sniff_csv(path):
    with open(path, 'rb') as f:
        raw = f.read()
    bom = raw.startswith(b'\xef\xbb\xbf')
    text = raw.decode('utf-8-sig' if bom else 'utf-8', errors='replace')
    # sample first lines
    sample = '\n'.join(text.splitlines()[:5])
    semi = sample.count(';')
    com  = sample.count(',')
    delim = ';' if semi > com else ','
    crlf = b'\r\n' in raw
    lines = text.splitlines()
    return {
        'bom': bom, 'delim': delim, 'crlf': crlf,
        'lines': len(lines),
        'headers': next(csv.reader([lines[0]], delimiter=delim)) if lines else [],
    }

def profile_csv(path):
    info = sniff_csv(path)
    with open(path, encoding='utf-8-sig') as f:
        rdr = csv.reader(f, delimiter=info['delim'])
        rows = list(rdr)
    if not rows: return {**info, 'records': 0, 'blanks_per_col': {}}
    headers = rows[0]
    data = rows[1:]
    blanks = {h: 0 for h in headers}
    uniq   = {h: set() for h in headers}
    for r in data:
        for i, h in enumerate(headers):
            v = r[i].strip() if i < len(r) else ''
            if not v: blanks[h] += 1
            else: uniq[h].add(v)
    return {
        **info,
        'records': len(data),
        'cols': len(headers),
        'blanks': {h: blanks[h] for h in headers},
        'distinct': {h: len(uniq[h]) for h in headers},
    }

# --- xlsx stdlib reader ---
NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
def load_xlsx(path):
    z = zipfile.ZipFile(path)
    # shared strings
    ss = []
    if 'xl/sharedStrings.xml' in z.namelist():
        root = ET.fromstring(z.read('xl/sharedStrings.xml'))
        for si in root.findall(NS+'si'):
            # concat all <t> text under si
            text = ''.join(t.text or '' for t in si.iter(NS+'t'))
            ss.append(text)
    # workbook sheets
    wb = ET.fromstring(z.read('xl/workbook.xml'))
    sheets = []
    for s in wb.find(NS+'sheets').findall(NS+'sheet'):
        sheets.append({'name': s.get('name'), 'sheetId': s.get('sheetId'), 'rId': s.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')})
    # rels
    rels = ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))
    rel_map = {}
    for r in rels:
        rel_map[r.get('Id')] = r.get('Target')
    # read first sheet
    results = {}
    for s in sheets:
        target = rel_map[s['rId']]
        # rels targets are often relative like "worksheets/sheet1.xml"; normalise
        if target.startswith('/'):
            target = target.lstrip('/')
        elif not target.startswith('xl/'):
            target = 'xl/' + target
        root = ET.fromstring(z.read(target))
        sheet_rows = []
        sd = root.find(NS+'sheetData')
        if sd is None:
            results[s['name']] = []
            continue
        for row in sd.findall(NS+'row'):
            cells = {}
            for c in row.findall(NS+'c'):
                ref = c.get('r')
                col = re.match(r'[A-Z]+', ref).group(0)
                t = c.get('t')
                v = c.find(NS+'v')
                if v is None:
                    is_ = c.find(NS+'is')
                    if is_ is not None:
                        text = ''.join(tn.text or '' for tn in is_.iter(NS+'t'))
                        cells[col] = text
                    continue
                val = v.text or ''
                if t == 's':
                    cells[col] = ss[int(val)]
                elif t == 'b':
                    cells[col] = 'True' if val == '1' else 'False'
                else:
                    cells[col] = val
            sheet_rows.append(cells)
        results[s['name']] = sheet_rows
    return results

def col_to_num(col):
    n = 0
    for c in col: n = n*26 + (ord(c)-ord('A')+1)
    return n

def xlsx_grid(sheet):
    """Convert list-of-dict (col letter -> value) into a dense 2D list using headers from row 0."""
    if not sheet: return [], []
    max_col = 0
    for row in sheet:
        for col in row:
            max_col = max(max_col, col_to_num(col))
    # header row = first
    def row_vals(row, max_col):
        out = []
        for i in range(1, max_col+1):
            # col num i -> letters
            s=''
            n=i
            while n>0:
                n, r = divmod(n-1, 26)
                s = chr(r+ord('A')) + s
            out.append(row.get(s, ''))
        return out
    headers = row_vals(sheet[0], max_col)
    data = [row_vals(r, max_col) for r in sheet[1:]]
    return headers, data

def profile_xlsx(path):
    sheets = load_xlsx(path)
    out = {}
    for name, rows in sheets.items():
        headers, data = xlsx_grid(rows)
        out[name] = {
            'cols': len(headers),
            'headers': headers,
            'records': len(data),
        }
    return out

def main():
    files = sorted(os.listdir(INPUT))
    md = ["# DATA_PROFILE.md — Input file profile (generated)", "",
          f"Reference folder: `data/input/` — {len(files)} files.", ""]
    for name in files:
        path = os.path.join(INPUT, name)
        md.append(f"## `{name}`")
        md.append(f"- size: {os.path.getsize(path)} bytes")
        try:
            if name.lower().endswith('.csv'):
                info = profile_csv(path)
                md.append(f"- format: CSV; BOM={info['bom']}; delim=`{info['delim']}`; CRLF={info['crlf']}")
                md.append(f"- records: {info['records']}; cols: {info['cols']}")
                md.append(f"- headers: `{info['headers']}`")
                # Show first 3 blank-heavy cols
                top = sorted(info['blanks'].items(), key=lambda x:-x[1])[:5]
                md.append(f"- top blank cols: {top}")
            elif name.lower().endswith('.xlsx'):
                info = profile_xlsx(path)
                for sn, si in info.items():
                    md.append(f"- sheet `{sn}`: {si['records']} data rows, {si['cols']} cols")
                    md.append(f"  - headers: `{si['headers'][:30]}`")
        except Exception as e:
            md.append(f"- ERROR: {type(e).__name__}: {e}")
        md.append("")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w') as f: f.write('\n'.join(md))
    print(f"Wrote {OUT}")

if __name__ == '__main__': main()
