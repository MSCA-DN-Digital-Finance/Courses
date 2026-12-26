"""Exercise 2 - Which spatial outliers survive a different definition of 'neighbour'?"""
import warnings
import numpy as np
import pandas as pd
from esda.moran import Moran, Moran_Local
from libpysal.weights import KNN, DistanceBand
from common import load, fdr

warnings.filterwarnings("ignore")           # k=1 graph is disconnected; only used for distances
PERMS = 9999
g, queen = load()
y = g["inc_w4"].values
c = g.centroid
xy = np.column_stack([c.x, c.y])            # projected coordinates, in metres

d1 = KNN.from_array(xy, k=1)                # distance to the nearest neighbour
gap = max(np.linalg.norm(xy[i] - xy[j[0]]) for i, j in d1.neighbors.items())
band = np.ceil(gap / 1000) * 1000           # smallest whole km with no isolated unit
print(f"Distance band = {band/1000:.0f} km\n")

weights = {"queen": queen, "knn6": KNN.from_array(xy, k=6),
           "knn10": KNN.from_array(xy, k=10),
           "band": DistanceBand.from_array(xy, threshold=band, binary=True, silence_warnings=True)}

labels = np.array(["", "High-High", "Low-High", "Low-Low", "High-Low"])
out = g[["siruta", "atu", "county", "pop", "inc_w4"]].copy()
rows = []
for name, w in weights.items():
    w.transform = "r"
    li = Moran_Local(y, w, permutations=PERMS, seed=42)
    out[name] = np.where(fdr(li.p_sim), labels[li.q], "Not significant")
    rows.append({"W": name, "mean_neighbours": round(w.mean_neighbors, 1),
                 "Moran_I": round(Moran(y, w, permutations=0).I, 3),
                 **{k: (out[name] == k).sum() for k in labels[1:]}})
print(pd.DataFrame(rows).to_string(index=False))

names = list(weights)
is_out = out[names].isin(["High-Low", "Low-High"])
out["times_outlier"] = is_out.sum(axis=1)
found = out[out.times_outlier > 0].sort_values("times_outlier", ascending=False)
print("\nNumber of W (out of 4) under which a unit is an outlier:")
print(found.times_outlier.value_counts().sort_index(ascending=False).to_string())
print("\nRobust outliers (all 4 W):")
print(found[found.times_outlier == 4].to_string(index=False))
found.to_csv("../outputs/ex2_outliers_by_W.csv", index=False)
