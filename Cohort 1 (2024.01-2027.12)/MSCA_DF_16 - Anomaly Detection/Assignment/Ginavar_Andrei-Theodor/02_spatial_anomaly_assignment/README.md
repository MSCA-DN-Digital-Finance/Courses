# Spatial and Spatio-Temporal Anomaly Detection — Exercises 1–7

**Author:** Andrei-Theodor Ginavar  
**Course:** MSCA DIGITAL Cluj-Napoca Training Week — *Spatial and Spatio-Temporal Anomaly Detection (with Big Data)*  
**Case study:** COVID-19 incidence, vaccination uptake, and socio-economic profile of Romania's 3,181 ATUs (LAU2, 2021; data from Belbe et al., 2021, `https://github.com/stefanacioban/covid_19_spatial_analysis`).

## Structure
- `run_spatial_exercises.py` — End-to-end reproducible Python script solving all 7 exercises (`SEED = 2021`)
- `data/` — `ro_course.gpkg` (3,181 ATUs, simplified geometry) and `ro_course_queen.gal` (Queen contiguity weights)
- `outputs/` — CSV tables for all 7 exercises (`ex1_lisa_permutations.csv` through `ex7_h3_resolution_and_calibration.csv`)
- `figures/` — All 6 maps and analytical plots (`ex1_lisa_permutations.png` through `ex7_h3_far_and_calibration.png`)
- `report/` — LaTeX source and compiled PDF report (`Ginavar_Andrei-Theodor_Spatial_Anomaly_Exercises.pdf`)

## Reproduction Steps
```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python run_spatial_exercises.py
```
Runtime is ~100 seconds on a standard laptop CPU.

## Map from Exercises & Figures to Code
| Exercise | Output CSV(s) | Figure |
|---|---|---|
| Ex 1 (LISA permutations & BH-FDR) | `outputs/ex1_lisa_permutations.csv` | `figures/ex1_lisa_permutations.png` |
| Ex 2 (Weight matrix robustness) | `outputs/ex2_weights_summary.csv`, `outputs/ex2_robust_outliers.csv` | `figures/ex2_weights_robustness_map.png` |
| Ex 3 (EB vs Raw LISA) | `outputs/ex3_eb_lisa_summary.csv`, `outputs/ex3_hl_disappeared_under_eb.csv` | `figures/ex3_eb_vs_raw_lisa.png` |
| Ex 4 (Vaccination model ± `vac_may`) | `outputs/ex4_vaccination_models.csv`, `outputs/ex4_top10_anomalies_*.csv` | `figures/ex4_vaccination_residuals_comparison.png` |
| Ex 5 (Overdispersion `k=5,25,1000` & fixes) | `outputs/ex5_overdispersion_and_fixes.csv` | `figures/ex5_overdispersion_fixes.png` |
| Ex 6 (Prospective surveillance & TTFA) | `outputs/ex6_prospective_surveillance.csv` | `figures/ex6_prospective_ttfa.png` |
| Ex 7 (Big data H3 res 5,6,7 & calibration) | `outputs/ex7_h3_resolution_and_calibration.csv` | `figures/ex7_h3_far_and_calibration.png` |
