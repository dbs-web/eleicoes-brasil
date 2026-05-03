from urllib.parse import urljoin
from pathlib import Path
from zipfile import ZipFile
import argparse

from rows.utils import download_file, import_from_uri
from tqdm import tqdm


data_path = Path("fotos")
download_path = data_path / "download"
output_path = data_path / "output"
for path in (data_path, download_path, output_path):
    if not path.exists():
        path.mkdir(parents=True)


def should_fetch_zip(row_name: str, uf: str | None) -> bool:
    if uf:
        uf = uf.upper()
        return uf in row_name.upper()
    return True


def _extract_from_zip(zip_path: Path, year: str, uf: str | None, only_seq: list[str] | None, limit: int | None, outputs_root: Path | None = None):
    fetched = 0
    photo_path = output_path / year
    if not photo_path.exists():
        photo_path.mkdir(parents=True)
    zf = ZipFile(zip_path)
    for file_info in tqdm(zf.filelist, desc="Exporting pictures"):
        internal_name = file_info.filename
        internal_path = Path(internal_name)
        extension = internal_path.name.split(".")[-1].lower()
        base = internal_path.name.split(".")[0]
        # Match both FBA5000..._div and BA5000..._div
        cleaned = base[1:] if base.startswith('F') else base
        state = cleaned[:2]
        sequence_number = ''.join(ch for ch in cleaned[2:] if ch.isdigit())
        if uf and state.upper() != uf.upper():
            continue
        if only_seq and sequence_number not in set(only_seq):
            continue
        dest = photo_path / state.upper() / f"{sequence_number}.{extension}"
        if not dest.parent.exists():
            dest.parent.mkdir(parents=True)
        with zf.open(internal_name) as zfobj, open(dest, 'wb') as fobj:
            fobj.write(zfobj.read())
        # Optional copy into app outputs cache
        if outputs_root is not None:
            out_dir = outputs_root / 'eleicoes' / 'v1' / state.upper() / 'photos'
            out_dir.mkdir(parents=True, exist_ok=True)
            with open(out_dir / f"{sequence_number}.{extension}", 'wb') as fout:
                with open(dest, 'rb') as fin:
                    fout.write(fin.read())
        fetched += 1
        if limit and fetched >= limit:
            return


def download_photos(year: int, uf: str | None = None, only_seq: list[str] | None = None, limit: int | None = None, zip_url: str | None = None, outputs_root: str | None = None):
    year = str(year)
    outputs_root_path = Path(outputs_root).resolve() if outputs_root else None
    if zip_url:
        # Direct-state ZIP from CDN, e.g., foto_cand2014_BA_div.zip
        name = zip_url.split('/')[-1]
        filename = download_path / year / name
        if not filename.parent.exists():
            filename.parent.mkdir(parents=True)
        print(f"Downloading {zip_url}")
        download_file(zip_url, progress=True, filename=str(filename))
        print(f"Saved: {filename}")
        _extract_from_zip(filename, year, uf, only_seq, limit, outputs_root=outputs_root_path)
        return

    # Fallback to directory listing (may fail depending on host/year)
    url = f"https://agencia.tse.jus.br/estatistica/sead/eleicoes/eleicoes{year}/fotos/"
    table = import_from_uri(url)
    for row in table:
        name = getattr(row, 'name', '')
        if name == "Parent Directory":
            continue
        if not should_fetch_zip(name, uf):
            continue
        filename = download_path / year / name
        if not filename.parent.exists():
            filename.parent.mkdir(parents=True)
        print(f"Downloading {urljoin(url, name)}")
        download_file(urljoin(url, name), progress=True, filename=str(filename))
        print(f"Saved: {filename}")
        _extract_from_zip(filename, year, uf, only_seq, limit, outputs_root=outputs_root_path)
        return


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument('--year', type=int, default=2014)
    parser.add_argument('--uf', default=None)
    parser.add_argument('--seq', nargs='*', default=None)
    parser.add_argument('--limit', type=int, default=None)
    parser.add_argument('--zip-url', default=None, help='Direct ZIP URL from CDN (foto_candYYYY_UF_div.zip)')
    parser.add_argument('--outputs-root', default=None, help='If set, also copy into <outputs-root>/eleicoes/v1/<UF>/photos')
    args = parser.parse_args()
    download_photos(args.year, args.uf, args.seq, args.limit, zip_url=args.zip_url, outputs_root=args.outputs_root)
