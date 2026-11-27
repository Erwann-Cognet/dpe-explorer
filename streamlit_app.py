"""DPE Explorer: energy performance of French housing, from 16 M ADEME diagnostics.

    streamlit run streamlit_app.py
"""

import json
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from dpe import cube
from dpe.transform import LABELS

ROOT = Path(__file__).resolve().parent
DPE_COLORS = {"A": "#009c6d", "B": "#52b153", "C": "#a5cc74", "D": "#f4e70f", "E": "#f0b40f", "F": "#eb8235", "G": "#d7221f"}
INK, MUTED, ACCENT = "#1f1f1e", "#6b6a64", "#2a78d6"
FG_SCALE = ["#fdf0e6", "#f7c59f", "#eb8235", "#c2410c", "#7c2d12"]

st.set_page_config(page_title="DPE Explorer", page_icon="🏠", layout="wide")


@st.cache_resource
def connection():
    return cube.connect()


@st.cache_data
def departements():
    geo = json.loads((ROOT / "app" / "data" / "departements.geojson").read_text(encoding="utf-8"))
    return geo, {f["properties"]["code"]: f["properties"]["nom"] for f in geo["features"]}


@st.cache_data
def options(dim):
    return cube.distinct(connection(), dim)


def pct(x):
    return f"{x:.1%}".replace(".", ",")


def fr_int(x):
    return f"{int(x):,}".replace(",", " ")


def style(fig, height=380):
    fig.update_layout(
        height=height, margin=dict(l=10, r=10, t=40, b=10), font=dict(color=INK, size=13),
        plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)", legend_title_text="", hoverlabel=dict(font_size=13),
    )
    fig.update_xaxes(gridcolor="#e6e5e0", zeroline=False)
    fig.update_yaxes(gridcolor="#e6e5e0", zeroline=False)
    return fig


def stacked_labels(df, by, title, orientation="h", min_n=100):
    df = df[df.groupby(by)["n"].transform("sum") >= min_n]  # hide groups too small to be meaningful
    df = df.assign(pct=df["share"] * 100)
    kw = dict(x="pct", y=by) if orientation == "h" else dict(x=by, y="pct")
    fig = px.bar(
        df, **kw, color="etiquette_dpe", orientation=orientation, color_discrete_map=DPE_COLORS,
        category_orders={"etiquette_dpe": LABELS, by: list(dict.fromkeys(df[by]))}, title=title,
        custom_data=["etiquette_dpe", "n"],
    )
    fig.update_traces(
        marker_line_width=1, marker_line_color="white",
        hovertemplate="<b>%{y}</b><br>Étiquette %{customdata[0]} : %{x:.1f} %<br>%{customdata[1]:,} DPE<extra></extra>"
        if orientation == "h" else "<b>%{x}</b><br>Étiquette %{customdata[0]} : %{y:.1f} %<br>%{customdata[1]:,} DPE<extra></extra>",
    )
    axis = dict(title="part des logements (%)", range=[0, 100])
    fig.update_layout(legend=dict(orientation="h", y=-0.28, traceorder="normal"))
    if orientation == "h":
        fig.update_xaxes(**axis)
        fig.update_yaxes(title="")
    else:
        fig.update_yaxes(**axis)
        fig.update_xaxes(title="")
    return style(fig)


# ---------------------------------------------------------------- sidebar filters
con = connection()
geo, dep_names = departements()

st.sidebar.title("🏠 DPE Explorer")
st.sidebar.caption("Filtres appliqués à toutes les vues")
dep_options = options("departement")
filters = {
    "departement": st.sidebar.multiselect(
        "Département", dep_options, format_func=lambda c: f"{c} · {dep_names.get(c, '')}".strip(" ·"), placeholder="Toute la France"
    ),
    "type_batiment": st.sidebar.multiselect("Type de logement", options("type_batiment"), placeholder="Tous"),
    "periode": st.sidebar.multiselect("Période de construction", options("periode"), placeholder="Toutes"),
    "energie_chauffage": st.sidebar.multiselect("Énergie de chauffage", options("energie_chauffage"), placeholder="Toutes"),
}
st.sidebar.divider()
st.sidebar.caption(
    "Source : ADEME, [DPE Logements existants (depuis juillet 2021)](https://data.ademe.fr/datasets/dpe03existant), "
    "Licence Ouverte 2.0. Un DPE par diagnostic : un logement diagnostiqué deux fois compte deux fois."
)

