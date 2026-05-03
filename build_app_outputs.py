#!/usr/bin/env python3
"""
Builds app-facing outputs (.data/outputs/eleicoes/v1/...) from
plans/maps/eleicoes-brasil/data/output/votacao_zona.csv.gz

No network required. Expects the CSV.gz to exist (run `python tse.py votacao_zona` beforehand).
"""

from __future__ import annotations
import argparse
import csv
import gzip
import json
import os
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Tuple
import json
from collections import Counter

# Accept both "final" and legacy column names found in existing CSV
FIELD_ALIASES = {
    # normalized/final names
    'ano': ['ano', 'ano_eleicao', 'ANO_ELEICAO'],
    'turno': ['turno', 'numero_turno', 'NR_TURNO'],
    'sigla_unidade_federativa': ['sigla_unidade_federativa', 'sigla_uf', 'SG_UF'],
    'codigo_municipio': ['codigo_municipio', 'CD_MUNICIPIO', 'CODIGO_MUNICIPIO'],
    'nome_municipio': ['nome_municipio', 'NM_MUNICIPIO'],
    'cargo': ['cargo', 'descricao_cargo', 'DS_CARGO'],
    'nome_urna': ['nome_urna', 'NM_URNA_CANDIDATO'],
    'partido': ['sigla_partido', 'partido', 'SG_PARTIDO'],
    'numero_urna': ['numero_urna', 'NR_CANDIDATO'],
    'total_votos': ['total_votos', 'QT_VOTOS_NOMINAIS'],
    'totalizacao_turno': ['totalizacao_turno', 'descricao_totalizacao_turno', 'DS_SIT_TOT_TURNO'],
    'numero_sequencial': ['numero_sequencial', 'SQ_CANDIDATO'],
}

def unaccent_upper(s: str) -> str:
    s = unicodedata.normalize('NFD', s)
    s = ''.join(ch for ch in s if unicodedata.category(ch) != 'Mn')
    return s.upper()

def cargo_for_year(year: int) -> str:
    # Deprecated default; we now use --cargo. Keep a sensible fallback.
    return 'DEPUTADO ESTADUAL'

def ensure_dir(p: Path) -> None:
    p.mkdir(parents=True, exist_ok=True)

def normalize_name(s: str) -> str:
    s = unicodedata.normalize('NFD', s or '')
    s = ''.join(ch for ch in s if unicodedata.category(ch) != 'Mn')
    s = s.upper()
    # keep letters/spaces only
    s = ''.join(ch for ch in s if ('A' <= ch <= 'Z') or ch == ' ')
    s = ' '.join(s.split())
    return s

def load_name_to_ibge(uf: str) -> Dict[str, str]:
    root = Path(os.getenv('GEODATA_ROOT', '.data/geodata')).resolve()
    topo = root / 'v1' / 'uf' / f'{uf}.topo.json'
    mapping: Dict[str, str] = {}
    try:
        with topo.open('r', encoding='utf-8') as f:
            data = json.load(f)
        geoms = data.get('objects', {}).get('municipalities', {}).get('geometries', [])
        for g in geoms:
            props = g.get('properties', {})
            ibge = str(props.get('id') or '').strip()
            name = normalize_name(str(props.get('name') or ''))
            if ibge and name:
                mapping[name] = ibge
    except Exception:
        pass
    # Add UF-specific alias fixes for mojibake or punctuation-loss in CSVs
    uf = (uf or '').upper().strip()
    if uf == 'AL':
        # Geo has "OLHO D'ÁGUA ..." -> normalize_name => "OLHO D AGUA ...". Some CSVs lose characters or accents.
        mapping.setdefault('OLHO D GUA DO CASADO', '2705804')
        mapping.setdefault('OLHO D AGUA DO CASADO', '2705804')
        mapping.setdefault('OLHO D AGUA DAS FLORES', '2705705')
        mapping.setdefault("OLHO D AGUA GRANDE", '2705903')
        mapping.setdefault('TANQUE D ARCA', '2709004')
    if uf == 'BA':
        # Handle mojibake and punctuation-loss in some BA CSVs
        # CAMACÃ -> sometimes appears as CAMACAN (extra N)
        mapping.setdefault('CAMACAN', '2905602')  # Camacã
        # DIAS D'ÁVILA variations
        mapping.setdefault('DIAS D AVILA', '2910057')
        mapping.setdefault('DIAS D  AVILA', '2910057')
        # MUQUÉM do São Francisco variations
        mapping.setdefault('MUQUEM DO SAO FRANCISCO', '2922250')
        mapping.setdefault('MUQUEM DO S FRANCISCO', '2922250')
        # Santa Terezinha (accent/punctuation variants)
        mapping.setdefault('SANTA TEREZINHA', '2928505')
        # Quijingue sometimes without diacritics or spacing variants
        mapping.setdefault('QUIJINGUE', '2925907')
    return mapping

