"""Exercise 7 - Streaming detection on 2.9M events at H3 resolutions 5, 6 and 7.

Follows the Lab 5 design (slide 47 and 05_spatial_big_data.R): EWMA baseline per cell,
national level ratio, space-time Gi* on the H3 k-ring. Events are spread at random inside
each ATU. The Parquet / DuckDB storage step is skipped: it does not affect the statistics.
"""
import os
import h3
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import scipy.sparse as sp
import shapely
from pyproj import Transformer
from scipy.stats import norm
from common import load, OUT, FIG

SCALE, WARM, ALPHA, T = 10, 8, 0.15, 30     # events per case, warm-up weeks, EWMA weight
TARGET, CALIB = 0.001, slice(8, 16)         # at most 0.1% alarms in weeks 8-15
rng = np.random.default_rng(2021)

g, _ = load()
Y = np.load(os.path.join(OUT, "sim_counts.npy")) * SCALE
truth = np.load(os.path.join(OUT, "sim_truth.npy"))
A = truth[:, 25]


def sample(poly, k):
    """k random points inside a polygon (rejection sampling in its bounding box)."""
    shapely.prepare(poly)
    x0, y0, x1, y1 = poly.bounds
    got, n = [], 0
    while n < k:
        m = int((k - n) * 2.5) + 20
        p = np.column_stack([rng.uniform(x0, x1, m), rng.uniform(y0, y1, m)])
        p = p[shapely.contains_xy(poly, p[:, 0], p[:, 1])]
        got.append(p)
        n += len(p)
    return np.concatenate(got)[:k] if got else np.zeros((0, 2))


xy = np.concatenate([sample(p, k) for p, k in zip(g.geometry, Y.sum(1))])
unit = np.repeat(np.arange(len(g)), Y.sum(1))
week = np.repeat(np.tile(np.arange(T), len(g)), Y.ravel())
lon, lat = Transformer.from_crs(g.crs, 4326, always_xy=True).transform(xy[:, 0], xy[:, 1])
print(f"{len(xy):,} events")


def stream(N, B):
    """Week-by-week z-scores; the state is one mean and one variance per cell."""
    n = len(N)
    mu, var, prev, Z = np.zeros(n), np.ones(n), np.zeros(n), np.zeros((n, T))
    k = 2 * np.asarray(B.sum(1)).ravel()
    for t in range(T):
        y = N[:, t].astype(float)
        if t >= WARM:
            lev = y.sum() / mu.sum()
            r = (y - lev * mu) / np.sqrt(np.maximum(lev * var, SCALE * lev * mu + 1))
            v = np.r_[r, prev]
            Z[:, t] = (B @ r + B @ prev - v.mean() * k) / (v.std() * np.sqrt((2 * n * k - k**2) / (2 * n - 1)))
            prev = r
        d = y - mu
        if t == 0:
            mu, var = y, np.maximum(y, 1)
        else:
            mu, var = mu + ALPHA * d, (1 - ALPHA) * (var + ALPHA * d**2)
    return Z


rows = []
for res in (5, 6, 7):
    ids = np.array([h3.latlng_to_cell(a, b, res) for a, b in zip(lat, lon)])
    cells, inv = np.unique(ids, return_inverse=True)
    n = len(cells)
    N = np.bincount(inv * T + week, minlength=n * T).reshape(n, T)
    pos = {c: i for i, c in enumerate(cells)}
    ij = [(i, pos[d]) for i, c in enumerate(cells) for d in h3.grid_disk(c, 1) if d in pos]
    i, j = np.array(ij).T
    B = sp.csr_matrix((np.ones(len(i)), (i, j)), shape=(n, n))
    Z = stream(N, B)
    inA = np.bincount(inv, weights=A[unit], minlength=n) > 0.5 * N.sum(1)   # mostly cluster A events
    calib = np.quantile(Z[:, CALIB], 1 - TARGET, method="higher")
    # weeks 8-15 also contain anomalies B and C: a second threshold leaves their units out
    BC = truth.any(1) & ~A
    quiet = np.bincount(inv, weights=BC[unit], minlength=n) == 0
    calib_q = np.quantile(Z[quiet][:, CALIB], 1 - TARGET, method="higher")
    for rule, z in (("fixed p<0.001", norm.ppf(0.999)), ("calibrated", calib), ("calibrated, no B/C", calib_q)):
        al = Z > z
        hit = np.where(al[inA, 22:].any(0))[0]
        other = al[~inA, WARM:]
        rows.append({"res": res, "km2": round(np.mean([h3.cell_area(c) for c in cells[::20]]), 1), "cells": n,
                     "rule": rule, "z_threshold": round(z, 2),
                     "alarms_outside_A": int(other.sum()), "false_rate_%": round(100 * other.mean(), 2),
                     "false_rate_wk16-29_%": round(100 * al[~inA, 16:].mean(), 2),
                     "A_cells": int(inA.sum()), "A_first_alarm": int(hit[0]) + 22 if len(hit) else None,
                     "A_recall": round(al[inA, 22:].mean(), 2)})
    print(f"resolution {res} done")

out = pd.DataFrame(rows)
print("\n" + out.to_string(index=False))
out.to_csv(os.path.join(OUT, "ex7_resolution.csv"), index=False)

fig, ax = plt.subplots(figsize=(6.5, 4.2))
for (rule, d), c in zip(out.groupby("rule", sort=False), ("#C0392B", "#2E6DB4", "#E67E22")):
    ax.plot(d["km2"], d["false_rate_%"], "o-", color=c, label=rule)
ax.axhline(0.1, color="#888888", ls="--", lw=1, label="nominal 0.1%")
atu = g.area.median() / 1e6
ax.axvline(atu, color="#888888", ls=":", lw=1, label=f"median ATU ({atu:.0f} km²)")
ax.set(xscale="log", ylim=(0, None), xlabel="H3 cell area (km², log scale)", ylabel="Cell-weeks with alarm outside A (%)",
       title="False-alarm rate against cell size")
ax.legend(frameon=False, fontsize=8)
fig.tight_layout()
fig.savefig(os.path.join(FIG, "ex7_false_alarms.png"), dpi=170)
