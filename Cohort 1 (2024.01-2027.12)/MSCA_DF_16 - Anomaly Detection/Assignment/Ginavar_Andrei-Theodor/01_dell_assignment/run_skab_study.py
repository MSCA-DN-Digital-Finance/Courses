"""
run_skab_study.py
--------------------------------------------------------------------------------
MSCA DIGITAL Cluj-Napoca Training Week — Dell Final Project (Anomaly Detection)
Author: Andrei-Theodor Ginavar

Topic: Industrial Sensor Monitoring (SKAB — Skoltech Anomaly Benchmark)
Anomaly type: Collective anomalies (sustained valve closures, cavitation,
              rotor imbalance, fluid leaks/additions across 8 physical sensors)
Core question: Do causal rolling-window features beat scoring each reading on
               its own, and how do detectors behave under asymmetric ruin costs?

Design (zero test leakage, fixed seeds):
  - Per-run strictly causal startup calibration (first 100 s of each run, which
    precedes the earliest fault across all 34 runs; min first_anom = 104 s).
    Also includes an explicit ablation showing how naive global scaling on
    anomaly-free.csv fails under the 2020-03-09 operating-regime shift.
  - Unsupervised normal-only fit on anomaly-free.csv (segmented into 1,000 s
    pseudo-runs with identical 100 s startup calibration).
  - Chronological split within each fault family:
      Validation (14 earlier runs): threshold selection (F1-opt & Taleb 10:1 cost)
      Test       (20 later runs):   strictly held-out evaluation
  - 2 x 4 factorial: Point-wise (8 features) vs Causal Rolling-Window (W=30 s,
    32 features) across 4 detectors:
      1. Robust Z-score (L2 norm, simple baseline)
      2. Ledoit-Wolf Mahalanobis distance
      3. Isolation Forest (random_state=42)
      4. Local Outlier Factor (novelty=True)

Usage:
    python run_skab_study.py
"""

from __future__ import annotations

import glob
import os
import warnings
from dataclasses import dataclass
from typing import Dict, List, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.covariance import LedoitWolf
from sklearn.ensemble import IsolationForest
from sklearn.metrics import average_precision_score, f1_score, precision_score, recall_score, roc_auc_score
from sklearn.neighbors import LocalOutlierFactor

warnings.filterwarnings("ignore")

SEED = 42
WARMUP_S = 100
WINDOW_S = 30
COST_FN = 10.0  # Taleb asymmetric ruin cost: missed failure costs 10x a false alarm
COST_FP = 1.0

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data", "skab")
OUT_DIR = os.path.join(HERE, "outputs")
FIG_DIR = os.path.join(HERE, "figures")
os.makedirs(OUT_DIR, exist_ok=True)
os.makedirs(FIG_DIR, exist_ok=True)

SENSORS = [
    "Accelerometer1RMS",
    "Accelerometer2RMS",
    "Current",
    "Pressure",
    "Temperature",
    "Thermocouple",
    "Voltage",
    "Volume Flow RateRMS",
]

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9.5,
    "axes.titlesize": 11,
    "axes.titleweight": "bold",
    "figure.dpi": 160,
})


@dataclass
class RunData:
    cat: str
    name: str
    t0: str
    df: pd.DataFrame
    X_point: np.ndarray
    X_mean15: np.ndarray
    X_window: np.ndarray
    y: np.ndarray
    cp: np.ndarray


def causal_startup_standardize(X: np.ndarray, warmup: int = WARMUP_S) -> np.ndarray:
    """Standardize using ONLY the strictly causal first `warmup` seconds."""
    base = X[:warmup]
    med = np.median(base, axis=0)
    mad = 1.4826 * np.median(np.abs(base - med), axis=0)
    std = np.std(base, axis=0)
    scale = np.maximum(np.maximum(mad, std), 1e-3)
    return (X - med) / scale


