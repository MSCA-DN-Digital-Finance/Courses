"""
run_spatial_exercises.py
--------------------------------------------------------------------------------
MSCA DIGITAL Cluj-Napoca Training Week — Spatial Anomaly Detection Assignment
Author: Andrei-Theodor Ginavar

Implements and verifies all 7 Exercises from Spatial Material/README.md on
Romania's 3,181 administrative-territorial units (ATUs / LAU2, 2021):
  Ex 1: LISA permutation sensitivity (M = 99, 999, 9999), raw vs BH-FDR 5%
  Ex 2: Spatial weight matrix robustness (Queen, kNN-6, kNN-10, Distance band)
  Ex 3: Empirical Bayes (Marshall 1991) smoothing vs raw incidence LISA
  Ex 4: Vaccination regression (OLS + Spatial Lag) without vs with vac_may lag
  Ex 5: Lab 4 overdispersion stress test (k = 5, 25, 1000), Bucharest false
        alarms, and two fixes (NB/quasi-Poisson LLR scaling & population cap)
  Ex 6: Prospective week-by-week Lab 4 surveillance (strictly past data) and
        Time-to-First-Alarm (TTFA) for Cluster A
  Ex 7: Spatial big data (Lab 5) with H3 res 5, 6, 7 + DuckDB + streaming
        EWMA/Gi*, FAR vs cell size, and weeks 8-15 data-driven 0.1% calibration

Usage:
    python run_spatial_exercises.py
"""

from __future__ import annotations

import os
import time
import warnings
from typing import Dict, List, Tuple

import duckdb
import geopandas as gpd
import h3
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import statsmodels.api as sm
from esda.moran import Moran, Moran_Local
from libpysal.weights import DistanceBand, KNN, W
from matplotlib.patches import Patch
from scipy.spatial.distance import cdist
from scipy.stats import norm
from spreg import GM_Lag

warnings.filterwarnings("ignore")

SEED = 2021
HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
OUT_DIR = os.path.join(HERE, "outputs")
FIG_DIR = os.path.join(HERE, "figures")
os.makedirs(OUT_DIR, exist_ok=True)
os.makedirs(FIG_DIR, exist_ok=True)

LISA_COLORS = {
    "High-High": "#C0392B",
    "Low-Low": "#2E6DB4",
    "High-Low": "#F1948A",
    "Low-High": "#85C1E9",
    "Not significant": "#E5E5E5",
}

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9.5,
    "axes.titlesize": 11,
    "axes.titleweight": "bold",
    "figure.dpi": 160,
})


# ==============================================================================
# Shared Helpers
# ==============================================================================

def load_course_data() -> Tuple[gpd.GeoDataFrame, W]:
    """Load ro_course.gpkg and identical Queen GAL weights."""
    g = gpd.read_file(os.path.join(DATA_DIR, "ro_course.gpkg"))
    nb: Dict[int, List[int]] = {}
    with open(os.path.join(DATA_DIR, "ro_course_queen.gal")) as f:
        f.readline()
        lines = f.read().split("\n")
    for k in range(0, len(lines) - 1, 2):
        i_str, _ = lines[k].split()
        nb[int(i_str)] = [int(x) for x in lines[k + 1].split()] if lines[k + 1].strip() else []
    w = W(nb, id_order=g["siruta"].tolist(), silence_warnings=True)
    w.transform = "r"
    return g, w


_COUNTY_CACHE = {}


def county_boundaries(g: gpd.GeoDataFrame):
    if "b" not in _COUNTY_CACHE:
        gb = g[["county", "geometry"]].copy()
        gb["geometry"] = gb.buffer(80)
        _COUNTY_CACHE["b"] = gb.dissolve("county").buffer(-80).boundary
    return _COUNTY_CACHE["b"]


def bh_fdr(p: np.ndarray, alpha: float = 0.05) -> np.ndarray:
    """Benjamini-Hochberg FDR discovery mask."""
    p = np.asarray(p, dtype=float)
    n = len(p)
    order = np.argsort(p)
    thresh = alpha * np.arange(1, n + 1) / n
    ok = p[order] <= thresh
    k = int(np.max(np.where(ok)[0]) + 1) if ok.any() else 0
    mask = np.zeros(n, dtype=bool)
    mask[order[:k]] = True
    return mask


def lisa_labels(x: np.ndarray, w: W, permutations: int = 999, use_fdr: bool = True,
                alpha: float = 0.05, seed: int = SEED) -> Tuple[np.ndarray, np.ndarray]:
    """Compute Moran_Local labels (HH, LL, HL, LH, Not significant)."""
    mi = Moran_Local(x, w, permutations=permutations, seed=seed)
    p = mi.p_sim
    sig = bh_fdr(p, alpha=alpha) if use_fdr else (p < alpha)
    q_map = {1: "High-High", 2: "Low-High", 3: "Low-Low", 4: "High-Low"}
    labs = np.array([q_map[int(q)] if s else "Not significant" for q, s in zip(mi.q, sig)])
    return labs, p


def marshall_eb_rate(cases: np.ndarray, pop: np.ndarray) -> np.ndarray:
    """Marshall (1991) global Empirical Bayes rate estimator (per 1,000)."""
    cases = np.asarray(cases, dtype=float)
    pop = np.asarray(pop, dtype=float)
    r = cases / pop
    m = np.sum(cases) / np.sum(pop)
    # Weighted variance of raw rates
    s2 = np.sum(pop * (r - m) ** 2) / np.sum(pop)
    n_bar = np.mean(pop)
    A = max(s2 - m / n_bar, 0.0)
    w_i = A / (A + m / pop) if A > 0 else np.zeros_like(pop)
    eb = m + w_i * (r - m)
    return eb * 1000.0


# ==============================================================================
# Exercise 1: LISA permutation sensitivity (99, 999, 9999) + FDR
# ==============================================================================

