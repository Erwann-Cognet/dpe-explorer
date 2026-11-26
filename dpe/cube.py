"""Queries over the aggregated cube (one row per combination of dimensions, with counts and sums).

Every function takes a DuckDB connection where the cube is registered as the view `cube`, plus optional
filters {dimension: [allowed values]}, and returns a small pandas DataFrame ready to plot.
"""

from pathlib import Path

import duckdb

from .transform import CUBE_DIMENSIONS, CUBE_PATH, ENERGIES, ISOLATION, LABELS, PERIODS, SURFACES

ORDERS = {
    "etiquette_dpe": LABELS,
    "periode": PERIODS,
    "tranche_surface": SURFACES,
    "energie_chauffage": ENERGIES,
    "isolation": ISOLATION,
    "type_batiment": ["maison", "appartement", "immeuble"],
}


def connect(cube_path: Path = CUBE_PATH):
    con = duckdb.connect()
    con.execute(f"CREATE VIEW cube AS SELECT * FROM read_parquet('{Path(cube_path).as_posix()}')")
    return con


def _check(dim):
    """Dimensions are interpolated into SQL, so only the cube's own column names are accepted."""
    if dim not in CUBE_DIMENSIONS:
        raise ValueError(f"unknown dimension {dim!r}")
    return dim


def _where(filters):
    clauses, params = [], []
    for dim, values in (filters or {}).items():
        _check(dim)
        if values:
            clauses.append(f"{dim} IN ({', '.join('?' * len(values))})")
            params.extend(values)
    return ("WHERE " + " AND ".join(clauses)) if clauses else "", params


def kpis(con, filters=None):
    where, params = _where(filters)
    return con.execute(
        f"""SELECT sum(n) AS n,
                   sum(n) FILTER (WHERE etiquette_dpe IN ('F', 'G')) / sum(n) AS share_fg,
                   sum(n) FILTER (WHERE etiquette_dpe IN ('A', 'B')) / sum(n) AS share_ab,
                   sum(sum_conso_ep_m2) / sum(n_conso) AS conso_ep_m2,
                   sum(sum_surface) / sum(n_surface) AS surface
            FROM cube {where}""",
        params,
    ).df().iloc[0]


def label_distribution(con, by=None, filters=None):
    """Share of each DPE label, optionally within each value of the dimension `by`."""
    where, params = _where(filters)
    by = by and _check(by)
    group = f"{by}, " if by else ""
    partition = f"PARTITION BY {by}" if by else ""
    df = con.execute(
        f"""WITH counts AS (
                SELECT {group} etiquette_dpe, sum(n) AS n
                FROM cube {where} {"AND" if where else "WHERE"} {by or "etiquette_dpe"} IS NOT NULL
                GROUP BY ALL
            )
            SELECT *, n / sum(n) OVER ({partition}) AS share FROM counts""",
        params,
    ).df()
    return _sort(df, [by, "etiquette_dpe"] if by else ["etiquette_dpe"])


def share_fg(con, by, filters=None, min_n=0):
    """Share of F and G labels ("passoires thermiques") and mean consumption for each value of `by`."""
    where, params = _where(filters)
    _check(by)
    df = con.execute(
        f"""SELECT {by}, sum(n) AS n,
                   sum(n) FILTER (WHERE etiquette_dpe IN ('F', 'G')) / sum(n) AS share_fg,
                   sum(sum_conso_ep_m2) / sum(n_conso) AS conso_ep_m2
            FROM cube {where} {"AND" if where else "WHERE"} {by} IS NOT NULL
            GROUP BY ALL HAVING sum(n) >= {int(min_n)}""",
        params,
    ).df()
    df["share_fg"] = df["share_fg"].fillna(0.0)
    return _sort(df, [by])


def share_fg_2d(con, rows, cols, filters=None, min_n=30):
    where, params = _where(filters)
    _check(rows), _check(cols)
    df = con.execute(
        f"""SELECT {rows}, {cols}, sum(n) AS n,
                   sum(n) FILTER (WHERE etiquette_dpe IN ('F', 'G')) / sum(n) AS share_fg
            FROM cube {where} {"AND" if where else "WHERE"} {rows} IS NOT NULL AND {cols} IS NOT NULL
            GROUP BY ALL HAVING sum(n) >= {int(min_n)}""",
        params,
    ).df()
    df["share_fg"] = df["share_fg"].fillna(0.0)
    return _sort(df, [rows, cols])


def distinct(con, dim):
    _check(dim)
    values = [v for (v,) in con.execute(f"SELECT DISTINCT {dim} FROM cube WHERE {dim} IS NOT NULL").fetchall()]
    order = ORDERS.get(dim)
    return sorted(values, key=lambda v: order.index(v) if order and v in order else (len(order or []), v))


def _sort(df, cols):
    keys = {}
    for c in cols:
        if c in ORDERS:
            keys[c] = df[c].map({v: i for i, v in enumerate(ORDERS[c])})
    if not keys:
        return df.sort_values(cols).reset_index(drop=True)
    tmp = df.assign(**{f"_k_{c}": k for c, k in keys.items()})
    return tmp.sort_values([f"_k_{c}" if c in keys else c for c in cols]).drop(columns=[f"_k_{c}" for c in keys]).reset_index(drop=True)
