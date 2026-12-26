"""Exercise 1 - LISA with 99 / 999 / 9,999 permutations, with and without FDR."""
import pandas as pd
from esda.moran import Moran, Moran_Local
from common import load, fdr

g, w = load()
y = g["inc_w4"].values                      # incidence on 20.10.2021

mi = Moran(y, w, permutations=999)
print(f"Global Moran's I = {mi.I:.3f}, p = {mi.p_sim:.3f}\n")

rows = []
for perms in (99, 999, 9999):
    li = Moran_Local(y, w, permutations=perms, seed=42)
    raw, adj = li.p_sim < 0.05, fdr(li.p_sim)
    outlier = (li.q == 2) | (li.q == 4)     # 1=HH 2=LH 3=LL 4=HL
    rows.append({"permutations": perms, "min_p": li.p_sim.min(),
                 "units_at_min_p": (li.p_sim == li.p_sim.min()).sum(),
                 "significant_raw": raw.sum(), "significant_FDR": adj.sum(),
                 "outliers_raw": (raw & outlier).sum(),
                 "outliers_FDR": (adj & outlier).sum()})
res = pd.DataFrame(rows)
print(res.to_string(index=False))
res.to_csv("../outputs/ex1_permutations.csv", index=False)
print("\nExpected false positives without correction:", round(0.05 * len(g)))
