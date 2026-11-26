"""Clean the raw DPE pages and build the small aggregated table the app runs on.

    raw Parquet pages (16 M rows, ~1 GB)  --clean-->  data/dpe.duckdb : table `dpe`
                                          --group by-->  app/data/cube.parquet  (a few MB, committed)

The app never touches the raw data: every chart is a GROUP BY over the cube, which is why it is fast and
can be deployed for free.

    python -m dpe.transform
"""

from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
RAW_GLOB = ROOT / "data" / "raw" / "part-*.parquet"
DB_PATH = ROOT / "data" / "dpe.duckdb"
CUBE_PATH = ROOT / "app" / "data" / "cube.parquet"

LABELS = ["A", "B", "C", "D", "E", "F", "G"]
PERIODS = ["avant 1948", "1948-1974", "1975-1977", "1978-1982", "1983-1988", "1989-2000", "2001-2005", "2006-2012", "2013-2021", "après 2021"]
SURFACES = ["< 30 m²", "30-50 m²", "50-70 m²", "70-100 m²", "100-150 m²", "≥ 150 m²"]
ENERGIES = ["Électricité", "Gaz naturel", "Réseau de chaleur", "Fioul", "Bois", "GPL / propane", "Autre"]
ISOLATION = ["insuffisante", "moyenne", "bonne", "très bonne"]

# Plausibility bounds: values outside are treated as missing (typos such as a 12 000 m² flat).
SURFACE_RANGE = (8, 1000)
CONSO_RANGE = (0, 1500)  # primary energy, kWh/m²/year


def _sql_list(values):
    return ", ".join("'" + v.replace("'", "''") + "'" for v in values)


CLEAN_SQL = f"""
CREATE OR REPLACE TABLE dpe AS
WITH raw AS (
    SELECT * FROM read_parquet(?)
    QUALIFY row_number() OVER (PARTITION BY numero_dpe ORDER BY date_etablissement_dpe DESC) = 1
)
SELECT
    numero_dpe,
    TRY_CAST(date_etablissement_dpe AS DATE)                           AS date_dpe,
    etiquette_dpe,
    CASE WHEN etiquette_ges IN ({_sql_list(LABELS)}) THEN etiquette_ges END AS etiquette_ges,
    type_batiment,
    CASE WHEN periode_construction IN ({_sql_list(PERIODS)}) THEN periode_construction END AS periode,
    annee_construction,
    CASE WHEN surface_habitable_logement BETWEEN {SURFACE_RANGE[0]} AND {SURFACE_RANGE[1]}
         THEN surface_habitable_logement END                         AS surface,
    CASE
        WHEN surface_habitable_logement NOT BETWEEN {SURFACE_RANGE[0]} AND {SURFACE_RANGE[1]}
             OR surface_habitable_logement IS NULL THEN NULL
        WHEN surface_habitable_logement < 30  THEN '{SURFACES[0]}'
        WHEN surface_habitable_logement < 50  THEN '{SURFACES[1]}'
        WHEN surface_habitable_logement < 70  THEN '{SURFACES[2]}'
        WHEN surface_habitable_logement < 100 THEN '{SURFACES[3]}'
        WHEN surface_habitable_logement < 150 THEN '{SURFACES[4]}'
        ELSE '{SURFACES[5]}'
    END                                                                AS tranche_surface,
    CASE
        WHEN type_energie_principale_chauffage LIKE 'Électricité%'    THEN 'Électricité'
        WHEN type_energie_principale_chauffage = 'Gaz naturel'        THEN 'Gaz naturel'
        WHEN type_energie_principale_chauffage LIKE 'Réseau de Chauffage%' THEN 'Réseau de chaleur'
        WHEN type_energie_principale_chauffage = 'Fioul domestique'   THEN 'Fioul'
        WHEN type_energie_principale_chauffage LIKE 'Bois%'           THEN 'Bois'
        WHEN type_energie_principale_chauffage IN ('GPL', 'Propane', 'Butane') THEN 'GPL / propane'
        WHEN type_energie_principale_chauffage IS NULL                THEN NULL
        ELSE 'Autre'
    END                                                                AS energie_chauffage,
    type_installation_chauffage                                        AS installation_chauffage,
    CASE WHEN qualite_isolation_enveloppe IN ({_sql_list(ISOLATION)}) THEN qualite_isolation_enveloppe END AS isolation,
    -- ~10 % of DPE have no geocoded address. Characters 3-4 of the DPE number are the département of the
    -- diagnostician's filing; they agree with the address 99.5 % of the time when both exist, so use them as
    -- a fallback (not for Corsica, coded '20', nor overseas, where two digits are ambiguous).
    COALESCE(
        code_departement_ban,
        CASE WHEN regexp_matches(substr(numero_dpe, 3, 2), '^(0[1-9]|1[0-9]|[2-8][0-9]|9[0-5])$')
              AND substr(numero_dpe, 3, 2) <> '20' THEN substr(numero_dpe, 3, 2) END
    )                                                                  AS departement,
    code_departement_ban IS NULL                                       AS departement_from_number,
    code_region_ban                                                    AS region,
    code_insee_ban                                                     AS commune,
    zone_climatique,
    CASE WHEN conso_5_usages_par_m2_ep > {CONSO_RANGE[0]} AND conso_5_usages_par_m2_ep <= {CONSO_RANGE[1]}
         THEN conso_5_usages_par_m2_ep END                              AS conso_ep_m2,
    CASE WHEN emission_ges_5_usages_par_m2 >= 0 AND emission_ges_5_usages_par_m2 <= 300
         THEN emission_ges_5_usages_par_m2 END                          AS ges_m2
FROM raw
WHERE etiquette_dpe IN ({_sql_list(LABELS)})
  AND type_batiment IN ('maison', 'appartement', 'immeuble')
"""

