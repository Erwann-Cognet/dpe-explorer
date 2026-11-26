"""Pipeline tests on a tiny synthetic extract (no network, no downloaded data)."""

import duckdb
import pandas as pd
import pytest

from dpe import cube, extract, transform


def raw_rows():
    base = dict(
        etiquette_ges="C", annee_construction=None, code_insee_ban="78146", code_region_ban="11", zone_climatique="H1a",
        classe_altitude="inférieur à 400m", type_installation_chauffage="individuel", emission_ges_5_usages_par_m2=20.0,
        qualite_isolation_murs="bonne", qualite_isolation_menuiseries="bonne",
    )
    rows = [
        # numero_dpe, date, label, type, period, surface, dept, energy, conso, isolation
        ("2378E0000001A", "2023-03-01", "G", "appartement", "avant 1948", 18.0, "78", "Électricité", 520.0, "insuffisante"),
        ("2378E0000002A", "2023-03-02", "C", "maison", "2006-2012", 120.0, "78", "Gaz naturel", 140.0, "bonne"),
        ("2375E0000003A", "2024-05-01", "F", "appartement", "1948-1974", 45.0, None, "Fioul domestique", 380.0, "moyenne"),
        ("2420E0000004A", "2024-06-01", "D", "maison", "1989-2000", 95.0, None, "Bois – Bûches", 230.0, "moyenne"),
        ("2392E0000005A", "2024-07-01", "B", "appartement", "après 2021", 12000.0, "92", "Réseau de Chauffage urbain", 9999.0, "très bonne"),
        ("2392E0000006A", "2024-07-02", "X", "appartement", "après 2021", 50.0, "92", "Propane", 100.0, "bonne"),  # invalid label
        ("2378E0000001A", "2022-01-01", "E", "appartement", "avant 1948", 18.0, "78", "Électricité", 300.0, "insuffisante"),  # older duplicate
    ]
    cols = ["numero_dpe", "date_etablissement_dpe", "etiquette_dpe", "type_batiment", "periode_construction",
            "surface_habitable_logement", "code_departement_ban", "type_energie_principale_chauffage",
            "conso_5_usages_par_m2_ep", "qualite_isolation_enveloppe"]
    df = pd.DataFrame([{**base, **dict(zip(cols, r))} for r in rows])
    return df[list(extract.COLUMNS)]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("dpe")
    raw = tmp / "raw"
    raw.mkdir()
    raw_rows().to_parquet(raw / "part-00000.parquet", index=False)
    con = duckdb.connect()
    transform.clean(con, raw / "part-*.parquet")
    cube_path = tmp / "cube.parquet"
    transform.build_cube(con, cube_path)
    return con, cube.connect(cube_path)


def test_parse_page_renames_header_and_strips_bom():
    header = ",".join(f'"{c}"' for c in extract.COLUMNS).replace("emission_ges_5_usages_par_m2", "emission_ges_5_usages par_m2")
    line = '"2611E0031228S","2026-01-07","C","A","immeuble",,"2001-2005",,"11078","11","76","H3","inférieur à 400m","Électricité",,139,5,"bonne","bonne","moyenne"'
    df = extract.parse_page("﻿" + header + "\n" + line + "\n")
    assert list(df.columns) == list(extract.COLUMNS)
    assert df.loc[0, "emission_ges_5_usages_par_m2"] == 5
    assert df.loc[0, "type_energie_principale_chauffage"] == "Électricité"
    assert pd.isna(df.loc[0, "annee_construction"]) and pd.isna(df.loc[0, "surface_habitable_logement"])


def test_clean_drops_invalid_labels_and_keeps_latest_duplicate(built):
    con, _ = built
    rows = con.execute("SELECT numero_dpe, etiquette_dpe FROM dpe ORDER BY numero_dpe").fetchall()
    assert len(rows) == 5
    assert ("2378E0000001A", "G") in rows  # the 2023 DPE, not the 2022 one


def test_clean_normalises_categories_and_bounds(built):
    con, _ = built
    d = con.execute("SELECT * FROM dpe").df().set_index("numero_dpe")
    assert d.loc["2378E0000001A", "tranche_surface"] == "< 30 m²"
    assert d.loc["2375E0000003A", "energie_chauffage"] == "Fioul"
    assert d.loc["2420E0000004A", "energie_chauffage"] == "Bois"
    assert d.loc["2392E0000005A", "energie_chauffage"] == "Réseau de chaleur"
    assert pd.isna(d.loc["2392E0000005A", "surface"]) and pd.isna(d.loc["2392E0000005A", "conso_ep_m2"])


def test_departement_falls_back_to_dpe_number_except_corsica(built):
    con, _ = built
    d = con.execute("SELECT numero_dpe, departement, departement_from_number FROM dpe").df().set_index("numero_dpe")
    assert d.loc["2375E0000003A", "departement"] == "75" and d.loc["2375E0000003A", "departement_from_number"]
    assert pd.isna(d.loc["2420E0000004A", "departement"])  # '20' = Corsica, ambiguous


def test_cube_preserves_counts_and_sums(built):
    con, cube_con = built
    assert cube_con.execute("SELECT sum(n) FROM cube").fetchone()[0] == 5
    k = cube.kpis(cube_con)
    assert k["share_fg"] == pytest.approx(2 / 5)
    expected_conso = con.execute("SELECT avg(conso_ep_m2) FROM dpe").fetchone()[0]
    assert k["conso_ep_m2"] == pytest.approx(expected_conso)


def test_queries_respect_filters_and_order(built):
    _, c = built
    dist = cube.label_distribution(c, filters={"departement": ["78"]})
    assert list(dist["etiquette_dpe"]) == ["C", "G"]
    assert dist["share"].sum() == pytest.approx(1.0)
    by = cube.label_distribution(c, by="type_batiment")
    assert by.groupby("type_batiment")["share"].sum().round(6).eq(1).all()
    fg = cube.share_fg(c, "periode")
    assert list(fg["periode"]) == [p for p in transform.PERIODS if p in set(fg["periode"])]


def test_unknown_dimension_is_rejected(built):
    _, c = built
    with pytest.raises(ValueError):
        cube.kpis(c, {"etiquette_dpe; DROP TABLE cube": ["A"]})