# ---------------------------------------------------------------- header + KPIs
st.title("Performance énergétique des logements en France")
k = cube.kpis(con, filters)
if not k["n"] or k["n"] != k["n"]:
    st.warning("Aucun DPE ne correspond à ces filtres.")
    st.stop()
c1, c2, c3, c4 = st.columns(4)
c1.metric("DPE analysés", fr_int(k["n"]))
c2.metric("Passoires thermiques (F + G)", pct(k["share_fg"]))
c3.metric("Logements A + B", pct(k["share_ab"]))
c4.metric("Consommation moyenne (kWh/m²/an)", f"{k['conso_ep_m2']:.0f}")

tab_overview, tab_period, tab_heating, tab_size, tab_compare = st.tabs(
    ["Vue d'ensemble", "Année de construction", "Chauffage", "Surface et type", "Comparer deux départements"]
)

with tab_overview:
    left, right = st.columns([2, 3])
    with left:
        dist = cube.label_distribution(con, filters=filters)
        fig = px.bar(
            dist.assign(pct=dist["share"] * 100), x="etiquette_dpe", y="pct", color="etiquette_dpe",
            color_discrete_map=DPE_COLORS, title="Répartition des étiquettes DPE", custom_data=["n"],
        )
        fig.update_traces(texttemplate="%{y:.1f} %", textposition="outside", hovertemplate="Étiquette %{x} : %{y:.1f} %<br>%{customdata[0]:,} DPE<extra></extra>")
        fig.update_layout(showlegend=False)
        fig.update_yaxes(title="part des logements (%)")
        fig.update_xaxes(title="")
        st.plotly_chart(style(fig, 420), use_container_width=True)
    with right:
        map_filters = {**filters, "departement": []}
        by_dep = cube.share_fg(con, "departement", map_filters, min_n=200)
        by_dep = by_dep[by_dep["departement"].isin(dep_names)].assign(nom=lambda d: d["departement"].map(dep_names), pct=lambda d: d["share_fg"] * 100)
        fig = px.choropleth(
            by_dep, geojson=geo, locations="departement", featureidkey="properties.code", color="pct",
            color_continuous_scale=FG_SCALE, title="Part de passoires (F + G) par département", custom_data=["nom", "n"],
        )
        fig.update_traces(marker_line_color="white", marker_line_width=0.5,
                          hovertemplate="<b>%{customdata[0]}</b> (%{location})<br>F + G : %{z:.1f} %<br>%{customdata[1]:,} DPE<extra></extra>")
        # The default equirectangular projection stretches France ~1.4x horizontally; Mercator is conformal,
        # so shapes are right at this scale (Plotly's fitbounds does not work with conic projections).
        fig.update_geos(fitbounds="locations", visible=False, projection_type="mercator")
        fig.update_layout(coloraxis_colorbar=dict(title="%", thickness=12))
        st.plotly_chart(style(fig, 480), use_container_width=True)
        st.caption("Le filtre « Département » ne s'applique pas à la carte. Départements d'outre-mer non représentés.")

with tab_period:
    df = cube.label_distribution(con, by="periode", filters=filters)
    st.plotly_chart(stacked_labels(df, "periode", "Étiquettes DPE selon la période de construction"), use_container_width=True)
    st.markdown(
        "Les logements d'avant les premières réglementations thermiques (RT 1974) sont majoritairement en E, F ou G ; "
        "chaque nouvelle réglementation (RT 2000, RT 2005, RT 2012, RE 2020) décale la répartition vers A, B et C."
    )