def build_causal_mean_features(Z: np.ndarray, window: int = 15) -> np.ndarray:
    """Compact causal trailing rolling-mean features (same 8 dimensions, zero bloat)."""
    return pd.DataFrame(Z).rolling(window, min_periods=1).mean().to_numpy()


def build_causal_window_features(Z: np.ndarray, window: int = WINDOW_S) -> np.ndarray:
    """Build strictly causal trailing-window features (4 stats x 8 sensors = 32)."""
    df = pd.DataFrame(Z)
    r_mean = df.rolling(window, min_periods=1).mean().to_numpy()
    r_std = df.rolling(window, min_periods=2).std().fillna(0.0).to_numpy()
    r_q90 = df.rolling(window, min_periods=1).quantile(0.90).to_numpy()
    r_q10 = df.rolling(window, min_periods=1).quantile(0.10).to_numpy()
    r_iqr = r_q90 - r_q10
    r_diff = df.diff().abs().fillna(0.0).rolling(window, min_periods=1).mean().to_numpy()
    return np.hstack([r_mean, r_std, r_iqr, r_diff])


def load_all_runs() -> Tuple[pd.DataFrame, List[RunData], List[RunData]]:
    """Load anomaly-free baseline plus chronologically split val/test fault runs."""
    af = pd.read_csv(os.path.join(DATA_DIR, "anomaly-free", "anomaly-free.csv"), sep=";")

    val_runs: List[RunData] = []
    test_runs: List[RunData] = []

    # Chronological split within each fault family (earlier -> val, later -> test)
    val_counts = {"other": 6, "valve1": 6, "valve2": 2}  # 14 val, 20 test

    for cat in ["other", "valve1", "valve2"]:
        files = glob.glob(os.path.join(DATA_DIR, cat, "*.csv"))
        loaded = []
        for fp in files:
            df = pd.read_csv(fp, sep=";")
            loaded.append((df["datetime"].iloc[0], os.path.basename(fp), df))
        loaded.sort(key=lambda x: x[0])  # strictly chronological

        n_val = val_counts[cat]
        for idx, (t0, fname, df) in enumerate(loaded):
            raw = df[SENSORS].to_numpy(dtype=float)
            Z = causal_startup_standardize(raw, WARMUP_S)
            M15_feat = build_causal_mean_features(Z, 15)
            W_feat = build_causal_window_features(Z, WINDOW_S)
            run = RunData(
                cat=cat,
                name=f"{cat}/{fname}",
                t0=t0,
                df=df,
                X_point=Z[WARMUP_S:],
                X_mean15=M15_feat[WARMUP_S:],
                X_window=W_feat[WARMUP_S:],
                y=df["anomaly"].to_numpy(dtype=int)[WARMUP_S:],
                cp=df["changepoint"].to_numpy(dtype=int)[WARMUP_S:],
            )
            if idx < n_val:
                val_runs.append(run)
            else:
                test_runs.append(run)

    return af, val_runs, test_runs