CUBE_DIMENSIONS = ["departement", "type_batiment", "periode", "tranche_surface", "energie_chauffage", "isolation", "annee_dpe", "etiquette_dpe"]

CUBE_SQL = f"""
SELECT
    departement, type_batiment, periode, tranche_surface, energie_chauffage, isolation,
    CAST(year(date_dpe) AS SMALLINT)        AS annee_dpe,
    etiquette_dpe,
    CAST(count(*) AS INTEGER)               AS n,
    CAST(count(conso_ep_m2) AS INTEGER)     AS n_conso,
    CAST(sum(conso_ep_m2) AS DOUBLE)        AS sum_conso_ep_m2,
    CAST(count(ges_m2) AS INTEGER)          AS n_ges,
    CAST(sum(ges_m2) AS DOUBLE)             AS sum_ges_m2,
    CAST(sum(surface) AS DOUBLE)            AS sum_surface,
    CAST(count(surface) AS INTEGER)         AS n_surface
FROM dpe
GROUP BY ALL
"""


def clean(con, raw_glob=RAW_GLOB):
    con.execute(CLEAN_SQL, [str(raw_glob)])
    return con.execute("SELECT count(*) FROM dpe").fetchone()[0]


def build_cube(con, cube_path=CUBE_PATH):
    cube_path.parent.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY ({CUBE_SQL}) TO '{cube_path.as_posix()}' (FORMAT parquet, COMPRESSION zstd)")
    return con.execute(f"SELECT count(*), sum(n) FROM '{cube_path.as_posix()}'").fetchone()


def quality_report(con):
    """Share of rows lost or set to missing by each cleaning rule (printed by main)."""
    raw = con.execute("SELECT count(*), count(DISTINCT numero_dpe) FROM read_parquet(?)", [str(RAW_GLOB)]).fetchone()
    kept = con.execute(
        "SELECT count(*), avg((surface IS NULL)::INT), avg((conso_ep_m2 IS NULL)::INT), avg((departement IS NULL)::INT), "
        "avg((periode IS NULL)::INT) FROM dpe"
    ).fetchone()
    return {
        "raw rows": raw[0],
        "duplicate DPE numbers": raw[0] - raw[1],
        "kept rows": kept[0],
        "surface missing or implausible": round(kept[1], 4),
        "consumption missing or implausible": round(kept[2], 4),
        "département missing": round(kept[3], 4),
        "construction period missing": round(kept[4], 4),
    }


def main():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(DB_PATH)) as con:
        print(f"clean table: {clean(con):,} rows")
        for k, v in quality_report(con).items():
            print(f"  {k:<36} {v:,}" if isinstance(v, int) else f"  {k:<36} {v:.1%}")
        cells, total = build_cube(con)
        print(f"cube: {cells:,} cells covering {total:,} DPE -> {CUBE_PATH} ({CUBE_PATH.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
