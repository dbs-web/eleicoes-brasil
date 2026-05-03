#!/usr/bin/env python3
"""
Dev helper to write elections outputs in the exact shapes expected by the Next.js API routes.

It does NOT fetch from TSE; it only scaffolds local files to unblock UI/dev work.

Usage examples:
  python plans/maps/eleicoes-brasil/write_outputs.py --uf BA --ano 2022 --turno 1 \
    --aliases "FULANO" "CICLANO" --sample-ids 2902708 2927408

Outputs:
  .data/outputs/eleicoes/v1/<UF>/<ano>-<turno>.top3.json
  .data/outputs/eleicoes/v1/<UF>/candidato/<alias-slug>-<ano>-<turno>.json
"""

from __future__ import annotations
import argparse
import json
import os
import re
from pathlib import Path
from typing import List

UFS = {
    'AC','AL','AM','AP','BA','CE','DF','ES','GO','MA','MG','MS','MT','PA','PB','PE','PI','PR','RJ','RN','RO','RR','RS','SC','SE','SP','TO'
}

def slugify_urna(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize('NFD', s)
    s = ''.join(ch for ch in s if unicodedata.category(ch) != 'Mn')
    s = s.upper()
    s = re.sub(r"[^A-Z0-9]+", '-', s)
    return s.strip('-')

def ensure_dir(p: Path) -> None:
    p.mkdir(parents=True, exist_ok=True)

def write_top3(root: Path, uf: str, ano: int, turno: int, ids: List[str]) -> Path:
    outdir = root / 'eleicoes' / 'v1' / uf
    ensure_dir(outdir)
    outfile = outdir / f"{ano}-{turno}.top3.json"

    results = []
    for idx, mid in enumerate(ids):
        # simple deterministic sample data for dev
        a = 55 - (idx % 10)
        b = 35 - (idx % 7)
        c = max(0, 100 - a - b - (idx % 5))
        results.append({
            "id_ibge": str(mid),
            "top3": [
                {"nome": "CAND_A", "partido": "AAA", "percentual": round(a, 1), "eleito": True},
                {"nome": "CAND_B", "partido": "BBB", "percentual": round(b, 1)},
                {"nome": "CAND_C", "partido": "CCC", "percentual": round(c, 1)},
            ],
        })

    with outfile.open('w', encoding='utf-8') as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    return outfile

def write_candidate(root: Path, uf: str, ano: int, turno: int, alias: str, ids: List[str]) -> Path:
    outdir = root / 'eleicoes' / 'v1' / uf / 'candidato'
    ensure_dir(outdir)
    slug = slugify_urna(alias)
    outfile = outdir / f"{slug}-{ano}-{turno}.json"

    series = []
    for idx, mid in enumerate(ids):
        pct = max(0.0, 20.0 - (idx % 9))  # descending sample
        votos = int(1000 + (idx * 37))
        ranking = (idx % 5) + 1
        series.append({
            "id": str(mid),
            "votos": votos,
            "pct": round(pct, 1),
            "ranking": ranking,
        })

    with outfile.open('w', encoding='utf-8') as f:
        json.dump(series, f, ensure_ascii=False, indent=2)
    return outfile

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--uf', required=True, help='UF (e.g., BA)')
    parser.add_argument('--ano', type=int, default=2022)
    parser.add_argument('--turno', type=int, default=1)
    parser.add_argument('--aliases', nargs='*', default=[], help='Candidate aliases (URNAs)')
    parser.add_argument('--sample-ids', nargs='*', default=['2902708','2927408'], help='IBGE municipality IDs to include')
    parser.add_argument('--outputs-root', default=os.getenv('MAPS_OUTPUTS_ROOT', '.data/outputs'))
    args = parser.parse_args()

    uf = args.uf.strip().upper()
    if uf not in UFS:
        raise SystemExit(f"Invalid UF: {uf}")

    root = Path(args.outputs_root).resolve()
    ids = [str(x).strip() for x in args.sample_ids if str(x).strip()]
    # Write Top3
    top3_path = write_top3(root, uf, args.ano, args.turno, ids)
    print(f"Wrote Top3: {top3_path}")

    # Write one candidate file per alias
    for alias in args.aliases:
        p = write_candidate(root, uf, args.ano, args.turno, alias, ids)
        print(f"Wrote Candidate: {p}")

if __name__ == '__main__':
    main()