with tab_heating:
    left, right = st.columns(2)
    with left:
        df = cube.label_distribution(con, by="energie_chauffage", filters=filters)
        st.plotly_chart(stacked_labels(df, "energie_chauffage", "Étiquettes selon l'énergie de chauffage"), use_container_width=True)
    with right:
        df = cube.share_fg_2d(con, "periode", "energie_chauffage", filters, min_n=0)
        df["share"] = df["n"] / df.groupby("periode")["n"].transform("sum") * 100
        fig = px.bar(
            df, x="periode", y="share", color="energie_chauffage", title="Énergie de chauffage selon la période de construction",
            category_orders={"periode": cube.ORDERS["periode"], "energie_chauffage": cube.ORDERS["energie_chauffage"]},
            color_discrete_sequence=["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6"],
        )
        fig.update_traces(marker_line_width=1, marker_line_color="white", hovertemplate="%{x}<br>%{y:.1f} %<extra></extra>")
        fig.update_yaxes(title="part des logements (%)", range=[0, 100])
        fig.update_xaxes(title="")
        fig.update_layout(legend=dict(orientation="h", y=-0.2))
        st.plotly_chart(style(fig), use_container_width=True)

with tab_size:
    df = cube.share_fg_2d(con, "tranche_surface", "type_batiment", filters)
    df = df[df["type_batiment"] != "immeuble"].assign(pct=lambda d: d["share_fg"] * 100)
    fig = px.bar(
        df, x="tranche_surface", y="pct", color="type_batiment", barmode="group", custom_data=["n"],
        title="Part de passoires (F + G) selon la surface", color_discrete_map={"appartement": ACCENT, "maison": "#eb6834"},
    )
    fig.update_traces(hovertemplate="%{x}<br>F + G : %{y:.1f} %<br>%{customdata[0]:,} DPE<extra></extra>")
    fig.update_yaxes(title="part de F + G (%)")
    fig.update_xaxes(title="surface habitable")
    st.plotly_chart(style(fig), use_container_width=True)
    st.markdown(
        "Les petites surfaces sont bien plus souvent classées F ou G. C'est en partie un biais connu de la méthode : "
        "l'eau chaude sanitaire et les parois sont rapportées à peu de m². Les seuils ont été corrigés pour les "
        "logements de moins de 40 m² en juillet 2024."
    )

with tab_compare:
    default_a = "75" if "75" in dep_options else dep_options[0]
    default_b = "23" if "23" in dep_options else dep_options[-1]
    a, b = st.columns(2)
    dep_a = a.selectbox("Département A", dep_options, index=dep_options.index(default_a), format_func=lambda c: f"{c} · {dep_names.get(c, '')}")
    dep_b = b.selectbox("Département B", dep_options, index=dep_options.index(default_b), format_func=lambda c: f"{c} · {dep_names.get(c, '')}")
    rows = []
    for dep in (dep_a, dep_b):
        f = {**filters, "departement": [dep]}
        d = cube.label_distribution(con, filters=f).assign(departement=f"{dep} · {dep_names.get(dep, '')}")
        rows.append(d)
        kk = cube.kpis(con, f)
        (a if dep == dep_a else b).caption(f"{fr_int(kk['n'])} DPE · F + G : {pct(kk['share_fg'])} · {kk['conso_ep_m2']:.0f} kWh/m²/an")
    df = pd.concat(rows)
    fig = px.bar(
        df.assign(pct=df["share"] * 100), x="etiquette_dpe", y="pct", color="departement", barmode="group",
        title="Répartition des étiquettes", color_discrete_sequence=[ACCENT, "#eb6834"],
    )
    fig.update_traces(hovertemplate="Étiquette %{x} : %{y:.1f} %<extra></extra>")
    fig.update_yaxes(title="part des logements (%)")
    fig.update_xaxes(title="")
    st.plotly_chart(style(fig), use_container_width=True)