def exercise_1(g: gpd.GeoDataFrame, w: W) -> pd.DataFrame:
    print("\n=== Exercise 1: LISA Permutations & BH-FDR ===")
    x = g["inc_w4"].to_numpy(dtype=float)
    rows = []
    for M in [99, 999, 9999]:
        mi = Moran_Local(x, w, permutations=M, seed=SEED)
        p = mi.p_sim
        q_map = {1: "High-High", 2: "Low-High", 3: "Low-Low", 4: "High-Low"}
        for mode, mask in [("Raw (p < 0.05)", p < 0.05), ("BH-FDR (5%)", bh_fdr(p, 0.05))]:
            labs = [q_map[int(q)] if s else "Not significant" for q, s in zip(mi.q, mask)]
            vc = pd.Series(labs).value_counts()
            rows.append({
                "Permutations": M,
                "p_min": round(1.0 / (M + 1), 5),
                "Correction": mode,
                "High-High": int(vc.get("High-High", 0)),
                "Low-Low": int(vc.get("Low-Low", 0)),
                "High-Low": int(vc.get("High-Low", 0)),
                "Low-High": int(vc.get("Low-High", 0)),
                "Total_Sig": int(mask.sum()),
                "Outliers_HL_LH": int(vc.get("High-Low", 0) + vc.get("Low-High", 0)),
            })
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(OUT_DIR, "ex1_lisa_permutations.csv"), index=False)
    print(df.to_string(index=False))

    # Plot
    fig, ax = plt.subplots(figsize=(7.5, 4.0))
    Ms = [99, 999, 9999]
    x_pos = np.arange(len(Ms))
    width = 0.35
    raw_tot = [df[(df["Permutations"] == m) & (df["Correction"] == "Raw (p < 0.05)")]["Total_Sig"].iloc[0] for m in Ms]
    fdr_tot = [df[(df["Permutations"] == m) & (df["Correction"] == "BH-FDR (5%)")]["Total_Sig"].iloc[0] for m in Ms]
    b1 = ax.bar(x_pos - width / 2, raw_tot, width, label="Uncorrected (p < 0.05)", color="#5D6D7E")
    b2 = ax.bar(x_pos + width / 2, fdr_tot, width, label="BH-FDR (5%)", color="#C0392B")
    ax.set_xticks(x_pos)
    ax.set_xticklabels([f"M = {m}\n(p_min = {1/(m+1):.4f})" for m in Ms])
    ax.set_ylabel("Significant ATUs (out of 3,181)")
    ax.set_title("Ex 1: LISA Discoveries vs Permutation Count (Raw vs BH-FDR)")
    ax.grid(axis="y", alpha=0.3)
    ax.legend(frameon=False)
    for bars in (b1, b2):
        for bar in bars:
            h = bar.get_height()
            ax.text(bar.get_x() + bar.get_width() / 2, h + 15, f"{int(h)}", ha="center", fontsize=8.5)
    fig.tight_layout()
    fig.savefig(os.path.join(FIG_DIR, "ex1_lisa_permutations.png"))
    plt.close(fig)
    return df


# ==============================================================================
# Exercise 2: Weight matrix robustness (Queen, kNN-6, kNN-10, Distance band)
# ==============================================================================

def exercise_2(g: gpd.GeoDataFrame, w_queen: W) -> Tuple[pd.DataFrame, pd.DataFrame]:
    print("\n=== Exercise 2: Spatial Weight Matrix Robustness ===")
    coords = np.column_stack([g.geometry.centroid.x, g.geometry.centroid.y])
    ids = g["siruta"].tolist()

    w_knn6 = KNN.from_array(coords, k=6, ids=ids)
    w_knn6.transform = "r"
    w_knn10 = KNN.from_array(coords, k=10, ids=ids)
    w_knn10.transform = "r"

    # Distance band: 25 km (check islands; if any, raise to min threshold)
    D_nn = cdist(coords, coords)
    np.fill_diagonal(D_nn, np.inf)
    min_thresh = float(np.max(np.min(D_nn, axis=1)))
    band_m = max(25000.0, np.ceil(min_thresh / 1000.0) * 1000.0)
    w_dist = DistanceBand.from_array(coords, threshold=band_m, binary=True, ids=ids, silence_warnings=True)
    w_dist.transform = "r"
    print(f"Distance band threshold used: {band_m/1000:.1f} km (min no-island = {min_thresh/1000:.1f} km, "
          f"mean neighbors = {w_dist.mean_neighbors:.1f})")

    weights_dict = {
        "Queen": w_queen,
        "kNN-6": w_knn6,
        "kNN-10": w_knn10,
        f"Dist-{int(band_m/1000)}km": w_dist,
    }
    x = g["inc_w4"].to_numpy(dtype=float)

    summary_rows = []
    outlier_sets: Dict[str, set] = {}
    label_cols: Dict[str, np.ndarray] = {}

    for name, w_mat in weights_dict.items():
        labs, _ = lisa_labels(x, w_mat, permutations=9999, use_fdr=True, alpha=0.05, seed=SEED)
        label_cols[name] = labs
        is_out = np.isin(labs, ["High-Low", "Low-High"])
        outlier_sets[name] = set(g.loc[is_out, "siruta"].tolist())
        vc = pd.Series(labs).value_counts()
        summary_rows.append({
            "W_Matrix": name,
            "Mean_Neighbors": round(float(w_mat.mean_neighbors), 2),
            "High-High": int(vc.get("High-High", 0)),
            "Low-Low": int(vc.get("Low-Low", 0)),
            "High-Low": int(vc.get("High-Low", 0)),
            "Low-High": int(vc.get("Low-High", 0)),
            "Total_Outliers": int(is_out.sum()),
        })

    sum_df = pd.DataFrame(summary_rows)
    # Jaccard vs Queen
    q_set = outlier_sets["Queen"]
    sum_df["Jaccard_vs_Queen"] = [
        round(len(q_set & outlier_sets[n]) / max(len(q_set | outlier_sets[n]), 1), 3)
        for n in sum_df["W_Matrix"]
    ]
    sum_df.to_csv(os.path.join(OUT_DIR, "ex2_weights_summary.csv"), index=False)
    print(sum_df.to_string(index=False))

    # Robust outliers across all 4 W matrices
    robust_ids = set.intersection(*outlier_sets.values())
    freq_count = np.zeros(len(g), dtype=int)
    for name in weights_dict:
        freq_count += np.isin(label_cols[name], ["High-Low", "Low-High"]).astype(int)

    rob_df = g.loc[g["siruta"].isin(robust_ids), ["siruta", "atu", "county", "pop", "inc_w4"]].copy()
    rob_df["queen_class"] = label_cols["Queen"][g["siruta"].isin(robust_ids)]
    rob_df = rob_df.sort_values("inc_w4", ascending=False)
    rob_df.to_csv(os.path.join(OUT_DIR, "ex2_robust_outliers.csv"), index=False)
    print(f"Robust spatial outliers flagged under ALL 4 W matrices: {len(rob_df)}")
    if len(rob_df):
        print(rob_df.head(15).to_string(index=False))

    # Map of outlier robustness (0..4 matrices)
    g_plot = g.copy()
    g_plot["rob_cat"] = pd.cut(
        freq_count,
        bins=[-1, 0, 1, 2, 3, 4],
        labels=["0 (Never outlier)", "1 matrix", "2 matrices", "3 matrices", "All 4 matrices (Robust)"],
    ).astype(str)
    cols = {
        "All 4 matrices (Robust)": "#B03A2E",
        "3 matrices": "#E67E22",
        "2 matrices": "#F4D03F",
        "1 matrix": "#85C1E9",
        "0 (Never outlier)": "#EEEEEE",
    }
    fig, ax = plt.subplots(figsize=(8.0, 5.5))
    for lab, c in cols.items():
        sub = g_plot[g_plot["rob_cat"] == lab]
        if len(sub):
            sub.plot(ax=ax, color=c, linewidth=0)
    county_boundaries(g).plot(ax=ax, color="#555555", linewidth=0.35)
    ax.set_axis_off()
    ax.set_title("Ex 2: Spatial Outlier (HL/LH) Robustness Across 4 Weight Matrices (FDR 5%)")
    handles = [Patch(color=c, label=f"{k} ({(g_plot['rob_cat']==k).sum()})") for k, c in cols.items()]
    ax.legend(handles=handles, loc="lower left", frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(FIG_DIR, "ex2_weights_robustness_map.png"))
    plt.close(fig)
    return sum_df, rob_df