def resolve_field(row: dict, header: List[str], key: str):
    for name in FIELD_ALIASES[key]:
        if name in row:
            return row.get(name)
        if name in header:
            return row.get(name)
    return None

def read_rows_merged(vz_path: Path):
    with gzip.open(vz_path, 'rt', encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f)
        header = list(reader.fieldnames or [])
        # Basic presence check for critical fields
        for must in ['codigo_municipio','total_votos']:
            if not any(a in header for a in FIELD_ALIASES[must]):
                raise SystemExit(f"Missing required field group for {must} in {vz_path.name}")
        for row in reader:
            yield row, header

def read_rows_ufcsv(csv_path: Path):
    # Per-UF TSE CSV: usually semicolon delimited, latin-1
    with open(csv_path, 'r', encoding='latin-1', newline='') as f:
        # sniff delimiter or assume ';'
        sample = f.read(2048)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample)
        except Exception:
            class _D: delimiter = ';'
            dialect = _D()
        reader = csv.DictReader(f, dialect=dialect)
        header = list(reader.fieldnames or [])
        # Basic field checks using raw names
        for must in ['codigo_municipio','total_votos']:
            if not any(a in header for a in FIELD_ALIASES[must]):
                raise SystemExit(f"Missing required field group for {must} in {csv_path.name}")
        for row in reader:
            yield row, header

