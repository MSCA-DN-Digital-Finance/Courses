"""Exercise 4 - Vaccination model with and without the temporal lag vac_may."""
import warnings
import numpy as np
import pandas as pd
from esda.moran import Moran
from spreg import OLS, GM_Lag
from common import load

# Slide 30 names 11 of its 13 covariates. Adding roma and migration reproduces the
# slide's results (R2 0.53, rho 0.37, residual Moran's I 0.43 and 0.19).
X = ["low_edu", "ref_yes", "poverty", "neoprot", "log_density", "doctors", "periurban",
     "core_city", "remote", "elderly", "living", "roma", "migration"]

warnings.filterwarnings("ignore")           # harmless numerical warning from spreg
g, w = load()
g["log_density"] = np.log(g["density"])
y = g[["vac_oct"]].values

rows = []
for name, xs in (("base", X), ("with_vac_may", X + ["vac_may"])):
    ols = OLS(y, g[xs].values, name_x=xs)
    sar = GM_Lag(y, g[xs].values, w=w, name_x=xs)
    u = sar.u.ravel()
    g[f"z_{name}"] = (u - u.mean()) / u.std()
    rows.append({"model": name, "OLS_R2": round(ols.r2, 3),
                 "Moran_OLS_resid": round(Moran(ols.u.ravel(), w, permutations=0).I, 3),
                 "SAR_rho": round(float(sar.betas[-1, 0]), 3),
                 "SAR_pseudoR2": round(sar.pr2, 3),
                 "Moran_SAR_resid": round(Moran(u, w, permutations=0).I, 3),
                 "resid_SD": round(u.std(), 2),
                 "n_|z|>3": int((abs(g[f"z_{name}"]) > 3).sum())})
print(pd.DataFrame(rows).to_string(index=False))
print("coefficient of vac_may (SAR):", round(float(sar.betas[len(X) + 1, 0]), 3))

a, b = abs(g.z_base) > 3, abs(g.z_with_vac_may) > 3
print(f"\nAnomalies in both models: {(a & b).sum()} | only base: {(a & ~b).sum()} | only with vac_may: {(~a & b).sum()}")
cols = ["atu", "county", "pop", "vac_may", "vac_oct", "vac_change", "z_base", "z_with_vac_may"]
for name in ("z_base", "z_with_vac_may"):
    top = g.loc[g[name].abs().sort_values(ascending=False).index[:10], cols]
    print(f"\nTop 10 by |{name}|"); print(top.round(2).to_string(index=False))
g.loc[a | b, cols].to_csv("../outputs/ex4_residual_anomalies.csv", index=False)
