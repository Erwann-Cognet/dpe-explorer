"""Download the ADEME "DPE Logements existants" dataset into local Parquet chunks.

The open-data API has no bulk file for this dataset, so we page through `/lines` with its cursor
(`Link: rel=next`), 10 000 rows at a time, keeping only the columns we use. The run is resumable:
every page is written to `data/raw/part-NNNNN.parquet` and the next-page URL is saved in
`data/raw/_state.json`, so an interrupted download restarts where it stopped.

    python -m dpe.extract                 # full dataset, ~16 M rows, about 1.5 h
    python -m dpe.extract --max-pages 3   # quick sample
"""

import argparse
import io
import json
import time
from pathlib import Path

import pandas as pd
import requests
import truststore

# Use the operating system's certificate store (certifi lacks the intermediate CA on some machines).
truststore.inject_into_ssl()

DATASET_URL = "https://data.ademe.fr/data-fair/api/v1/datasets/meg-83tjwtg8dyz4vv7h1dqe"
RAW_DIR = Path(__file__).resolve().parents[1] / "data" / "raw"
PAGE_SIZE = 10_000

COLUMNS = {
    # API field                      -> pandas dtype
    "numero_dpe": "string",
    "date_etablissement_dpe": "string",
    "etiquette_dpe": "string",
    "etiquette_ges": "string",
    "type_batiment": "string",
    "annee_construction": "Int16",
    "periode_construction": "string",
    "surface_habitable_logement": "float32",
    "code_insee_ban": "string",
    "code_departement_ban": "string",
    "code_region_ban": "string",
    "zone_climatique": "string",
    "classe_altitude": "string",
    "type_energie_principale_chauffage": "string",
    "type_installation_chauffage": "string",
    "conso_5_usages_par_m2_ep": "float32",
    "emission_ges_5_usages_par_m2": "float32",
    "qualite_isolation_enveloppe": "string",
    "qualite_isolation_murs": "string",
    "qualite_isolation_menuiseries": "string",
}


def first_page_url():
    req = requests.Request("GET", f"{DATASET_URL}/lines", params={"size": PAGE_SIZE, "select": ",".join(COLUMNS), "format": "csv"})
    return req.prepare().url


def parse_page(text):
    """CSV page -> DataFrame with our column names and dtypes.

    The API's CSV header is not always the field key (e.g. "emission_ges_5_usages par_m2"), but columns come
    in the order of `select`, so the header is replaced rather than trusted.
    """
    df = pd.read_csv(io.StringIO(text.lstrip("﻿")), header=0, names=list(COLUMNS), dtype=str, keep_default_na=False, na_values=[""])
    for col, dtype in COLUMNS.items():
        if dtype != "string":
            df[col] = pd.to_numeric(df[col], errors="coerce").astype(dtype)
        else:
            df[col] = df[col].astype("string")
    return df


def get(session, url, retries=5):
    for attempt in range(retries):
        try:
            resp = session.get(url, timeout=120)
            if resp.status_code == 429 or resp.status_code >= 500:
                raise requests.HTTPError(f"HTTP {resp.status_code}")
            resp.raise_for_status()
            return resp
        except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as exc:
            wait = 2**attempt * 5
            print(f"  {exc}; retrying in {wait}s", flush=True)
            time.sleep(wait)
    raise RuntimeError(f"giving up on {url}")


def run(raw_dir=RAW_DIR, max_pages=None):
    raw_dir.mkdir(parents=True, exist_ok=True)
    state_path = raw_dir / "_state.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {"next": first_page_url(), "page": 0, "rows": 0}
    session = requests.Session()
    session.headers["User-Agent"] = "dpe-explorer (open-source data pipeline)"
    pages = 0
    while state["next"] and (max_pages is None or pages < max_pages):
        t0 = time.time()
        resp = get(session, state["next"])
        df = parse_page(resp.text)
        df.to_parquet(raw_dir / f"part-{state['page']:05d}.parquet", index=False)
        state = {"next": resp.links.get("next", {}).get("url"), "page": state["page"] + 1, "rows": state["rows"] + len(df)}
        state_path.write_text(json.dumps(state))
        pages += 1
        print(f"page {state['page']:>5}  rows {state['rows']:>10,}  ({time.time() - t0:.1f}s)", flush=True)
        if len(df) == 0:
            state["next"] = None
    print("done" if not state["next"] else "stopped (resumable)")
    return state


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-pages", type=int)
    run(max_pages=parser.parse_args().max_pages)
