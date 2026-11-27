# DPE Explorer

**Live app: [dpe-explorer.streamlit.app](https://dpe-explorer.streamlit.app/)** (it may take ~30 s to wake up)

[![DPE Explorer](docs/screenshot.png)](https://dpe-explorer.streamlit.app/)

An interactive dashboard of the energy performance of French housing, built on **all 16.1 million energy
performance diagnostics (DPE)** published by ADEME since July 2021.

The app answers questions like *how many "passoires thermiques" (F and G labels) are there in a département*,
*how much does the construction period matter*, or *how does the heating energy change the label*, with filters
on département, housing type, construction period and heating energy.

> This started as a first-year project at École des Ponts (2025) with Camille Vienot, Noé Hagelauer and Lucas
> Ribel, supervised by Lionel du Peloux. The original Streamlit app called the ADEME API live on every
> interaction: it only ran locally and was slow. This repository is a rewrite from scratch, built
> around an offline data pipeline so that the app is instant and can be hosted for free.

## Architecture

```
ADEME data-fair API ──extract──▶ 1,611 Parquet pages ──clean (DuckDB)──▶ table dpe ──GROUP BY──▶ cube.parquet ──▶ Streamlit
   16.1 M rows × 230 cols        20 columns, 467 MB      16.1 M rows                   1.3 M cells, 20 MB
```

- **`dpe/extract.py`** pages through the API with its cursor (10,000 rows per request, `Link: rel=next`) and keeps
  20 of the 230 columns. Each page is written to its own Parquet file and the cursor is saved after every page,
  so an interrupted download resumes where it stopped. Retries with back-off on rate limits and server errors.
  The full download takes about 1 h 40.
- **`dpe/transform.py`** cleans the data with DuckDB (about 25 s for 16 M rows) and builds an aggregated **cube**:
  one row per combination of département × housing type × construction period × surface band × heating energy ×
  insulation × year of the DPE × label, holding counts and sums (consumption, emissions, surface). Means are
  recomputed from sums, so any filter combination gives exact results.
- **`dpe/cube.py`** holds the queries the app runs. They are plain SQL `GROUP BY`s over the cube, and filter values
  are passed as parameters. Dimension names are checked against a whitelist, since they are interpolated into SQL.
- **`streamlit_app.py`** is the dashboard (in French). It never touches the raw data: the committed 20 MB cube is
  all it needs.

## Data cleaning

| rule | effect |
|---|---|
| keep only labels A–G and housing types *maison / appartement / immeuble* | no row removed in the current extract |
| deduplicate on the DPE number, keeping the most recent | no duplicate in the current extract |
| surface outside 8–1,000 m² → missing | 2.7 % of surfaces (e.g. a 12,000 m² flat) |
| primary energy consumption outside 0–1,500 kWh/m²/year → missing | < 0.1 % |
| 15 raw heating-energy values → 7 families | e.g. *Bois – Bûches*, *Bois – Granulés* → *Bois* |
| **département fallback** (below) | missing départements: 3.6 % → 0.04 % |

**Département fallback.** 3.6 % of the DPE have no geocoded address, hence no département. But characters 3–4 of
the DPE number encode the département where it was filed, and they agree with the address département in 99.5 % of
the rows where both exist. They are used as a fallback, except for Corsica (`20`, which does not distinguish 2A and
2B) and overseas départements (three digits).

## What the data shows

Over 16.1 M DPE (July 2021 – November 2026): **9.8 % F or G**, 6.6 % A or B, mean primary energy consumption
202 kWh/m²/year.

- **Construction period is the strongest factor.** 20.6 % of pre-1948 dwellings are F or G, 0.8 % of those built in
  1989–2000 and almost none after 2006. Mean consumption falls from 260 to 92 kWh/m²/year between the oldest and
  the newest buildings: each thermal regulation (RT 1974, RT 2000, RT 2005, RT 2012, RE 2020) shows up.
- **Heating energy**: half of the oil-heated dwellings (49.9 %) are F or G, against 9.1 % for electricity, 7.7 % for
  gas and 2.6 % for district heating.
- **Small surfaces are penalised**: 13.1 % F or G for flats under 30 m², against 3.8 % for 70–100 m² flats. This is
  partly an artefact of the method (hot water and walls divided by few m²), which is why the thresholds for
  dwellings under 40 m² were changed in July 2024.
- **Geography**: from 2.6 % F or G in Hérault to 32.7 % in Creuse; Paris is at 17.5 %.
- **The share of F and G falls with the year of the DPE**, from 16.9 % in 2021 to 7.7 % in 2024. This is not only
  renovation: the 2024 small-surface correction and the fact that owners of passoires, which can no longer be put
  up for rent, have them re-diagnosed both play a part. A DPE is a diagnosis, not a dwelling: a dwelling
  diagnosed twice counts twice.

## Run it

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run streamlit_app.py
```

To rebuild the cube from the source (about 1 h 40 of download, 470 MB on disk):

```bash
pip install -e .
python -m dpe.extract      # resumable; --max-pages N for a quick sample
python -m dpe.transform
```

Tests run on a small synthetic extract, without network access: `pip install -e . pytest && pytest`.

## Data and licence

Source: ADEME, [DPE Logements existants (depuis juillet 2021)](https://data.ademe.fr/datasets/dpe03existant),
Licence Ouverte 2.0. Département boundaries: [france-geojson](https://github.com/gregoiredavid/france-geojson)
(from IGN Admin Express, Licence Ouverte).