def build_top3(uf: str, ano: int, turno: int, rows_iter, cargo_filter: str | None = None) -> List[Dict]:
    cargo = unaccent_upper(cargo_filter or cargo_for_year(ano))
    # group key: municipio code; aggregate candidate votes per municipio
    muni_totals: Dict[str, int] = defaultdict(int)
    cand_by_muni: Dict[str, Dict[Tuple[str,str], int]] = defaultdict(lambda: defaultdict(int))
    seq_by_key: Dict[Tuple[str,str], str] = {}
    # Fallback map: keep counts of sequences seen per candidate name (ignoring party)
    seq_counts_by_name: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    name_by_muni: Dict[str, str] = {}
    elected_names: set[str] = set()

    def is_elected(status: str) -> bool:
        s = unaccent_upper(status or '')
        # Deputados podem vir como 'ELEITO POR QP/MEDIA' etc.; também existem 'NAO ELEITO'.
        # Considera eleito quando contém ELEITO e não contém NAO ou SUPLENTE.
        return ('ELEITO' in s) and ('NAO' not in s) and ('SUPLENTE' not in s)

    for row, header in rows_iter:
        try:
            if int(resolve_field(row, header, 'ano') or 0) != ano: continue
            if int(resolve_field(row, header, 'turno') or 0) != turno: continue
        except Exception:
            continue
        suf = (resolve_field(row, header, 'sigla_unidade_federativa') or '').upper()
        if suf != uf: continue
        if unaccent_upper(resolve_field(row, header, 'cargo') or '') != cargo:
            continue
        try:
            tv = resolve_field(row, header, 'total_votos')
            votos = int(tv) if tv else 0
        except Exception:
            votos = 0
        if votos <= 0: continue
        muni = str(resolve_field(row, header, 'codigo_municipio'))
        name_by_muni[muni] = normalize_name(str(resolve_field(row, header, 'nome_municipio') or ''))
        nome = unaccent_upper(resolve_field(row, header, 'nome_urna') or '')
        partido = (resolve_field(row, header, 'partido') or '').upper()
        seq = str(resolve_field(row, header, 'numero_sequencial') or '').strip()

        muni_totals[muni] += votos
        cand_by_muni[muni][(nome, partido)] += votos
        if seq and (nome, partido) not in seq_by_key:
            seq_by_key[(nome, partido)] = seq
        if seq:
            # Track frequency per name to later pick the most common sequence for name-only fallback
            seq_counts_by_name[nome][seq] += 1

        sit = resolve_field(row, header, 'totalizacao_turno') or ''
        if is_elected(sit):
            elected_names.add(nome)

    # Load name->IBGE mapping from geodata
    name_to_ibge = load_name_to_ibge(uf)
    results = []
    for muni, cands in cand_by_muni.items():
        total = max(1, muni_totals[muni])
        ranked = sorted(cands.items(), key=lambda kv: kv[1], reverse=True)[:3]
        top3 = []
        for (nome, partido), vv in ranked:
            pct = round((vv * 100.0) / total, 2)
            seq = seq_by_key.get((nome, partido))
            # Fallback: choose most frequent sequence observed for this name across rows
            if not seq:
                counts = seq_counts_by_name.get(nome) or {}
                if counts:
                    seq = max(counts.items(), key=lambda kv: kv[1])[0]
            foto_url = None
            if seq:
                foto_url = f"/api/maps/eleicoes/uf/{uf}/photo/{seq}?ano={ano}"
            top3.append({ 'nome': nome, 'partido': partido or None, 'percentual': pct, 'votos': int(vv), 'eleito': (nome in elected_names) or None, 'foto_url': foto_url })
        ibge_id = name_to_ibge.get(name_by_muni.get(muni, ''), None) or muni
        # Fallback for known BA TSE codes that occasionally fail normalization
        if uf == 'BA':
            ba_tse_to_ibge = {
                '34118': '2905602',  # Camacã
                '30872': '2910057',  # Dias d'Ávila
                '37460': '2922250',  # Muquém do São Francisco
                '38199': '2925907',  # Quijingue
                '38695': '2928505',  # Santa Terezinha
            }
            if not (isinstance(ibge_id, str) and len(ibge_id) == 7 and ibge_id.isdigit()):
                code = ''.join(ch for ch in str(muni) if ch.isdigit())
                ibge_id = ba_tse_to_ibge.get(code, ibge_id)
        results.append({ 'id_ibge': ibge_id, 'top3': top3 })
    return results

