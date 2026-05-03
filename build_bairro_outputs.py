#!/usr/bin/env python3
"""
Build bairro-level candidate vote outputs for TSE datasets.

Current default scope is DF / 2022 / turno 1.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import unicodedata
import urllib.request
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple


VOTACAO_SECAO_2022_DF_URL = (
    "https://cdn.tse.jus.br/estatistica/sead/odsele/votacao_secao/"
    "votacao_secao_2022_DF.zip"
)
ELEITORADO_LOCAL_2022_URL = (
    "https://cdn.tse.jus.br/estatistica/sead/odsele/eleitorado_locais_votacao/"
    "eleitorado_local_votacao_2022.zip"
)

DEFAULT_CARGOS = ("DEPUTADO FEDERAL", "DEPUTADO DISTRITAL")


def normalize_text(value: str) -> str:
    value = value or ""
    value = unicodedata.normalize("NFD", value)
    value = "".join(ch for ch in value if unicodedata.category(ch) != "Mn")
    value = value.upper()
    return " ".join(value.split())


def normalize_bairro(value: str) -> str:
    out = normalize_text(value)
    return out if out else "SEM_BAIRRO"


def maybe_int(value: str, default: int = 0) -> int:
    if value is None:
        return default
    txt = str(value).strip()
    if not txt:
        return default
    try:
        return int(txt)
    except Exception:
        return default


def maybe_float(value: str) -> Optional[float]:
    if value is None:
        return None
    txt = str(value).strip()
    if not txt:
        return None
    txt = txt.replace(",", ".")
    try:
        return float(txt)
    except Exception:
        return None


def slugify(value: str) -> str:
    txt = normalize_text(value)
    out = []
    for ch in txt:
        if ch.isalnum():
            out.append(ch)
        else:
            out.append("-")
    slug = "".join(out)
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug.strip("-")


def trim(value: str) -> str:
    return (value or "").strip()


def key_tuple(*parts: str) -> Tuple[str, ...]:
    return tuple(trim(p) for p in parts)


def is_positive_numeric_sq(value: str) -> bool:
    txt = trim(value)
    if not txt.isdigit():
        return False
    return int(txt) > 0


def download_if_missing(url: str, target_path: Path) -> Path:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if target_path.exists() and target_path.stat().st_size > 0:
        return target_path
    with urllib.request.urlopen(url, timeout=180) as resp:
        data = resp.read()
    target_path.write_bytes(data)
    return target_path


def open_zip_csv_reader(zip_path: Path, encoding: str = "iso-8859-1"):
    zf = zipfile.ZipFile(zip_path)
    csv_entries = [n for n in zf.namelist() if n.lower().endswith(".csv")]
    if not csv_entries:
        zf.close()
        raise RuntimeError(f"No CSV entry inside zip: {zip_path}")
    entry = csv_entries[0]
    stream = zf.open(entry)
    wrapper = io.TextIOWrapper(stream, encoding=encoding, newline="")
    reader = csv.DictReader(wrapper, delimiter=";")
    return zf, wrapper, reader, entry


@dataclass
class LookupInfo:
    bairro: str
    bairro_norm: str
    lat: Optional[float]
    lon: Optional[float]


@dataclass
class AggRow:
    uf: str
    ano: int
    turno: int
    cargo: str
    codigo_municipio: str
    nome_municipio: str
    bairro: str
    bairro_norm: str
    sq_candidato: str
    nr_votavel: str
    nm_votavel: str
    nm_urna: str = ""
    votos: int = 0
    # Optional provenance if a row is unique on these dimensions.
    numero_zona: str = ""
    numero_secao: str = ""
    numero_local_votacao: str = ""
    _zona_multi: bool = False
    _secao_multi: bool = False
    _local_multi: bool = False

    def touch_provenance(self, zona: str, secao: str, local: str) -> None:
        if not self.numero_zona:
            self.numero_zona = zona
        elif self.numero_zona != zona:
            self._zona_multi = True
        if not self.numero_secao:
            self.numero_secao = secao
        elif self.numero_secao != secao:
            self._secao_multi = True
        if not self.numero_local_votacao:
            self.numero_local_votacao = local
        elif self.numero_local_votacao != local:
            self._local_multi = True

    def finalize_provenance(self) -> None:
        if self._zona_multi:
            self.numero_zona = ""
        if self._secao_multi:
            self.numero_secao = ""
        if self._local_multi:
            self.numero_local_votacao = ""


def build_lookup(
    eleitorado_zip: Path,
    uf: str,
    ano: int,
    turno: int,
) -> Tuple[Dict[Tuple[str, ...], LookupInfo], dict]:
    stats = {
        "eleitorado_rows_total": 0,
        "eleitorado_rows_filtered_scope": 0,
        "eleitorado_lookup_keys": 0,
    }
    lookup: Dict[Tuple[str, ...], LookupInfo] = {}

    zf, wrapper, reader, _ = open_zip_csv_reader(eleitorado_zip)
    try:
        for row in reader:
            stats["eleitorado_rows_total"] += 1
            if trim(row.get("SG_UF", "")).upper() != uf:
                continue
            if maybe_int(row.get("AA_ELEICAO", "")) != ano:
                continue
            if maybe_int(row.get("NR_TURNO", "")) != turno:
                continue
            stats["eleitorado_rows_filtered_scope"] += 1

            key = key_tuple(
                row.get("SG_UF", ""),
                row.get("CD_MUNICIPIO", ""),
                row.get("NR_ZONA", ""),
                row.get("NR_SECAO", ""),
                row.get("NR_LOCAL_VOTACAO", ""),
            )
            bairro = trim(row.get("NM_BAIRRO", ""))
            bairro_norm = normalize_bairro(bairro)
            lat = maybe_float(row.get("NR_LATITUDE", ""))
            lon = maybe_float(row.get("NR_LONGITUDE", ""))

            current = lookup.get(key)
            if current is None:
                lookup[key] = LookupInfo(
                    bairro=bairro if bairro else "SEM_BAIRRO",
                    bairro_norm=bairro_norm,
                    lat=lat,
                    lon=lon,
                )
            else:
                if current.bairro == "SEM_BAIRRO" and bairro:
                    current.bairro = bairro
                    current.bairro_norm = bairro_norm
                if current.lat is None and lat is not None:
                    current.lat = lat
                if current.lon is None and lon is not None:
                    current.lon = lon
    finally:
        wrapper.close()
        zf.close()

    stats["eleitorado_lookup_keys"] = len(lookup)
    return lookup, stats


def ensure_finite(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    if not math.isfinite(value):
        return None
    return value


def process_votes(
    votacao_zip: Path,
    lookup: Dict[Tuple[str, ...], LookupInfo],
    uf: str,
    ano: int,
    turno: int,
    cargos: Iterable[str],
    sq_to_urna: Optional[Dict[Tuple[str, str], str]] = None,
    urna_filters: Optional[Iterable[str]] = None,
):
    cargo_map = {normalize_text(c): c for c in cargos}
    urna_norm_filter = {normalize_text(u) for u in (urna_filters or []) if normalize_text(u)}
    sq_to_urna = sq_to_urna or {}

    stage = {
        "vote_rows_total": 0,
        "vote_rows_filtered_scope": 0,
        "vote_rows_filtered_cargo": 0,
        "vote_rows_candidate_only": 0,
        "vote_rows_candidate_only_positive_votes": 0,
        "vote_rows_after_urna_filter": 0,
        "vote_rows_join_matched": 0,
        "vote_rows_join_unmatched": 0,
        "vote_rows_missing_bairro": 0,
    }

    votes_source_sum_by_cargo: Dict[str, int] = defaultdict(int)
    agg: Dict[Tuple[str, ...], AggRow] = {}
    bairro_coord_acc = defaultdict(lambda: {"lat_sum": 0.0, "lon_sum": 0.0, "count": 0, "bairro": "SEM_BAIRRO"})

    zf, wrapper, reader, _ = open_zip_csv_reader(votacao_zip)
    try:
        for row in reader:
            stage["vote_rows_total"] += 1
            if trim(row.get("SG_UF", "")).upper() != uf:
                continue
            if maybe_int(row.get("ANO_ELEICAO", "")) != ano:
                continue
            if maybe_int(row.get("NR_TURNO", "")) != turno:
                continue
            stage["vote_rows_filtered_scope"] += 1

            cargo_norm = normalize_text(row.get("DS_CARGO", ""))
            if cargo_norm not in cargo_map:
                continue
            cargo = cargo_map[cargo_norm]
            stage["vote_rows_filtered_cargo"] += 1

            sq = trim(row.get("SQ_CANDIDATO", ""))
            if not is_positive_numeric_sq(sq):
                continue
            stage["vote_rows_candidate_only"] += 1

            nm_votavel = trim(row.get("NM_VOTAVEL", ""))
            nm_urna = trim(sq_to_urna.get((cargo_norm, sq), ""))
            if urna_norm_filter:
                candidates = {normalize_text(nm_votavel)}
                if nm_urna:
                    candidates.add(normalize_text(nm_urna))
                if not candidates.intersection(urna_norm_filter):
                    continue
            stage["vote_rows_after_urna_filter"] += 1

            votos = maybe_int(row.get("QT_VOTOS", ""), 0)
            if votos <= 0:
                continue
            stage["vote_rows_candidate_only_positive_votes"] += 1
            votes_source_sum_by_cargo[cargo] += votos

            join_key = key_tuple(
                row.get("SG_UF", ""),
                row.get("CD_MUNICIPIO", ""),
                row.get("NR_ZONA", ""),
                row.get("NR_SECAO", ""),
                row.get("NR_LOCAL_VOTACAO", ""),
            )
            info = lookup.get(join_key)
            if info is None:
                stage["vote_rows_join_unmatched"] += 1
                bairro = "SEM_BAIRRO"
                bairro_norm = "SEM_BAIRRO"
                lat = None
                lon = None
            else:
                stage["vote_rows_join_matched"] += 1
                bairro = info.bairro if info.bairro else "SEM_BAIRRO"
                bairro_norm = info.bairro_norm if info.bairro_norm else "SEM_BAIRRO"
                lat = ensure_finite(info.lat)
                lon = ensure_finite(info.lon)
                if bairro == "SEM_BAIRRO":
                    stage["vote_rows_missing_bairro"] += 1

            cod_mun = trim(row.get("CD_MUNICIPIO", ""))
            nm_mun = trim(row.get("NM_MUNICIPIO", ""))
            nr_votavel = trim(row.get("NR_VOTAVEL", ""))
            zona = trim(row.get("NR_ZONA", ""))
            secao = trim(row.get("NR_SECAO", ""))
            local = trim(row.get("NR_LOCAL_VOTACAO", ""))

            agg_key = (
                cargo,
                cod_mun,
                nm_mun,
                bairro_norm,
                sq,
                nr_votavel,
                nm_votavel,
            )
            if agg_key not in agg:
                agg[agg_key] = AggRow(
                    uf=uf,
                    ano=ano,
                    turno=turno,
                    cargo=cargo,
                    codigo_municipio=cod_mun,
                    nome_municipio=nm_mun,
                    bairro=bairro,
                    bairro_norm=bairro_norm,
                    sq_candidato=sq,
                    nr_votavel=nr_votavel,
                    nm_votavel=nm_votavel,
                    nm_urna=nm_urna,
                    votos=0,
                )
            row_out = agg[agg_key]
            if row_out.bairro == "SEM_BAIRRO" and bairro != "SEM_BAIRRO":
                row_out.bairro = bairro
            if not row_out.nm_urna and nm_urna:
                row_out.nm_urna = nm_urna
            row_out.votos += votos
            row_out.touch_provenance(zona, secao, local)

            if lat is not None and lon is not None:
                acc = bairro_coord_acc[bairro_norm]
                acc["lat_sum"] += lat
                acc["lon_sum"] += lon
                acc["count"] += 1
                if acc["bairro"] == "SEM_BAIRRO" and bairro != "SEM_BAIRRO":
                    acc["bairro"] = bairro
    finally:
        wrapper.close()
        zf.close()

    return agg, stage, votes_source_sum_by_cargo, bairro_coord_acc


def load_sq_to_urna_map(
    munzona_csv: Path,
    uf: str,
    ano: int,
    turno: int,
    cargos: Iterable[str],
):
    cargo_norm_set = {normalize_text(c) for c in cargos}
    stats = {
        "munzona_rows_total": 0,
        "munzona_rows_filtered_scope": 0,
        "munzona_rows_filtered_cargo": 0,
        "munzona_rows_candidate_only": 0,
        "munzona_sq_to_urna_entries": 0,
        "munzona_file_found": munzona_csv.exists(),
    }
    if not munzona_csv.exists():
        return {}, stats

    counts: Dict[Tuple[str, str], Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    with munzona_csv.open("r", encoding="latin-1", newline="") as f:
        reader = csv.DictReader(f, delimiter=";")
        for row in reader:
            stats["munzona_rows_total"] += 1
            if trim(row.get("SG_UF", "")).upper() != uf:
                continue
            if maybe_int(row.get("ANO_ELEICAO", "")) != ano:
                continue
            if maybe_int(row.get("NR_TURNO", "")) != turno:
                continue
            stats["munzona_rows_filtered_scope"] += 1

            cargo_norm = normalize_text(row.get("DS_CARGO", ""))
            if cargo_norm not in cargo_norm_set:
                continue
            stats["munzona_rows_filtered_cargo"] += 1

            sq = trim(row.get("SQ_CANDIDATO", ""))
            if not is_positive_numeric_sq(sq):
                continue
            stats["munzona_rows_candidate_only"] += 1

            nm_urna = trim(row.get("NM_URNA_CANDIDATO", ""))
            if not nm_urna:
                continue
            counts[(cargo_norm, sq)][nm_urna] += 1

    mapping: Dict[Tuple[str, str], str] = {}
    for key, name_counts in counts.items():
        # Deterministic winner: highest frequency, then lexical order.
        best_name = sorted(name_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        mapping[key] = best_name
    stats["munzona_sq_to_urna_entries"] = len(mapping)
    return mapping, stats


def dense_rank(values: List[int]) -> List[int]:
    out = []
    last = None
    rank = 0
    for v in values:
        if last is None or v != last:
            rank += 1
            last = v
        out.append(rank)
    return out


def write_outputs(
    agg: Dict[Tuple[str, ...], AggRow],
    bairro_coord_acc,
    votes_source_sum_by_cargo: Dict[str, int],
    output_dir: Path,
    uf: str,
    ano: int,
    turno: int,
):
    output_dir.mkdir(parents=True, exist_ok=True)
    by_cargo_bairro: Dict[Tuple[str, str], List[AggRow]] = defaultdict(list)
    for row in agg.values():
        row.finalize_provenance()
        by_cargo_bairro[(row.cargo, row.bairro_norm)].append(row)

    csv_paths = {}
    json_paths = {}
    per_cargo_output_sum = defaultdict(int)
    pct_bounds_ok = True
    ranking_ok = True

    for cargo in sorted({r.cargo for r in agg.values()}):
        cargo_slug = slugify(cargo)
        csv_path = output_dir / f"{ano}-{turno}-{cargo_slug}.bairro-candidato.csv"
        json_path = output_dir / f"{ano}-{turno}-{cargo_slug}.bairro-top3.json"
        csv_paths[cargo] = str(csv_path)
        json_paths[cargo] = str(json_path)

        rows_for_csv = []
        top3_payload = []

        bairros = sorted([b for (c, b) in by_cargo_bairro.keys() if c == cargo])
        for bairro_norm in bairros:
            entries = by_cargo_bairro[(cargo, bairro_norm)]
            entries_sorted = sorted(
                entries,
                key=lambda x: (-x.votos, x.nm_votavel, x.sq_candidato),
            )
            votes_list = [e.votos for e in entries_sorted]
            ranks = dense_rank(votes_list)
            total_bairro = sum(votes_list)

            prev_votes = None
            for idx, entry in enumerate(entries_sorted):
                if prev_votes is not None and entry.votos > prev_votes:
                    ranking_ok = False
                prev_votes = entry.votos

                if total_bairro <= 0:
                    pct = 0.0
                else:
                    pct = round((entry.votos * 100.0) / total_bairro, 6)
                if pct < -1e-9 or pct > 100.0 + 1e-9:
                    pct_bounds_ok = False

                coord = bairro_coord_acc.get(
                    bairro_norm, {"lat_sum": 0.0, "lon_sum": 0.0, "count": 0, "bairro": entry.bairro}
                )
                if coord["count"] > 0:
                    lat = round(coord["lat_sum"] / coord["count"], 7)
                    lon = round(coord["lon_sum"] / coord["count"], 7)
                else:
                    lat = ""
                    lon = ""

                rows_for_csv.append(
                    {
                        "uf": entry.uf,
                        "ano": entry.ano,
                        "turno": entry.turno,
                        "cargo": entry.cargo,
                        "codigo_municipio": entry.codigo_municipio,
                        "nome_municipio": entry.nome_municipio,
                        "numero_zona": entry.numero_zona,
                        "numero_secao": entry.numero_secao,
                        "numero_local_votacao": entry.numero_local_votacao,
                        "bairro": entry.bairro,
                        "bairro_norm": entry.bairro_norm,
                        "latitude": lat,
                        "longitude": lon,
                        "sq_candidato": entry.sq_candidato,
                        "nr_votavel": entry.nr_votavel,
                        "nm_votavel": entry.nm_votavel,
                        "votos": entry.votos,
                        "total_votos_candidatos_bairro": total_bairro,
                        "pct_bairro": pct,
                        "ranking_bairro": ranks[idx],
                    }
                )
                per_cargo_output_sum[cargo] += entry.votos

            top3 = []
            for idx, entry in enumerate(entries_sorted[:3]):
                pct_top = 0.0 if total_bairro <= 0 else round((entry.votos * 100.0) / total_bairro, 6)
                top3.append(
                    {
                        "sq_candidato": entry.sq_candidato,
                        "nr_votavel": entry.nr_votavel,
                        "nm_votavel": entry.nm_votavel,
                        "votos": entry.votos,
                        "percentual": pct_top,
                    }
                )
            top3_payload.append(
                {
                    "bairro": entries_sorted[0].bairro if entries_sorted else "SEM_BAIRRO",
                    "bairro_norm": bairro_norm,
                    "top3": top3,
                }
            )

        rows_for_csv = sorted(
            rows_for_csv,
            key=lambda r: (r["bairro_norm"], int(r["ranking_bairro"]), -int(r["votos"]), r["nm_votavel"], r["sq_candidato"]),
        )
        top3_payload = sorted(top3_payload, key=lambda r: r["bairro_norm"])

        with csv_path.open("w", encoding="utf-8", newline="") as f:
            fieldnames = [
                "uf",
                "ano",
                "turno",
                "cargo",
                "codigo_municipio",
                "nome_municipio",
                "numero_zona",
                "numero_secao",
                "numero_local_votacao",
                "bairro",
                "bairro_norm",
                "latitude",
                "longitude",
                "sq_candidato",
                "nr_votavel",
                "nm_votavel",
                "votos",
                "total_votos_candidatos_bairro",
                "pct_bairro",
                "ranking_bairro",
            ]
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows_for_csv)

        with json_path.open("w", encoding="utf-8") as f:
            json.dump(top3_payload, f, ensure_ascii=False, indent=2)

    conservation = {}
    conservation_all_ok = True
    for cargo in sorted(set(list(votes_source_sum_by_cargo.keys()) + list(per_cargo_output_sum.keys()))):
        src = int(votes_source_sum_by_cargo.get(cargo, 0))
        out = int(per_cargo_output_sum.get(cargo, 0))
        delta = out - src
        ok = delta == 0
        if not ok:
            conservation_all_ok = False
        conservation[cargo] = {
            "source_filtered_candidate_votes": src,
            "output_votes": out,
            "delta": delta,
            "ok": ok,
        }

    return {
        "csv_paths": csv_paths,
        "json_paths": json_paths,
        "conservation": conservation,
        "checks": {
            "conservation_all_cargos": conservation_all_ok,
            "pct_bounds_ok": pct_bounds_ok,
            "ranking_ok": ranking_ok,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--uf", default="DF")
    parser.add_argument("--ano", type=int, default=2022)
    parser.add_argument("--turno", type=int, default=1)
    parser.add_argument("--cargos", nargs="+", default=list(DEFAULT_CARGOS))
    parser.add_argument(
        "--urna",
        nargs="*",
        default=None,
        help="Optional candidate filters by NM_VOTAVEL or NM_URNA_CANDIDATO.",
    )
    parser.add_argument(
        "--munzona-csv",
        default=None,
        help="Optional path to votacao_candidato_munzona UF CSV for SQ->nome_urna mapping.",
    )
    parser.add_argument("--outputs-root", default=".data/outputs")
    parser.add_argument("--cache-dir", default="plans/maps/eleicoes-brasil/data/download")
    parser.add_argument("--votacao-secao-url", default=VOTACAO_SECAO_2022_DF_URL)
    parser.add_argument("--eleitorado-local-url", default=ELEITORADO_LOCAL_2022_URL)
    args = parser.parse_args()

    uf = normalize_text(args.uf)
    ano = int(args.ano)
    turno = int(args.turno)

    cache_dir = Path(args.cache_dir)
    votacao_zip = cache_dir / "votacao_secao" / str(ano) / f"votacao_secao_{ano}_{uf}.zip"
    eleitorado_zip = cache_dir / "eleitorado_local_votacao" / str(ano) / f"eleitorado_local_votacao_{ano}.zip"
    default_munzona_csv = (
        cache_dir
        / "votacao_candidato_munzona"
        / str(ano)
        / f"votacao_candidato_munzona_{ano}_{uf}.csv"
    )
    munzona_csv = Path(args.munzona_csv) if args.munzona_csv else default_munzona_csv

    download_if_missing(args.votacao_secao_url, votacao_zip)
    download_if_missing(args.eleitorado_local_url, eleitorado_zip)

    lookup, lookup_stats = build_lookup(eleitorado_zip, uf=uf, ano=ano, turno=turno)
    sq_to_urna, munzona_stats = load_sq_to_urna_map(
        munzona_csv=munzona_csv,
        uf=uf,
        ano=ano,
        turno=turno,
        cargos=args.cargos,
    )
    agg, vote_stage, votes_source_sum_by_cargo, bairro_coord_acc = process_votes(
        votacao_zip=votacao_zip,
        lookup=lookup,
        uf=uf,
        ano=ano,
        turno=turno,
        cargos=args.cargos,
        sq_to_urna=sq_to_urna,
        urna_filters=args.urna,
    )

    output_dir = Path(args.outputs_root) / "eleicoes" / "v1" / uf / "bairro"
    output_stats = write_outputs(
        agg=agg,
        bairro_coord_acc=bairro_coord_acc,
        votes_source_sum_by_cargo=votes_source_sum_by_cargo,
        output_dir=output_dir,
        uf=uf,
        ano=ano,
        turno=turno,
    )

    candidate_base = vote_stage["vote_rows_candidate_only_positive_votes"]
    coverage = (
        (vote_stage["vote_rows_join_matched"] / candidate_base) if candidate_base else 0.0
    )

    qa = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "scope": {
            "uf": uf,
            "ano": ano,
            "turno": turno,
            "cargos": args.cargos,
            "urna_filter": args.urna or [],
        },
        "sources": {
            "votacao_secao_url": args.votacao_secao_url,
            "eleitorado_local_url": args.eleitorado_local_url,
            "votacao_secao_zip": str(votacao_zip.resolve()),
            "eleitorado_local_zip": str(eleitorado_zip.resolve()),
            "munzona_csv": str(munzona_csv.resolve()) if munzona_csv.exists() else str(munzona_csv),
        },
        "row_counts": {**lookup_stats, **munzona_stats, **vote_stage},
        "join": {
            "matched_rows": vote_stage["vote_rows_join_matched"],
            "unmatched_rows": vote_stage["vote_rows_join_unmatched"],
            "coverage_ratio": round(coverage, 8),
        },
        "missing_bairro_count": vote_stage["vote_rows_missing_bairro"] + vote_stage["vote_rows_join_unmatched"],
        "outputs": {
            "csv_paths": output_stats["csv_paths"],
            "json_paths": output_stats["json_paths"],
        },
        "vote_conservation_by_cargo": output_stats["conservation"],
        "checks": {
            "join_coverage_gte_99_9": coverage >= 0.999,
            **output_stats["checks"],
            "deterministic_sorting_enabled": True,
        },
    }

    qa_path = output_dir / f"{ano}-{turno}.bairro-qa.json"
    with qa_path.open("w", encoding="utf-8") as f:
        json.dump(qa, f, ensure_ascii=False, indent=2)

    print(f"Wrote QA: {qa_path}")
    for cargo, path in output_stats["csv_paths"].items():
        print(f"Wrote CSV [{cargo}]: {path}")
    for cargo, path in output_stats["json_paths"].items():
        print(f"Wrote Top3 JSON [{cargo}]: {path}")


if __name__ == "__main__":
    main()
