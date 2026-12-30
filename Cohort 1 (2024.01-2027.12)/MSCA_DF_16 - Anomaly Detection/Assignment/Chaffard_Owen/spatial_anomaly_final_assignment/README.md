# Spatial anomaly detection in Romania

Owen Chaffard

[report.pdf](report.pdf) answers the seven README exercises. The numbered CSVs in [results](results/) correspond to those questions. Figure 1 compares LISA counts before and after BH adjustment. Figure 2 shows when each detector flagged municipalities in outbreak A. Figure 3 compares false alarms across H3 cell sizes before and after calibration.

To reproduce the results, run the three scripts from this folder in an R environment with sf, spdep, spatialreg, Matrix, data.table and h3jsr. The original analysis used R 4.5.3.

```sh
Rscript spatial.R        # 1–4, incidence, vaccination and Figure 1
Rscript surveillance.R   # 5–6, overdispersion, detection delay and Figure 2
Rscript grid.R           # 7, H3 calibration and Figure 3
```

The scripts run independently. The simulation weeks are numbered 0–29. The LaTeX source can be compiled with `tectonic report.tex` using DejaVu Serif.

The prepared data and Queen weights come from the [Romanian municipal data](https://github.com/stefanacioban/covid_19_spatial_analysis). The [data licence and references](data/LICENSE_DATA.txt) apply. The model and surveillance code follow the course slides because the original Lab 2 and Lab 4 scripts were unavailable.
