# Elections Outputs Contract (TSE → App)

This document defines the file outputs the Next.js app expects for the elections data endpoints. Files are read locally by the API routes and returned with Cache-Control and ETag.

Root (dev): `.data/outputs/eleicoes/v1/<UF>/...`

## 1) Top 3 per Município

- Path: `.data/outputs/eleicoes/v1/<UF>/<ANO>-<TURNO>.top3.json`
- Content (JSON array):

```
[
  {
    "id_ibge": "2902708",
    "top3": [
      { "nome": "Fulana", "partido": "ABC", "percentual": 45.3, "eleito": true },
      { "nome": "Beltrano", "partido": "DEF", "percentual": 40.1 },
      { "nome": "Ciclana", "partido": "GHI", "percentual": 8.7 }
    ]
  },
  { "id_ibge": "2927408", "top3": [ ... ] }
]
```

Notes:
- `percentual`: number (percentage, 0–100). Sum can be <= 100 considering others.
- `eleito`: optional boolean; present when a candidate was elected for that municipality/office.

## 2) Candidate results (by alias)

- Path: `.data/outputs/eleicoes/v1/<UF>/candidato/<SLUG>-<ANO>-<TURNO>.json`
- Content (JSON array):

```
[
  { "id": "2902708", "votos": 1234, "pct": 12.3, "ranking": 3 },
  { "id": "2927408", "votos": 987,  "pct": 10.2, "ranking": 4 }
]
```

Notes:
- `<SLUG>` is a normalized version of the `urna` query param: uppercase, diacritics removed, non-alphanumerics → `-`.
- `ranking` can be `null` when not known.

## API routes reading these files

- `GET /api/maps/eleicoes/uf/:uf/top3?ano=YYYY&turno=1`
  - Reads: `.data/outputs/eleicoes/v1/:UF/:ano-:turno.top3.json`
  - Responds: `{ ok, data: { uf, ano, turno, results, source } }`

- `GET /api/maps/eleicoes/uf/:uf/candidato?urna=NAME&ano=YYYY&turno=1`
  - Reads: `.data/outputs/eleicoes/v1/:UF/candidato/<slug>-:ano-:turno.json`
  - Responds: `{ ok, data: { uf, ano, turno, urna, series, source } }`

## Development helpers

Use `write_outputs.py` to scaffold example files during development without network access.

