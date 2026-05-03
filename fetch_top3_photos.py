#!/usr/bin/env python3
"""
Reads a Top 3 JSON and downloads only the necessary candidate photos from
the official TSE CDN ZIP for the given year/UF, copying them into the app cache.

Usage:
  python plans/maps/eleicoes-brasil/fetch_top3_photos.py --uf BA --ano 2014 --turno 1 
    --outputs-root .data/outputs [--cargo "DEPUTADO ESTADUAL"]

Notes:
  - Looks for Top3 JSON at <outputs-root>/eleicoes/v1/<UF>/<ano>-<turno>.top3.json
    or, when --cargo is provided, at <ano>-<turno>-<cargo-slug>.top3.json
  - Builds ZIP URL: https://cdn.tse.jus.br/estatistica/sead/eleicoes/eleicoes{ano}/fotos/foto_cand{ano}_{UF}_div.zip
  - Extracts only sequences found in each entry's `foto_url` field.
"""

from __future__ import annotations
import argparse
import json
import os
import re
from pathlib import Path
import subprocess


def slugify(s: str) -> str:
    try:
        import unicodedata
        s = unicodedata.normalize('NFD', s)
        s = ''.join(ch for ch in s if unicodedata.category(ch) != 'Mn')
    except Exception:
        pass
    s = (s or '').upper()
    return ''.join(ch if ch.isalnum() else '-' for ch in s).strip('-')


def extract_sequences(top3_path: Path) -> list[str]:
    data = json.loads(top3_path.read_text(encoding='utf-8'))
    seqs = set()
    rx = re.compile(r"/photo/(\d+)\b")
    for entry in data:
        for c in entry.get('top3', []):
            url = c.get('foto_url') or ''
            m = rx.search(url)
            if m:
                seqs.add(m.group(1))
    return sorted(seqs)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--uf', required=True)
    p.add_argument('--ano', type=int, required=True)
    p.add_argument('--turno', type=int, default=1)
    p.add_argument('--outputs-root', default=os.getenv('MAPS_OUTPUTS_ROOT', '.data/outputs'))
    p.add_argument('--cargo', default=None, help='Optional cargo to select cargo-specific Top3 files (e.g., "DEPUTADO ESTADUAL")')
    args = p.parse_args()

    uf = args.uf.upper()
    outputs_root = Path(args.outputs_root).resolve()
    # Prefer cargo-specific file when provided
    top3_dir = outputs_root / 'eleicoes' / 'v1' / uf
    top3_path = top3_dir / f"{args.ano}-{args.turno}.top3.json"
    if args.cargo:
        cslug = slugify(args.cargo)
        cand = top3_dir / f"{args.ano}-{args.turno}-{cslug}.top3.json"
        if cand.exists():
            top3_path = cand
    if not top3_path.exists():
        raise SystemExit(f"Top3 file not found: {top3_path}")

    seqs = extract_sequences(top3_path)
    if not seqs:
        print('No sequences found in Top3; nothing to fetch.')
        return
    zip_url = f"https://cdn.tse.jus.br/estatistica/sead/eleicoes/eleicoes{args.ano}/fotos/foto_cand{args.ano}_{uf}_div.zip"
    cmd = [
        'python', 'plans/maps/eleicoes-brasil/fotos.py',
        '--year', str(args.ano),
        '--uf', uf,
        '--zip-url', zip_url,
        '--outputs-root', str(outputs_root),
        '--limit', str(len(seqs)),
        '--seq',
    ] + seqs
    print('Fetching:', zip_url)
    print('Sequences:', len(seqs))
    subprocess.check_call(cmd)


if __name__ == '__main__':
    main()