# ==============================================================================
# Exercise 3: LISA on Empirical-Bayes rates vs Raw rates
# ==============================================================================

def exercise_3(g: gpd.GeoDataFrame, w: W) -> pd.DataFrame:
    print("\n=== Exercise 3: Empirical-Bayes LISA vs Raw LISA ===")
    inc_raw = g["inc_w4"].to_numpy(dtype=float)
    inc_eb = marshall_eb_rate(g["cases_w4"].to_numpy(float), g["pop"].to_numpy(float))

    labs_raw, _ = lisa_labels(inc_raw, w, permutations=9999, use_fdr=True, alpha=0.05, seed=SEED)
    labs_eb, _ = lisa_labels(inc_eb, w, permutations=9999, use_fdr=True, alpha=0.05, seed=SEED)

    comp = g[["siruta", "atu", "county", "pop", "cases_w4", "inc_w4"]].copy()
    comp["inc_eb"] = np.round(inc_eb, 3)
    comp["lisa_raw"] = labs_raw
    comp["lisa_eb"] = labs_eb

    hl_raw = comp[comp["lisa_raw"] == "High-Low"].copy()
    hl_disappeared = hl_raw[hl_raw["lisa_eb"] != "High-Low"].copy()
    hl_persisted = hl_raw[hl_raw["lisa_eb"] == "High-Low"].copy()

    hl_disappeared.sort_values("pop").to_csv(os.path.join(OUT_DIR, "ex3_hl_disappeared_under_eb.csv"), index=False)
    hl_persisted.sort_values("pop").to_csv(os.path.join(OUT_DIR, "ex3_hl_persisted_under_eb.csv"), index=False)

    summary = pd.DataFrame([
        {
            "Group": "Raw High-Low (all)",
            "Count": len(hl_raw),
            "Median_Pop": round(float(hl_raw["pop"].median()), 0) if len(hl_raw) else np.nan,
            "Mean_Pop": round(float(hl_raw["pop"].mean()), 0) if len(hl_raw) else np.nan,
            "Min_Pop": int(hl_raw["pop"].min()) if len(hl_raw) else np.nan,
            "Max_Pop": int(hl_raw["pop"].max()) if len(hl_raw) else np.nan,
        },
        {
            "Group": "Disappeared under EB",
            "Count": len(hl_disappeared),
            "Median_Pop": round(float(hl_disappeared["pop"].median()), 0) if len(hl_disappeared) else np.nan,
            "Mean_Pop": round(float(hl_disappeared["pop"].mean()), 0) if len(hl_disappeared) else np.nan,
            "Min_Pop": int(hl_disappeared["pop"].min()) if len(hl_disappeared) else np.nan,
            "Max_Pop": int(hl_disappeared["pop"].max()) if len(hl_disappeared) else np.nan,
        },
        {
            "Group": "Persisted under EB",
            "Count": len(hl_persisted),
            "Median_Pop": round(float(hl_persisted["pop"].median()), 0) if len(hl_persisted) else np.nan,
            "Mean_Pop": round(float(hl_persisted["pop"].mean()), 0) if len(hl_persisted) else np.nan,
            "Min_Pop": int(hl_persisted["pop"].min()) if len(hl_persisted) else np.nan,
            "Max_Pop": int(hl_persisted["pop"].max()) if len(hl_persisted) else np.nan,
        },
    ])
    summary.to_csv(os.path.join(OUT_DIR, "ex3_eb_lisa_summary.csv"), index=False)
    print(summary.to_string(index=False))
    if len(hl_disappeared):
        print("Disappeared HL units:\n", hl_disappeared[["atu", "county", "pop", "inc_w4", "inc_eb", "lisa_eb"]].to_string(index=False))

    # Plot population comparison + shrinkage scatter
    fig, axes = plt.subplots(1, 2, figsize=(10.0, 4.2))
    axes[0].scatter(comp["inc_w4"], comp["inc_eb"], s=5, alpha=0.25, color="#7F8C8D", label="All ATUs")
    if len(hl_disappeared):
        axes[0].scatter(hl_disappeared["inc_w4"], hl_disappeared["inc_eb"], s=45, color="#E67E22",
                        edgecolor="black", lw=0.6, label=f"HL disappeared (n={len(hl_disappeared)})")
    if len(hl_persisted):
        axes[0].scatter(hl_persisted["inc_w4"], hl_persisted["inc_eb"], s=45, color="#C0392B",
                        edgecolor="black", lw=0.6, label=f"HL persisted (n={len(hl_persisted)})")
    lim = max(comp["inc_w4"].max(), comp["inc_eb"].max()) * 1.03
    axes[0].plot([0, lim], [0, lim], "k--", lw=0.8)
    axes[0].set_xlabel("Raw incidence rate (per 1,000)")
    axes[0].set_ylabel("Empirical-Bayes rate (per 1,000)")
    axes[0].set_title("Ex 3: EB Shrinkage of High-Low Outliers")
    axes[0].legend(frameon=False, fontsize=8)

    data_box = []
    labels_box = []
    if len(hl_disappeared):
        data_box.append(np.log10(hl_disappeared["pop"]))
        labels_box.append(f"Disappeared\n(n={len(hl_disappeared)})")
    if len(hl_persisted):
        data_box.append(np.log10(hl_persisted["pop"]))
        labels_box.append(f"Persisted\n(n={len(hl_persisted)})")
    data_box.append(np.log10(comp["pop"]))
    labels_box.append("All 3,181\nATUs")
    axes[1].boxplot(data_box, tick_labels=labels_box, patch_artist=True,
                    boxprops=dict(facecolor="#D6EAF8", color="#2E86C1"))
    axes[1].set_ylabel("log10(Population)")
    axes[1].set_title("Ex 3: Population of Disappeared vs Persisted HL Outliers")
    axes[1].grid(axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(os.path.join(FIG_DIR, "ex3_eb_vs_raw_lisa.png"))
    plt.close(fig)
    return summary


# ==============================================================================
# Exercise 4: Vaccination model with vs without temporal lag `vac_may`
# ==============================================================================

def exercise_4(g: gpd.GeoDataFrame, w: W) -> pd.DataFrame:
    print("\n=== Exercise 4: Vaccination Regression (+/- vac_may Temporal Lag) ===")
    covs_base = [
        "elderly", "poverty", "low_edu", "density", "doctors",
        "neoprot", "roma", "migration", "ref_yes", "living",
        "remote", "core_city", "periurban",
    ]
    covs_lag = covs_base + ["vac_may"]
    y = g["vac_oct"].to_numpy(dtype=float).reshape(-1, 1)

    metrics = []
    resids = {}
    for label, cols in [("Base (socio-economic)", covs_base), ("+ Temporal lag (vac_may)", covs_lag)]:
        X_raw = g[cols].to_numpy(dtype=float)
        X_ols = sm.add_constant(X_raw)
        ols = sm.OLS(y[:, 0], X_ols).fit()
        r_ols = ols.resid
        mi_ols = Moran(r_ols, w, permutations=999)

        # Spatial lag via GM_Lag (2SLS with WX instruments)
        slag = GM_Lag(y, X_raw, w=w, name_y="vac_oct", name_x=cols)
        r_slag = slag.u.ravel()
        mi_slag = Moran(r_slag, w, permutations=999)

        resids[label] = r_slag
        z_r = (r_slag - np.mean(r_slag)) / np.std(r_slag)
        metrics.append({
            "Model": label,
            "OLS_R2": round(float(ols.rsquared), 4),
            "OLS_Resid_SD": round(float(np.std(r_ols)), 3),
            "OLS_Resid_MoranI": round(float(mi_ols.I), 4),
            "SLag_PseudoR2": round(float(slag.pr2), 4),
            "SLag_Rho": round(float(slag.betas[-1, 0]), 4),
            "SLag_Resid_SD": round(float(np.std(r_slag)), 3),
            "SLag_Resid_MoranI": round(float(mi_slag.I), 4),
            "Anomalies_absZ_gt_3": int(np.sum(np.abs(z_r) > 3.0)),
        })

    met_df = pd.DataFrame(metrics)
    met_df.to_csv(os.path.join(OUT_DIR, "ex4_vaccination_models.csv"), index=False)
    print(met_df.to_string(index=False))

    # Top anomalies comparison
    z_base = (resids["Base (socio-economic)"] - np.mean(resids["Base (socio-economic)"])) / np.std(resids["Base (socio-economic)"])
    z_lag = (resids["+ Temporal lag (vac_may)"] - np.mean(resids["+ Temporal lag (vac_may)"])) / np.std(resids["+ Temporal lag (vac_may)"])
    top_df = g[["siruta", "atu", "county", "pop", "vac_may", "vac_oct", "vac_change"]].copy()
    top_df["z_base"] = np.round(z_base, 2)
    top_df["z_with_lag"] = np.round(z_lag, 2)
    top_df["anom_base"] = np.abs(z_base) > 3.0
    top_df["anom_lag"] = np.abs(z_lag) > 3.0
    overlap = len(set(top_df.loc[top_df["anom_base"], "siruta"]) & set(top_df.loc[top_df["anom_lag"], "siruta"]))
    print(f"Residual anomaly (|z|>3) overlap between Base and +vac_may: {overlap} units "
          f"(corr of z-residuals = {np.corrcoef(z_base, z_lag)[0,1]:.3f})")

    top_base = top_df.reindex(top_df["z_base"].abs().sort_values(ascending=False).index).head(10)
    top_lag = top_df.reindex(top_df["z_with_lag"].abs().sort_values(ascending=False).index).head(10)
    top_base.to_csv(os.path.join(OUT_DIR, "ex4_top10_anomalies_base.csv"), index=False)
    top_lag.to_csv(os.path.join(OUT_DIR, "ex4_top10_anomalies_with_lag.csv"), index=False)

    # Side-by-side residual map
    fig, axes = plt.subplots(1, 2, figsize=(11.5, 4.6))
    for ax, col, title in [
        (axes[0], z_base, "Ex 4a: Spatial-Lag Residuals (No Temporal Lag)\n= Structural Level Anomalies"),
        (axes[1], z_lag, "Ex 4b: Spatial-Lag Residuals (+ vac_may)\n= May->Oct Catch-up / Stall Anomalies"),
    ]:
        gtmp = g.copy()
        gtmp["z"] = np.clip(col, -4, 4)
        gtmp.plot(column="z", ax=ax, cmap="RdBu_r", vmin=-4, vmax=4, linewidth=0,
                  legend=True, legend_kwds={"shrink": 0.65, "label": "Residual z-score"})
        county_boundaries(g).plot(ax=ax, color="#444444", linewidth=0.3)
        ax.set_axis_off()
        ax.set_title(title, fontsize=10)
    fig.tight_layout()
    fig.savefig(os.path.join(FIG_DIR, "ex4_vaccination_residuals_comparison.png"))
    plt.close(fig)
    return met_df


# ==============================================================================
# Shared Lab 4 Simulation Helper (matches 05_spatial_big_data.R design)
# ==============================================================================

def simulate_lab4_panel(g: gpd.GeoDataFrame, k_overdisp: float = 25.0,
                        seed: int = SEED) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Simulate 30-week NB panel on 3,181 ATUs with Vaslui Cluster A (weeks 22-29)."""
    rng = np.random.default_rng(seed)
    n, TT = len(g), 30
    pop = g["pop"].to_numpy(dtype=float)
    coords = np.column_stack([g.geometry.centroid.x, g.geometry.centroid.y])
    D = cdist(coords, coords)

    eb = marshall_eb_rate(g["cases_w4"].to_numpy(float), pop) / 1000.0
    rr = eb / (g["cases_w4"].sum() / pop.sum())
    season = 1.0 + 0.6 * np.sin(np.linspace(0.0, 1.6 * np.pi, TT))
    mu0 = np.outer(pop * rr * 0.4 / 1000.0, season)
    arr = np.ones((n, TT), dtype=float)

    vaslui_idx = int(np.where(g["atu"].values == "Vaslui")[0][0])
    cluster_A = np.argsort(D[vaslui_idx])[:30]
    arr[cluster_A, 22:30] = 1.8

    mu = mu0 * arr
    # Negative binomial with mean mu and size k: p = k / (k + mu)
    p_nb = k_overdisp / (k_overdisp + mu)
    Y = rng.negative_binomial(n=k_overdisp, p=p_nb)
    truth = np.zeros((n, TT), dtype=bool)
    truth[cluster_A, 22:30] = True
    return Y, truth, cluster_A, D, mu0


def st_permutation_scan_window(Y: np.ndarray, NN: np.ndarray, t_end: int,
                               max_lag: int = 8, k_max: int = 40,
                               n_sim: int = 49, pop_mask: np.ndarray | None = None,
                               var_ratio: np.ndarray | None = None,
                               seed: int = SEED) -> Tuple[np.ndarray, float, float]:
    """Space-time permutation scan over weeks 0..t_end (active windows ending at t_end).
    Optional `pop_mask` excludes high-pop units; optional `var_ratio` (n,) scales LLR by 1/phi (quasi-Poisson/NB fix).
    """
    rng = np.random.default_rng(seed + t_end)
    Y_sub = Y[:, :t_end + 1].copy()
    n, T_cur = Y_sub.shape
    if pop_mask is not None:
        Y_sub[~pop_mask, :] = 0

    C_tot = float(Y_sub.sum())
    if C_tot <= 0:
        return np.zeros(n, dtype=bool), 0.0, 1.0

    # Unit totals and time totals
    c_i = Y_sub.sum(axis=1)  # (n,)
    c_t = Y_sub.sum(axis=0)  # (T_cur,)
    k_use = min(k_max, NN.shape[1])
    NN_k = NN[:, :k_use]
    # Cumulative unit totals over candidate circular zones (n, k_use)
    C_zone = np.cumsum(c_i[NN_k], axis=1)

    if var_ratio is not None:
        # Average variance-to-mean ratio inside each candidate zone
        phi_zone = np.cumsum(var_ratio[NN_k], axis=1) / np.arange(1, k_use + 1)[None, :]
    else:
        phi_zone = None

    def max_llr_for_counts(Y_mat: np.ndarray) -> Tuple[float, Tuple[int, int, int]]:
        best_l = 0.0
        best_idx = (0, 0, 1)
        max_w = min(max_lag, T_cur)
        for w_len in range(1, max_w + 1):
            c_win_i = Y_mat[:, T_cur - w_len:T_cur].sum(axis=1)
            C_win = float(c_t[T_cur - w_len:T_cur].sum())
            cz = np.cumsum(c_win_i[NN_k], axis=1)
            ez = C_zone * (C_win / C_tot)
            # Kulldorff Poisson LLR
            valid = (cz > ez) & (ez > 0) & (C_tot - ez > 0) & (C_tot - cz > 0)
            l = np.zeros_like(cz, dtype=float)
            l[valid] = (
                cz[valid] * np.log(cz[valid] / ez[valid])
                + (C_tot - cz[valid]) * np.log((C_tot - cz[valid]) / (C_tot - ez[valid]))
            )
            if phi_zone is not None:
                l = l / np.maximum(phi_zone, 1.0)
            m_idx = int(np.argmax(l))
            m_val = float(l.ravel()[m_idx])
            if m_val > best_l:
                i_b, k_b = divmod(m_idx, k_use)
                best_l = m_val
                best_idx = (i_b, k_b, w_len)
        return best_l, best_idx

    obs_llr, (bi, bk, bw) = max_llr_for_counts(Y_sub)

    # Monte Carlo permutation of time labels (fast multinomial per unit preserving margins)
    p_time = c_t / C_tot
    max_null = np.empty(n_sim, dtype=float)
    for s in range(n_sim):
        # Fast approximation: permute time indices of each unit independently via multinomial on c_i
        # Vectorized via normal/Poisson approx for speed, or exact multinomial per non-zero unit
        # Even faster & exact: shuffle columns globally? No, ST permutation shuffles timestamps across events.
        # Exact multinomial for each unit's total count c_i with probs p_time:
        # For speed in n=3181, draw for each window length directly? Even better:
        # Draw Y_null[:, t] from multinomial with p_time per unit:
        Y_null = np.zeros_like(Y_sub)
        # Group by p_time via sequential binomials (vectorized across all 3181 units!)
        rem = c_i.astype(int).copy()
        rem_p = 1.0
        for t_idx in range(T_cur - 1):
            p_cond = min(max(p_time[t_idx] / max(rem_p, 1e-12), 0.0), 1.0)
            draw = rng.binomial(rem, p_cond)
            Y_null[:, t_idx] = draw
            rem -= draw
            rem_p -= p_time[t_idx]
        Y_null[:, T_cur - 1] = rem
        max_null[s], _ = max_llr_for_counts(Y_null)

    pval = float((1 + np.sum(max_null >= obs_llr)) / (n_sim + 1))
    flagged = np.zeros(n, dtype=bool)
    if pval <= 0.05 and obs_llr > 0:
        flagged[NN_k[bi, :bk + 1]] = True
    return flagged, obs_llr, pval


# ==============================================================================
# Exercise 5: Overdispersion k = 5 vs 25 vs 1000 & Bucharest false alarms + fixes
# ==============================================================================

def exercise_5(g: gpd.GeoDataFrame) -> pd.DataFrame:
    print("\n=== Exercise 5: Lab 4 Overdispersion (k = 5, 25, 1000) & Fixes ===")
    pop = g["pop"].to_numpy(dtype=float)
    coords = np.column_stack([g.geometry.centroid.x, g.geometry.centroid.y])
    D = cdist(coords, coords)
    NN = np.argsort(D, axis=1)[:, :40]
    buch_mask = g["county"].str.contains("Bucure", case=False, na=False).to_numpy()
    if not buch_mask.any():
        buch_mask = (pop == pop.max())
    buch_idx = np.where(buch_mask)[0]
    print(f"Bucharest unit(s) identified: {g.loc[buch_idx, ['atu','county','pop']].to_dict('records')}")

    rows = []
    # Compare k = 5, 25, 1000 with standard Poisson ST permutation scan on weeks 10..21 (pre-shock, all alarms are FALSE)
    # and weeks 22..29 (shock active)
    for k_val in [5.0, 25.0, 1000.0]:
        Y, truth, cluster_A, _, _ = simulate_lab4_panel(g, k_overdisp=k_val, seed=SEED)
        # Estimate empirical variance-to-mean ratio phi_i on weeks 0..9 (strictly pre-alert)
        m_pre = np.maximum(Y[:, :10].mean(axis=1), 0.5)
        v_pre = Y[:, :10].var(axis=1, ddof=1)
        phi_hat = np.maximum(v_pre / m_pre, 1.0)

        configs = [("Standard ST-Perm Scan", None, None)]
        if k_val == 5.0:
            configs.append(("Fix A: NB/Quasi-Poisson LLR (/phi)", None, phi_hat))
            configs.append(("Fix B: Pop Cap (exclude pop>200k)", pop <= 200_000, None))

        for cfg_name, p_mask, v_rat in configs:
            pre_alarms = 0
            buch_false_weeks = 0
            shock_hits = 0
            shock_total = 0
            total_false_units = 0
            for t in range(10, 30):
                flagged, _, _ = st_permutation_scan_window(
                    Y, NN, t_end=t, max_lag=6, k_max=35, n_sim=39,
                    pop_mask=p_mask, var_ratio=v_rat, seed=SEED
                )
                if t < 22:
                    if flagged.any():
                        pre_alarms += 1
                    if flagged[buch_idx].any():
                        buch_false_weeks += 1
                    total_false_units += int(flagged.sum())
                else:
                    shock_hits += int((flagged & truth[:, t]).sum())
                    shock_total += int(truth[:, t].sum())
                    total_false_units += int((flagged & (~truth[:, t])).sum())
                    if flagged[buch_idx].any():
                        buch_false_weeks += 1
            rows.append({
                "k_overdisp": int(k_val),
                "Method": cfg_name,
                "PreShock_Alarm_Weeks_of_12": pre_alarms,
                "Bucharest_False_Alarm_Weeks": buch_false_weeks,
                "Total_False_UnitWeeks": total_false_units,
                "ClusterA_Recall_w22_29": round(shock_hits / max(shock_total, 1), 3),
            })

    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(OUT_DIR, "ex5_overdispersion_and_fixes.csv"), index=False)
    print(df.to_string(index=False))

    # Plot
    fig, ax = plt.subplots(figsize=(8.8, 4.0))
    labels = [f"k={r['k_overdisp']}\n{r['Method'].replace('Standard ST-Perm Scan','Std Scan')}" for _, r in df.iterrows()]
    x_pos = np.arange(len(df))
    w_bar = 0.36
    b1 = ax.bar(x_pos - w_bar / 2, df["Bucharest_False_Alarm_Weeks"], w_bar, label="Bucharest False Alarm Weeks", color="#C0392B")
    b2 = ax.bar(x_pos + w_bar / 2, df["PreShock_Alarm_Weeks_of_12"], w_bar, label="Total Pre-Shock False Weeks (/12)", color="#5D6D7E")
    ax.set_xticks(x_pos)
    ax.set_xticklabels(labels, fontsize=8)
    ax.set_ylabel("Number of Weeks with False Alarm")
    ax.set_title("Ex 5: Overdispersion (k=5 vs 25 vs 1000) & Fixes for Bucharest False Alarms")
    ax.grid(axis="y", alpha=0.3)
    ax.legend(frameon=False)
    for bars in (b1, b2):
        for bar in bars:
            h = bar.get_height()
            ax.text(bar.get_x() + bar.get_width() / 2, h + 0.2, f"{int(h)}", ha="center", fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(FIG_DIR, "ex5_overdispersion_fixes.png"))
    plt.close(fig)
    return df


# ==============================================================================
# Exercise 6: Prospective Lab 4 surveillance (strictly past data) & TTFA
# ==============================================================================

def exercise_6(g: gpd.GeoDataFrame, w: W) -> pd.DataFrame:
    print("\n=== Exercise 6: Prospective Week-by-Week Surveillance (TTFA for Cluster A) ===")
    Y, truth, cluster_A, D, _ = simulate_lab4_panel(g, k_overdisp=25.0, seed=SEED)
    n, TT = Y.shape
    NN = np.argsort(D, axis=1)[:, :35]

    # Binary spatial adjacency including self for Space-Time Gi*
    W_bin = w.sparse.copy()
    W_bin.data[:] = 1.0
    W_bin = W_bin + np.eye(n)
    W_bin = (W_bin > 0).astype(float)
    k1 = np.asarray(W_bin.sum(axis=1)).ravel()

    # Containers: boolean alarm matrices (n, TT) for weeks 8..29
    alarm_ears = np.zeros((n, TT), dtype=bool)
    alarm_gi = np.zeros((n, TT), dtype=bool)
    alarm_scan = np.zeros((n, TT), dtype=bool)

    prev_r = np.zeros(n, dtype=float)
    for t in range(8, TT):
        # 1. Prospective EARS-C2 (guard band = 2 weeks, baseline = t-9..t-3, strictly past)
        b_start = max(0, t - 9)
        b_end = max(1, t - 2)
        base = Y[:, b_start:b_end]
        mu_b = base.mean(axis=1)
        sd_b = np.maximum(base.std(axis=1, ddof=1), np.sqrt(np.maximum(mu_b, 1.0)))
        z_ears = (Y[:, t] - mu_b) / sd_b
        alarm_ears[:, t] = z_ears > norm.ppf(0.999)

        # 2. Prospective Space-Time Gi* (strictly past level-adjusted residuals)
        hist_mean = np.maximum(Y[:, :t].mean(axis=1), 0.1)
        lev = Y[:, t].sum() / max(hist_mean.sum(), 1.0)
        exp_t = lev * hist_mean
        r_t = (Y[:, t] - exp_t) / np.sqrt(np.maximum(exp_t + (exp_t ** 2) / 25.0, 1.0))
        if t > 8:
            cur = np.asarray(W_bin @ r_t).ravel() + np.asarray(W_bin @ prev_r).ravel()
            allv = np.concatenate([r_t, prev_r])
            N_all = len(allv)
            k_st = 2.0 * k1
            z_gi = (cur - allv.mean() * k_st) / (allv.std(ddof=1) * np.sqrt((N_all * k_st - k_st ** 2) / (N_all - 1)))
            alarm_gi[:, t] = z_gi > norm.ppf(0.999)
        prev_r = r_t

        # 3. Prospective Space-Time Permutation Scan (strictly weeks 0..t)
        flagged, _, _ = st_permutation_scan_window(
            Y, NN, t_end=t, max_lag=6, k_max=35, n_sim=39, seed=SEED
        )
        alarm_scan[:, t] = flagged

    rows = []
    onset = 22
    for name, A_mat in [
        ("Prospective EARS-C2", alarm_ears),
        ("Prospective Space-Time Gi*", alarm_gi),
        ("Prospective ST-Perm Scan", alarm_scan),
    ]:
        # First week >= onset with >= 1 alarm inside Cluster A
        hits_per_week = A_mat[cluster_A, onset:].sum(axis=0)
        first_w = int(np.where(hits_per_week > 0)[0][0] + onset) if (hits_per_week > 0).any() else -1
        ttfa = (first_w - onset) if first_w >= 0 else np.nan

        eval_A = A_mat[:, 8:]
        eval_T = truth[:, 8:]
        tp = int((eval_A & eval_T).sum())
        fp = int((eval_A & (~eval_T)).sum())
        fn = int(((~eval_A) & eval_T).sum())
        prec = tp / max(tp + fp, 1)
        rec = tp / max(tp + fn, 1)
        f1 = 2 * prec * rec / max(prec + rec, 1e-12)
        rows.append({
            "Method": name,
            "First_Alarm_Week": first_w,
            "TTFA_Weeks": ttfa,
            "Precision": round(prec, 3),
            "Recall": round(rec, 3),
            "F1": round(f1, 3),
            "False_Alarms": fp,
        })

    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(OUT_DIR, "ex6_prospective_surveillance.csv"), index=False)
    print(df.to_string(index=False))

    # Plot weekly Cluster A detection trajectory (weeks 16..29)
    weeks = np.arange(16, TT)
    fig, ax = plt.subplots(figsize=(8.2, 4.0))
    for name, A_mat, col, ls in [
        ("Prospective EARS-C2", alarm_ears, "#5D6D7E", "--"),
        ("Prospective Space-Time Gi*", alarm_gi, "#2E86C1", "-."),
        ("Prospective ST-Perm Scan", alarm_scan, "#C0392B", "-"),
    ]:
        ax.plot(weeks, A_mat[cluster_A, 16:].mean(axis=0), label=name, color=col, ls=ls, lw=2.0, marker="o", ms=4)
    ax.axvline(22, color="black", ls=":", lw=1.2, label="Cluster A onset (week 22)")
    ax.set_xlabel("Week")
    ax.set_ylabel("Fraction of Cluster A (30 ATUs) Flagged")
    ax.set_title("Ex 6: Prospective Week-by-Week Detection of Cluster A (No Lookahead)")
    ax.set_ylim(-0.03, 1.05)
    ax.grid(alpha=0.3)
    ax.legend(frameon=False, loc="upper left")
    fig.tight_layout()
    fig.savefig(os.path.join(FIG_DIR, "ex6_prospective_ttfa.png"))
    plt.close(fig)
    return df


# ==============================================================================
# Exercise 7: Big Data (Lab 5) — H3 res 5, 6, 7 + DuckDB + Data-Driven Calibration
# ==============================================================================

def exercise_7(g: gpd.GeoDataFrame) -> pd.DataFrame:
    print("\n=== Exercise 7: Big Data H3 Resolution Sweep (res 5, 6, 7) & Calibration ===")
    t0 = time.time()
    rng = np.random.default_rng(SEED)
    SCALE = 2
    Y_raw, truth, cluster_A, _, _ = simulate_lab4_panel(g, k_overdisp=25.0, seed=SEED)
    Y = Y_raw * SCALE
    n, TT = Y.shape

    # Project centroids + jitter inside bounding box in WGS84 (fast exact-enough spatial point explosion)
    g_wgs = g.to_crs(epsg=4326)
    bounds = g_wgs.geometry.bounds.to_numpy()  # minx, miny, maxx, maxy
    cent = np.column_stack([g_wgs.geometry.centroid.x, g_wgs.geometry.centroid.y])

    # Explode counts into point events (~580k events)
    row_totals = Y.sum(axis=1)
    tot_events = int(row_totals.sum())
    unit_idx = np.repeat(np.arange(n), row_totals)
    # Vectorized week array
    week_list = []
    for i in range(n):
        if row_totals[i] > 0:
            week_list.append(np.repeat(np.arange(TT), Y[i]))
    weeks = np.concatenate(week_list)

    # Sample coordinates within each ATU's shrunk bounding box around centroid (fast & strictly local)
    half_x = 0.35 * (bounds[unit_idx, 2] - bounds[unit_idx, 0])
    half_y = 0.35 * (bounds[unit_idx, 3] - bounds[unit_idx, 1])
    lons = cent[unit_idx, 0] + rng.uniform(-1.0, 1.0, size=tot_events) * half_x
    lats = cent[unit_idx, 1] + rng.uniform(-1.0, 1.0, size=tot_events) * half_y
    is_A_event = np.isin(unit_idx, cluster_A).astype(np.int8)
    print(f"Exploded {tot_events:,} point events in {time.time() - t0:.1f}s")

    rows = []
    alpha_ewma = 0.15
    warm = 8
    z_fixed = float(norm.ppf(0.999))  # 3.0902

    for res in [5, 6, 7]:
        t_r = time.time()
        cells = [h3.latlng_to_cell(float(la), float(lo), res) for la, lo in zip(lats, lons)]
        ev_df = pd.DataFrame({"cell": cells, "week": weeks, "is_A": is_A_event})

        # Aggregate with DuckDB SQL
        con = duckdb.connect()
        con.register("ev", ev_df)
        agg = con.execute("SELECT cell, week, COUNT(*) AS n FROM ev GROUP BY cell, week").df()
        cell_a_df = con.execute(
            "SELECT cell, SUM(is_A)::DOUBLE / COUNT(*) AS frac_A FROM ev GROUP BY cell"
        ).df()
        con.close()

        all_cells = cell_a_df["cell"].tolist()
        cell_to_idx = {c: i for i, c in enumerate(all_cells)}
        m = len(all_cells)
        cell_A_mask = (cell_a_df["frac_A"].to_numpy() > 0.5)
        area_km2 = float(h3.average_hexagon_area(res, unit="km^2"))

        # H3 1-ring neighborhood (including self)
        nbrs = []
        for c in all_cells:
            ring = h3.grid_disk(c, 1)
            nbrs.append([cell_to_idx[nb] for nb in ring if nb in cell_to_idx])
        k1 = np.array([len(nb) for nb in nbrs], dtype=float)

        # Build dense (m, TT) count table for streaming loop
        C_mat = np.zeros((m, TT), dtype=float)
        c_idx = agg["cell"].map(cell_to_idx).to_numpy()
        C_mat[c_idx, agg["week"].to_numpy()] = agg["n"].to_numpy()

        # Streaming EWMA + Space-Time Gi*
        mu = np.zeros(m, dtype=float)
        vv = np.ones(m, dtype=float)
        prev = np.zeros(m, dtype=float)
        Z = np.zeros((m, TT), dtype=float)
        for t in range(TT):
            y = C_mat[:, t]
            lev = (y.sum() / max(mu.sum(), 1.0)) if t >= warm else 1.0
            r = (y - lev * mu) / np.sqrt(np.maximum(lev * vv, SCALE * lev * mu + 1.0))
            if t >= warm:
                cur = np.array([r[nb].sum() + prev[nb].sum() for nb in nbrs], dtype=float)
                allv = np.concatenate([r, prev])
                N_all = len(allv)
                k_st = 2.0 * k1
                Z[:, t] = (cur - allv.mean() * k_st) / (allv.std(ddof=1) * np.sqrt((N_all * k_st - k_st ** 2) / (N_all - 1)))
                prev = r
            d = y - mu
            if t == 0:
                mu = y.copy()
                vv = np.maximum(y, 1.0)
            else:
                mu = mu + alpha_ewma * d
                vv = (1.0 - alpha_ewma) * (vv + alpha_ewma * (d ** 2))

        # 1. Fixed analytical threshold (z > 3.09)
        alarm_fix = Z > z_fixed
        far_fix = float(alarm_fix[~cell_A_mask, warm:].mean())
        rec_fix = float(alarm_fix[cell_A_mask, 22:30].mean()) if cell_A_mask.any() else 0.0
        fa_w_fix = np.where(alarm_fix[cell_A_mask, 22:30].sum(axis=0) > 0)[0]
        first_fix = int(fa_w_fix[0] + 22) if len(fa_w_fix) else -1

        # 2. Data-driven threshold calibrated on weeks 8-15 (<= 0.1% cell-weeks alarm)
        cal_z = Z[:, 8:16].ravel()
        tau_cal = float(np.quantile(cal_z, 0.999))
        alarm_cal = Z > tau_cal
        far_cal = float(alarm_cal[~cell_A_mask, 16:].mean())
        rec_cal = float(alarm_cal[cell_A_mask, 22:30].mean()) if cell_A_mask.any() else 0.0
        fa_w_cal = np.where(alarm_cal[cell_A_mask, 22:30].sum(axis=0) > 0)[0]
        first_cal = int(fa_w_cal[0] + 22) if len(fa_w_cal) else -1

        rows.append({
            "H3_Res": res,
            "Cell_Area_km2": round(area_km2, 1),
            "N_Cells": m,
            "ClusterA_Cells": int(cell_A_mask.sum()),
            "Fixed_Tau": round(z_fixed, 3),
            "Fixed_FAR": round(far_fix, 4),
            "Fixed_Recall_A": round(rec_fix, 3),
            "Fixed_First_Wk": first_fix,
            "Cal_Tau_w8_15": round(tau_cal, 3),
            "Cal_FAR_w16_29": round(far_cal, 4),
            "Cal_Recall_A": round(rec_cal, 3),
            "Cal_First_Wk": first_cal,
            "Runtime_s": round(time.time() - t_r, 1),
        })

    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(OUT_DIR, "ex7_h3_resolution_and_calibration.csv"), index=False)
    print(df.to_string(index=False))

    # Plot FAR & Cluster A Recall vs H3 cell area (Fixed vs Calibrated)
    fig, axes = plt.subplots(1, 2, figsize=(10.2, 4.0))
    areas = df["Cell_Area_km2"].to_numpy()
    axes[0].plot(areas, df["Fixed_FAR"] * 100, "o-", color="#C0392B", lw=2, label="Fixed z > 3.09")
    axes[0].plot(areas, df["Cal_FAR_w16_29"] * 100, "s--", color="#2E86C1", lw=2, label="Calibrated (w8-15, <=0.1%)")
    axes[0].axhline(0.1, color="black", ls=":", lw=1, label="Target 0.1% FAR")
    axes[0].set_xscale("log")
    for _, r in df.iterrows():
        axes[0].annotate(f"res {int(r['H3_Res'])}", (r["Cell_Area_km2"], r["Fixed_FAR"] * 100),
                         textcoords="offset points", xytext=(5, 4), fontsize=8)
    axes[0].set_xlabel("H3 Hexagon Area (km², log scale)")
    axes[0].set_ylabel("False Alarm Rate (%)")
    axes[0].set_title("Ex 7a: False-Alarm Rate vs H3 Cell Size")
    axes[0].grid(alpha=0.3)
    axes[0].legend(frameon=False, fontsize=8)

    axes[1].plot(areas, df["Fixed_Recall_A"], "o-", color="#C0392B", lw=2, label="Fixed z > 3.09")
    axes[1].plot(areas, df["Cal_Recall_A"], "s--", color="#2E86C1", lw=2, label="Calibrated (w8-15, <=0.1%)")
    axes[1].set_xscale("log")
    axes[1].set_ylim(-0.02, 1.05)
    for _, r in df.iterrows():
        axes[1].annotate(f"res {int(r['H3_Res'])}", (r["Cell_Area_km2"], r["Cal_Recall_A"]),
                         textcoords="offset points", xytext=(5, 4), fontsize=8)
    axes[1].set_xlabel("H3 Hexagon Area (km², log scale)")
    axes[1].set_ylabel("Cluster A Recall (weeks 22-29)")
    axes[1].set_title("Ex 7b: Cluster A Recall (Fixed vs Calibrated Threshold)")
    axes[1].grid(alpha=0.3)
    axes[1].legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(FIG_DIR, "ex7_h3_far_and_calibration.png"))
    plt.close(fig)
    return df


def main() -> None:
    t_start = time.time()
    g, w = load_course_data()
    print(f"Loaded {len(g)} ATUs, Queen mean neighbors = {w.mean_neighbors:.2f}")
    exercise_1(g, w)
    exercise_2(g, w)
    exercise_3(g, w)
    exercise_4(g, w)
    exercise_5(g)
    exercise_6(g, w)
    exercise_7(g)
    print(f"\nAll 7 Spatial Anomaly Exercises completed in {time.time() - t_start:.1f}s.")


if __name__ == "__main__":
    main()
