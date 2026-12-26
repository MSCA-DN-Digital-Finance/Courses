"""Exercise 5 - Overdispersion and the scan's false alarms in Bucharest, with two fixes.
Runs in a few minutes."""
import pandas as pd
from lab4 import setup, simulate, scan, estimate_k, score, describe

g, xy, nn, B = setup()
buc = int(g["pop"].values.argmax())         # Bucharest
CAP = 200_000                               # fix 1: leave out units above this population
big = g["pop"].values > CAP
print(f"Units above the cap of {CAP:,}: {', '.join(g.loc[big, 'atu'])}\n")

rows = []
for k in (5, 25, 1000):
    Y, truth = simulate(g, xy, k=k)
    k_hat = estimate_k(Y)
    for name, opt in (("Poisson scan", {}), ("population cap", {"exclude": big}),
                      ("overdispersed scan", {"k_nb": k_hat})):
        found, used, null = scan(Y, nn, **opt)
        in_buc = [f for f in found if buc in f["members"]]
        true = [f for f in found if truth[f["members"], f["start"]:f["end"] + 1].mean() > 0.5]
        rows.append({"k": k, "k_hat": round(k_hat, 1), "method": name, "clusters": len(found),
                     "false_clusters": len(found) - len(true), "with_Bucharest": len(in_buc),
                     "max_LLR_Bucharest": round(max([f["LLR"] for f in in_buc], default=0), 1),
                     "A_found": any(truth[f["members"], f["start"]:].any() and f["end"] >= 22 for f in true),
                     "C_found": any(f["end"] in (10, 11) for f in true), **score(used, truth)})
        print(f"k = {k}, {name}\n{describe(found, g).to_string(index=False) if found else 'no significant cluster'}\n")
res = pd.DataFrame(rows)
print(res.to_string(index=False))
res.to_csv("../outputs/ex5_overdispersion.csv", index=False)