def build_normal_train_matrix(af: pd.DataFrame) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Slice anomaly-free.csv into 1,000 s pseudo-runs with identical 100 s warmup."""
    raw = af[SENSORS].to_numpy(dtype=float)
    seg_len = 1000
    pts, m15s, wins = [], [], []
    for start in range(0, len(raw) - seg_len + 1, seg_len):
        seg = raw[start:start + seg_len]
        Z = causal_startup_standardize(seg, WARMUP_S)
        M15_feat = build_causal_mean_features(Z, 15)
        W_feat = build_causal_window_features(Z, WINDOW_S)
        pts.append(Z[WARMUP_S:])
        m15s.append(M15_feat[WARMUP_S:])
        wins.append(W_feat[WARMUP_S:])
    return np.vstack(pts), np.vstack(m15s), np.vstack(wins)


class DetectorSuite:
    """Four classical detectors trained strictly on normal data."""

    def __init__(self, X_train: np.ndarray, seed: int = SEED):
        self.med = np.median(X_train, axis=0)
        mad = 1.4826 * np.median(np.abs(X_train - self.med), axis=0)
        std = np.std(X_train, axis=0)
        self.scale = np.maximum(np.maximum(mad, std), 1e-3)

        # Clip extreme training noise for covariance/tree stability
        X_std = np.clip((X_train - self.med) / self.scale, -15.0, 15.0)
        self.lw = LedoitWolf().fit(X_std)
        self.iforest = IsolationForest(
            n_estimators=200,
            max_samples=min(1024, len(X_std)),
            contamination="auto",
            random_state=seed,
            n_jobs=-1,
        ).fit(X_std)
        self.lof = LocalOutlierFactor(
            n_neighbors=35,
            novelty=True,
            n_jobs=-1,
        ).fit(X_std)

    def score_all(self, X: np.ndarray) -> Dict[str, np.ndarray]:
        X_std = (X - self.med) / self.scale
        X_clip = np.clip(X_std, -30.0, 30.0)
        # 1. Robust Z-score (RMS across features)
        s_z = np.sqrt(np.mean(X_std ** 2, axis=1))
        # 2. Ledoit-Wolf Mahalanobis distance
        s_mahal = np.sqrt(np.maximum(self.lw.mahalanobis(X_clip), 0.0))
        # 3. Isolation Forest (higher = more anomalous)
        s_if = -self.iforest.score_samples(X_clip)
        # 4. Local Outlier Factor (higher = more anomalous)
        s_lof = -self.lof.score_samples(X_clip)
        return {
            "Robust Z-score": s_z,
            "Mahalanobis (LW)": s_mahal,
            "Isolation Forest": s_if,
            "LOF (novelty)": s_lof,
        }


def tune_thresholds(scores: np.ndarray, y: np.ndarray) -> Tuple[float, float]:
    """Select F1-optimal and Taleb 10:1 cost-optimal thresholds on validation."""
    qs = np.linspace(0.05, 0.995, 400)
    cands = np.unique(np.quantile(scores, qs))
    best_f1, tau_f1 = -1.0, float(cands[0])
    best_cost, tau_cost = float("inf"), float(cands[0])
    for t in cands:
        pred = (scores >= t).astype(int)
        f1 = f1_score(y, pred, zero_division=0)
        if f1 > best_f1:
            best_f1, tau_f1 = f1, float(t)
        fp = np.sum((pred == 1) & (y == 0))
        fn = np.sum((pred == 0) & (y == 1))
        cost = (COST_FP * fp + COST_FN * fn) / len(y) * 1000.0
        if cost < best_cost:
            best_cost, tau_cost = cost, float(t)
    return tau_f1, tau_cost


def detection_delay(runs: List[RunData], scores_per_run: List[np.ndarray], tau: float) -> Tuple[float, float]:
    """Median detection delay (s) from fault onset and event-level detection rate."""
    delays = []
    detected = 0
    total = 0
    for run, sc in zip(runs, scores_per_run):
        anom_idx = np.where(run.y == 1)[0]
        if len(anom_idx) == 0:
            continue
        total += 1
        onset = int(anom_idx[0])
        # First alarm inside the anomaly window
        alarms = np.where((sc >= tau) & (run.y == 1))[0]
        if len(alarms) > 0:
            detected += 1
            delays.append(int(alarms[0]) - onset)
    med_delay = float(np.median(delays)) if delays else np.nan
    return med_delay, detected / max(total, 1)


def evaluate_predictions(y: np.ndarray, scores: np.ndarray, tau: float) -> Dict[str, float]:
    pred = (scores >= tau).astype(int)
    fp = np.sum((pred == 1) & (y == 0))
    fn = np.sum((pred == 0) & (y == 1))
    tn = np.sum((pred == 0) & (y == 0))
    return {
        "PR_AUC": float(average_precision_score(y, scores)),
        "ROC_AUC": float(roc_auc_score(y, scores)),
        "F1": float(f1_score(y, pred, zero_division=0)),
        "Precision": float(precision_score(y, pred, zero_division=0)),
        "Recall": float(recall_score(y, pred, zero_division=0)),
        "FAR": float(fp / max(fp + tn, 1)),
        "Cost_per_1k": float((COST_FP * fp + COST_FN * fn) / len(y) * 1000.0),
    }


def run_global_scaling_ablation(af: pd.DataFrame, test_runs: List[RunData]) -> pd.DataFrame:
    """Demonstrate why naive global scaling on anomaly-free.csv fails on valve1/valve2."""
    raw_af = af[SENSORS].to_numpy(dtype=float)
    med = np.median(raw_af, axis=0)
    scale = np.maximum(1.4826 * np.median(np.abs(raw_af - med), axis=0), 1e-3)
    Z_af = (raw_af - med) / scale
    suite = DetectorSuite(Z_af, seed=SEED)
    # 99th percentile threshold on anomaly-free.csv
    af_scores = suite.score_all(Z_af)["Robust Z-score"]
    tau99 = float(np.quantile(af_scores, 0.99))

    rows = []
    for cat in ["other", "valve1", "valve2"]:
        sub = [r for r in test_runs if r.cat == cat]
        X_cat = np.vstack([(r.df[SENSORS].to_numpy(float)[WARMUP_S:] - med) / scale for r in sub])
        y_cat = np.concatenate([r.y for r in sub])
        sc = suite.score_all(X_cat)["Robust Z-score"]
        pred = (sc >= tau99).astype(int)
        fp = np.sum((pred == 1) & (y_cat == 0))
        tn = np.sum((pred == 0) & (y_cat == 0))
        rows.append({
            "Family": cat,
            "Global_Z_PR_AUC": round(float(average_precision_score(y_cat, sc)), 3),
            "Global_Z_FAR_at_tau99": round(float(fp / max(fp + tn, 1)), 3),
            "Global_Z_F1_at_tau99": round(float(f1_score(y_cat, pred, zero_division=0)), 3),
        })
    return pd.DataFrame(rows)


def main() -> None:
    np.random.seed(SEED)
    af, val_runs, test_runs = load_all_runs()
    Xtr_pt, Xtr_m15, Xtr_win = build_normal_train_matrix(af)

    print(f"Train (anomaly-free segments): {len(Xtr_pt)} rows | Val: {len(val_runs)} runs "
          f"({sum(len(r.y) for r in val_runs)} rows) | Test: {len(test_runs)} runs "
          f"({sum(len(r.y) for r in test_runs)} rows)")

    # Save split inventory
    inv = []
    for split, runs in [("val", val_runs), ("test", test_runs)]:
        for r in runs:
            inv.append({
                "split": split, "family": r.cat, "run": r.name, "start_time": r.t0,
                "n_eval_rows": len(r.y), "n_anom": int(r.y.sum()),
                "anom_rate": round(float(r.y.mean()), 3),
            })
    pd.DataFrame(inv).to_csv(os.path.join(OUT_DIR, "skab_split_inventory.csv"), index=False)

    # Concept-drift ablation: naive global scaling vs causal startup calibration
    ablation_df = run_global_scaling_ablation(af, test_runs)
    ablation_df.to_csv(os.path.join(OUT_DIR, "ablation_global_scaling_drift.csv"), index=False)
    print("\n--- Global Scaling Concept-Drift Ablation (Test) ---")
    print(ablation_df.to_string(index=False))

    # Main 3x4 factorial
    suite_pt = DetectorSuite(Xtr_pt, seed=SEED)
    suite_m15 = DetectorSuite(Xtr_m15, seed=SEED)
    suite_win = DetectorSuite(Xtr_win, seed=SEED)

    y_val = np.concatenate([r.y for r in val_runs])
    y_test = np.concatenate([r.y for r in test_runs])

    results_rows = []
    family_rows = []
    stored_test_scores: Dict[Tuple[str, str], List[np.ndarray]] = {}
    stored_taus: Dict[Tuple[str, str], Tuple[float, float]] = {}

    for feat_name, suite, attr in [
        ("Point-wise (8d)", suite_pt, "X_point"),
        ("Mean-15s (8d)", suite_m15, "X_mean15"),
        ("Window-30s (32d)", suite_win, "X_window"),
    ]:
        val_sc_list = [suite.score_all(getattr(r, attr)) for r in val_runs]
        test_sc_list = [suite.score_all(getattr(r, attr)) for r in test_runs]

        for det in ["Robust Z-score", "Mahalanobis (LW)", "Isolation Forest", "LOF (novelty)"]:
            s_val = np.concatenate([d[det] for d in val_sc_list])
            s_test_runs = [d[det] for d in test_sc_list]
            s_test = np.concatenate(s_test_runs)
            stored_test_scores[(feat_name, det)] = s_test_runs

            tau_f1, tau_cost = tune_thresholds(s_val, y_val)
            stored_taus[(feat_name, det)] = (tau_f1, tau_cost)

            for policy, tau in [("Val F1-opt", tau_f1), ("Val Taleb 10:1", tau_cost)]:
                m = evaluate_predictions(y_test, s_test, tau)
                med_delay, ev_rec = detection_delay(test_runs, s_test_runs, tau)
                results_rows.append({
                    "Features": feat_name,
                    "Detector": det,
                    "Threshold_Policy": policy,
                    "Tau": round(tau, 3),
                    "PR_AUC": round(m["PR_AUC"], 3),
                    "ROC_AUC": round(m["ROC_AUC"], 3),
                    "F1": round(m["F1"], 3),
                    "Precision": round(m["Precision"], 3),
                    "Recall": round(m["Recall"], 3),
                    "FAR": round(m["FAR"], 3),
                    "Cost_per_1k": round(m["Cost_per_1k"], 1),
                    "Med_Delay_s": round(med_delay, 1) if not np.isnan(med_delay) else np.nan,
                    "Event_Recall": round(ev_rec, 3),
                })

            # Per-family breakdown at F1-opt threshold
            for cat in ["valve1", "valve2", "other"]:
                idx_cat = [i for i, r in enumerate(test_runs) if r.cat == cat]
                y_c = np.concatenate([test_runs[i].y for i in idx_cat])
                s_c = np.concatenate([s_test_runs[i] for i in idx_cat])
                mc = evaluate_predictions(y_c, s_c, tau_f1)
                family_rows.append({
                    "Features": feat_name,
                    "Detector": det,
                    "Family": cat,
                    "PR_AUC": round(mc["PR_AUC"], 3),
                    "F1": round(mc["F1"], 3),
                    "Recall": round(mc["Recall"], 3),
                    "FAR": round(mc["FAR"], 3),
                })

    res_df = pd.DataFrame(results_rows)
    fam_df = pd.DataFrame(family_rows)
    res_df.to_csv(os.path.join(OUT_DIR, "skab_main_results.csv"), index=False)
    fam_df.to_csv(os.path.join(OUT_DIR, "skab_family_breakdown.csv"), index=False)

    print("\n--- Main Held-Out Test Results (20 Test Runs) ---")
    print(res_df.to_string(index=False))

    # ------------------------------------------------------------------
    # Figures
    # ------------------------------------------------------------------
    # Fig 1: Point-wise vs Mean-15s vs Window-30s PR-AUC & F1 grouped bar chart
    sub_f1 = res_df[res_df["Threshold_Policy"] == "Val F1-opt"]
    dets = ["Robust Z-score", "Mahalanobis (LW)", "Isolation Forest", "LOF (novelty)"]
    x = np.arange(len(dets))
    w = 0.26
    fig, axes = plt.subplots(1, 2, figsize=(11.2, 4.2))
    for ax, metric, title in [
        (axes[0], "PR_AUC", "Held-Out Test PR-AUC: Point vs Compact Mean vs 32d Window"),
        (axes[1], "F1", "Held-Out Test F1 (Val-Tuned): Point vs Compact Mean vs 32d Window"),
    ]:
        v_pt = [sub_f1[(sub_f1["Features"] == "Point-wise (8d)") & (sub_f1["Detector"] == d)][metric].iloc[0] for d in dets]
        v_m15 = [sub_f1[(sub_f1["Features"] == "Mean-15s (8d)") & (sub_f1["Detector"] == d)][metric].iloc[0] for d in dets]
        v_win = [sub_f1[(sub_f1["Features"] == "Window-30s (32d)") & (sub_f1["Detector"] == d)][metric].iloc[0] for d in dets]
        b1 = ax.bar(x - w, v_pt, w, label="Point-wise (8d)", color="#6C8EBF")
        b2 = ax.bar(x, v_m15, w, label="Compact Mean-15s (8d)", color="#27AE60")
        b3 = ax.bar(x + w, v_win, w, label="Full Stats-30s (32d)", color="#C0392B")
        ax.set_xticks(x)
        ax.set_xticklabels(dets, rotation=15, ha="right")
        ax.set_ylim(0, 1.05)
        ax.set_ylabel(metric.replace("_", "-"))
        ax.set_title(title)
        ax.grid(axis="y", alpha=0.3)
        for bars in (b1, b2, b3):
            for bar in bars:
                h = bar.get_height()
                ax.text(bar.get_x() + bar.get_width() / 2, h + 0.015, f"{h:.2f}", ha="center", fontsize=7.5)
    axes[0].legend(frameon=False, loc="lower right", fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(FIG_DIR, "fig1_point_vs_window.png"))
    plt.close(fig)

    # Fig 2: Taleb asymmetric cost comparison (F1-opt vs Cost-opt 10:1) on Mean-15s (8d)
    fig, ax = plt.subplots(figsize=(9.0, 4.0))
    sub_best = res_df[res_df["Features"] == "Mean-15s (8d)"]
    w2 = 0.36
    c_f1 = [sub_best[(sub_best["Threshold_Policy"] == "Val F1-opt") & (sub_best["Detector"] == d)]["Cost_per_1k"].iloc[0] for d in dets]
    c_taleb = [sub_best[(sub_best["Threshold_Policy"] == "Val Taleb 10:1") & (sub_best["Detector"] == d)]["Cost_per_1k"].iloc[0] for d in dets]
    b1 = ax.bar(x - w2 / 2, c_f1, w2, label="F1-optimal threshold", color="#5D6D7E")
    b2 = ax.bar(x + w2 / 2, c_taleb, w2, label="Taleb 10:1 ruin-cost threshold", color="#D35400")
    ax.set_xticks(x)
    ax.set_xticklabels(dets)
    ax.set_ylabel("Expected Asymmetric Cost per 1,000 s (lower is better)")
    ax.set_title("Asymmetric Ruin Cost (C_FN = 10 x C_FP) on Held-Out Test Set (Mean-15s)")
    ax.grid(axis="y", alpha=0.3)
    ax.legend(frameon=False)
    for bars in (b1, b2):
        for bar in bars:
            h = bar.get_height()
            ax.text(bar.get_x() + bar.get_width() / 2, h + 25, f"{h:.0f}", ha="center", fontsize=8.5)
    fig.tight_layout()
    fig.savefig(os.path.join(FIG_DIR, "fig2_taleb_asymmetric_cost.png"))
    plt.close(fig)

    # Fig 3: Example held-out test run timeline (valve1/10.csv) showing Point vs Mean-15s score
    ex_idx = next(i for i, r in enumerate(test_runs) if r.name == "valve1/10.csv")
    ex_run = test_runs[ex_idx]
    best_row = sub_f1[sub_f1["Features"] == "Mean-15s (8d)"].sort_values("PR_AUC", ascending=False).iloc[0]
    best_det = best_row["Detector"]
    sc_pt = stored_test_scores[("Point-wise (8d)", best_det)][ex_idx]
    sc_win = stored_test_scores[("Mean-15s (8d)", best_det)][ex_idx]
    tau_pt = stored_taus[("Point-wise (8d)", best_det)][0]
    tau_win = stored_taus[("Mean-15s (8d)", best_det)][0]

    t = np.arange(len(ex_run.y))
    fig, axes = plt.subplots(3, 1, figsize=(10, 6.2), sharex=True)
    axes[0].plot(t, ex_run.X_point[:, 7], label="Volume Flow Rate (z)", color="#2E86C1", lw=1.0)
    axes[0].plot(t, ex_run.X_point[:, 3], label="Pressure (z)", color="#7D3C98", lw=0.9, alpha=0.8)
    axes[0].fill_between(t, axes[0].get_ylim()[0], axes[0].get_ylim()[1], where=ex_run.y == 1,
                         color="#E74C3C", alpha=0.18, label="Ground-truth fault")
    axes[0].set_title(f"Held-Out Run {ex_run.name}: Standardized Sensors vs {best_det} Scores")
    axes[0].legend(loc="upper right", ncol=3, frameon=False, fontsize=8)
    axes[0].set_ylabel("Startup z")

    axes[1].plot(t, sc_pt, color="#6C8EBF", lw=1.0, label=f"{best_det} (Point-wise 8d)")
    axes[1].axhline(tau_pt, color="black", ls="--", lw=1.0, label=f"Val F1 threshold ({tau_pt:.2f})")
    axes[1].fill_between(t, 0, np.percentile(sc_pt, 99.5) * 1.15, where=ex_run.y == 1, color="#E74C3C", alpha=0.18)
    axes[1].set_ylabel("Point score")
    axes[1].legend(loc="upper right", frameon=False, fontsize=8)

    axes[2].plot(t, sc_win, color="#27AE60", lw=1.1, label=f"{best_det} (Compact Mean-15s 8d)")
    axes[2].axhline(tau_win, color="black", ls="--", lw=1.0, label=f"Val F1 threshold ({tau_win:.2f})")
    axes[2].fill_between(t, 0, np.percentile(sc_win, 99.5) * 1.15, where=ex_run.y == 1, color="#E74C3C", alpha=0.18)
    axes[2].set_ylabel("Window score")
    axes[2].set_xlabel("Time since 100 s startup calibration (seconds)")
    axes[2].legend(loc="upper right", frameon=False, fontsize=8)

    fig.tight_layout()
    fig.savefig(os.path.join(FIG_DIR, "fig3_example_run_timeline.png"))
    plt.close(fig)

    # Fig 4: Fault-family heatmap (PR-AUC by family & detector for Mean-15s)
    piv = fam_df[fam_df["Features"] == "Mean-15s (8d)"].pivot(index="Detector", columns="Family", values="PR_AUC")
    piv = piv.reindex(index=dets, columns=["valve1", "valve2", "other"])
    fig, ax = plt.subplots(figsize=(6.5, 3.6))
    im = ax.imshow(piv.to_numpy(), cmap="YlGnBu", vmin=0.3, vmax=1.0, aspect="auto")
    ax.set_xticks(range(3))
    ax.set_xticklabels(["Valve 1 (inlet)", "Valve 2 (outlet)", "Other (leaks/rotor/cav.)"])
    ax.set_yticks(range(4))
    ax.set_yticklabels(dets)
    for i in range(4):
        for j in range(3):
            v = piv.iloc[i, j]
            ax.text(j, i, f"{v:.3f}", ha="center", va="center",
                    color="white" if v > 0.72 else "black", fontweight="bold")
    ax.set_title("Held-Out Test PR-AUC by Fault Family (Compact Mean-15s)")
    fig.colorbar(im, ax=ax, shrink=0.85, label="PR-AUC")
    fig.tight_layout()
    fig.savefig(os.path.join(FIG_DIR, "fig4_family_heatmap.png"))
    plt.close(fig)

    print("\nSaved all outputs and 4 figures to outputs/ and figures/.")


if __name__ == "__main__":
    main()