def build_candidate_series(uf: str, ano: int, turno: int, alias: str, rows_iter, cargo_filter: str | None = None) -> List[Dict]:
    cargo = unaccent_upper(cargo_filter or cargo_for_year(ano))
    alias_norm = unaccent_upper(alias)
    muni_totals: Dict[str, int] = defaultdict(int)
    cand_votes: Dict[str, int] = defaultdict(int)
    # for ranking, accumulate all candidate votes per muni
    all_cand_by_muni: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    # track municipio name by TSE code for enrichment
    name_by_muni: Dict[str, str] = {}

    for row, header in rows_iter:
        try:
            if int(resolve_field(row, header, 'ano') or 0) != ano: continue
            if int(resolve_field(row, header, 'turno') or 0) != turno: continue
        except Exception:
            continue
        suf = (resolve_field(row, header, 'sigla_unidade_federativa') or '').upper()
        if suf != uf: continue
        if unaccent_upper(resolve_field(row, header, 'cargo') or '') != cargo:
            continue
        try:
            tv = resolve_field(row, header, 'total_votos')
            votos = int(tv) if tv else 0
        except Exception:
            votos = 0
        if votos < 0: continue
        muni = str(resolve_field(row, header, 'codigo_municipio'))
        nome = unaccent_upper(resolve_field(row, header, 'nome_urna') or '')
        # capture municipio name for later IBGE mapping
        try:
            muni_name = normalize_name(str(resolve_field(row, header, 'nome_municipio') or ''))
            if muni_name:
                name_by_muni[muni] = muni_name
        except Exception:
            pass

        all_cand_by_muni[muni][nome] += votos
        if votos > 0:
            muni_totals[muni] += votos
        if nome == alias_norm and votos > 0:
            cand_votes[muni] += votos

    # Load geodata name->IBGE id mapping to enrich series
    name_to_ibge = load_name_to_ibge(uf)

    series = []
    for muni, votos in cand_votes.items():
        total = max(1, muni_totals[muni])
        pct = round((votos * 100.0) / total, 2)
        # ranking
        ranking = 1
        for other, other_votes in sorted(all_cand_by_muni[muni].items(), key=lambda kv: kv[1], reverse=True):
            if other == alias_norm:
                break
            ranking += 1
        muni_name = name_by_muni.get(muni, None)
        ibge_id = name_to_ibge.get(muni_name, None) if muni_name else None
        series.append({ 'id': muni, 'votos': votos, 'pct': pct, 'ranking': ranking, 'municipio': muni_name, 'ibge': ibge_id })
    return series

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--uf', required=True)
    parser.add_argument('--ano', type=int, required=True)
    parser.add_argument('--turno', type=int, default=1)
    parser.add_argument('--aliases', nargs='*', default=[])
    parser.add_argument('--cargo', default='DEPUTADO ESTADUAL', help='Cargo filter (e.g., "DEPUTADO ESTADUAL", "GOVERNADOR")')
    parser.add_argument('--outputs-root', default=os.getenv('MAPS_OUTPUTS_ROOT', '.data/outputs'))
    parser.add_argument('--vz-path', default='plans/maps/eleicoes-brasil/data/output/votacao_zona.csv.gz', help='Path to merged CSV.gz (optional if --uf-csv is set)')
    parser.add_argument('--uf-csv', default=None, help='Optional path to per-UF CSV (e.g., votacao_candidato_munzona_2014_BA.csv)')
    args = parser.parse_args()

    uf = args.uf.strip().upper()
    vz_path = Path(args.vz_path)
    if not vz_path.exists():
        raise SystemExit(f"Not found: {vz_path}. Run `python plans/maps/eleicoes-brasil/tse.py votacao_zona` first.")

    outputs_root = Path(args.outputs_root).resolve()
    top3_dir = outputs_root / 'eleicoes' / 'v1' / uf
    cand_dir = top3_dir / 'candidato'
    ensure_dir(top3_dir)
    ensure_dir(cand_dir)

    # First pass: build Top3
    if args.uf_csv:
        rows_iter1 = list(read_rows_ufcsv(Path(args.uf_csv)))
    else:
        rows_iter1 = list(read_rows_merged(vz_path))
    results = build_top3(uf, args.ano, args.turno, iter(rows_iter1), cargo_filter=args.cargo)
    # Include cargo in filename to avoid collisions across cargos
    cargo_slug = ''.join(ch if ch.isalnum() else '-' for ch in unaccent_upper(args.cargo)).strip('-')
    with (top3_dir / f"{args.ano}-{args.turno}-{cargo_slug}.top3.json").open('w', encoding='utf-8') as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    # Second pass: build per-alias series
    for alias in args.aliases:
        rows_iter2 = iter(rows_iter1)  # reuse in-memory rows
        series = build_candidate_series(uf, args.ano, args.turno, alias, rows_iter2, cargo_filter=args.cargo)
        # mirror API slug rule
        slug = unaccent_upper(alias)
        slug = ''.join(ch if ch.isalnum() else '-' for ch in slug).strip('-')
        with (cand_dir / f"{slug}-{args.ano}-{args.turno}-{cargo_slug}.json").open('w', encoding='utf-8') as f:
            json.dump(series, f, ensure_ascii=False, indent=2)

    print(f"Wrote Top3 and {len(args.aliases)} candidate files for UF={uf} {args.ano}/{args.turno} ({args.cargo})")

if __name__ == '__main__':
    main()
