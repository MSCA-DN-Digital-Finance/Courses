"""Exercise 3 - LISA on Empirical-Bayes rates: which High-Low outliers disappear?"""
import numpy as np
from esda.moran import Moran_Local
from esda.smoothing import Empirical_Bayes
from common import load, fdr

g, w = load()
cases, pop = g["cases_w4"].values, g["pop"].values
g["raw"] = cases / pop * 1000
g["eb"] = Empirical_Bayes(cases, pop).r.ravel() * 1000      # shrinks small units to the mean

for col in ("raw", "eb"):
    li = Moran_Local(g[col].values, w, permutations=9999, seed=42)
    g[f"q_{col}"], g[f"p_{col}"] = li.q, li.p_sim
    g[f"HL_{col}_p05"] = (li.p_sim < 0.05) & (li.q == 4)
    g[f"HL_{col}_fdr"] = fdr(li.p_sim) & (li.q == 4)

print(f"National rate (cases / population): {cases.sum() / pop.sum() * 1000:.2f} per 1,000")
print(f"Mean of the unit rates: raw {g['raw'].mean():.2f}, EB {g['eb'].mean():.2f}")
print(f"Median population of all units: {np.median(pop):,.0f}\n")
for rule in ("p05", "fdr"):
    a, b = g[f"HL_raw_{rule}"], g[f"HL_eb_{rule}"]
    print(f"--- High-Low outliers, rule = {rule}: raw {a.sum()}, EB {b.sum()}")
    for lab, m in (("disappear", a & ~b), ("stay", a & b), ("new", ~a & b)):
        if m.any():
            print(f"  {lab:<10} n = {m.sum():>3}   median population = {g.loc[m, 'pop'].median():,.0f}")
    print()
gone = g[g.HL_raw_p05 & ~g.HL_eb_p05].sort_values("pop")
print("Disappearing units (p < 0.05):")
cols = ["siruta", "atu", "county", "pop", "cases_w4", "raw", "eb", "q_eb", "p_eb"]
print("(q_eb: 1=HH 2=LH 3=LL 4=HL)")
print(gone[cols].round(3).to_string(index=False))
gone[cols].to_csv("../outputs/ex3_disappearing_high_low.csv", index=False)
gone_fdr = g[g.HL_raw_fdr & ~g.HL_eb_fdr].sort_values("pop")
print("\nDisappearing units (FDR):")
print(gone_fdr[cols].round(4).to_string(index=False))
