"""Exercise 6 - Prospective surveillance: each week uses only the data seen so far."""
import os
import numpy as np
import pandas as pd
from common import OUT
from lab4 import setup, ears, gistar, scan, estimate_k

g, xy, nn, B = setup()
Y = np.load(os.path.join(OUT, "sim_counts.npy"))
truth = np.load(os.path.join(OUT, "sim_truth.npy"))
A = truth[:, 25]                            # units of anomaly A (weeks 22-29)
START, FIRST = 22, 10

flags = {m: np.zeros(Y.shape, bool) for m in ("EARS-like", "Space-time Gi*", "Poisson scan", "Overdispersed scan")}
for t in range(FIRST, Y.shape[1]):
    past = Y[:, :t + 1]                     # nothing after week t is used
    flags["EARS-like"][:, t] = ears(past)[:, t]
    flags["Space-time Gi*"][:, t] = gistar(past, B)[:, t]
    for name, k in (("Poisson scan", None), ("Overdispersed scan", estimate_k(past))):
        found, _, _ = scan(past, nn, k_nb=k, only_last=True, seed=t)
        for f in found:
            flags[name][f["members"], t] = True
    print(f"week {t}: units of A flagged", {m: int(f[A, t].sum()) for m, f in flags.items()})

rows = []
for m, f in flags.items():
    row = {"method": m}
    for need in (1, 3):                     # alarm = at least `need` units of A flagged in a week
        hit = np.where(f[A].sum(0) >= need)[0]
        hit_in = hit[hit >= START]
        row[f"first_alarm_{need}u"] = int(hit_in[0]) if len(hit_in) else None
        row[f"delay_{need}u"] = int(hit_in[0]) - START if len(hit_in) else None
        row[f"false_weeks_before_{need}u"] = int((hit < START).sum())
    row["recall_A"] = round(f[A, START:].mean(), 2)
    row["false_unit_weeks"] = int((f & ~truth).sum())
    row["false_per_week"] = round((f & ~truth).sum() / (Y.shape[1] - FIRST), 1)
    rows.append(row)
res = pd.DataFrame(rows)
print("\n" + res.to_string(index=False))
res.to_csv("../outputs/ex6_time_to_alarm.csv", index=False)
