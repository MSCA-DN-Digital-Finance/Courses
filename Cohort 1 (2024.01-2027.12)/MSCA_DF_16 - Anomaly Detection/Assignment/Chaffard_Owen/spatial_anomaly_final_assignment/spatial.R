# Exercises 1–4. Wave 4 incidence and first-dose vaccination in Romania.
library(sf)
library(spdep)
library(spatialreg)
g <- st_read("data/ro_course.gpkg", quiet = TRUE)
nb <- read.gal("data/ro_course_queen.gal", region.id = as.character(g$siruta))
queen <- nb2listw(nb, style = "W")
stopifnot(identical(attr(nb, "region.id"), as.character(g$siruta)))

# 1. Both decisions use the same set of conditional permutations.
lisa <- function(x, weights, B = 9999) {
  set.seed(42)
  m <- localmoran_perm(x, weights, nsim = B, zero.policy = TRUE)
  p <- m[, "Pr(folded) Sim"]
  quadrant <- as.character(attr(m, "quadr")$mean)
  list(raw = ifelse(p < .05, quadrant, "NS"),
       bh = ifelse(p.adjust(p, "BH") < .05, quadrant, "NS"))
}
outlier <- function(x) x %in% c("High-Low", "Low-High")
counts <- list()
for (B in c(99, 999, 9999)) {
  fit <- lisa(g$inc_w4, queen, B)
  counts[[length(counts)+1]] <- data.frame(
    permutations = B, minimum_p = 1/(B+1),
    significant = sum(fit$raw != "NS"), outliers = sum(outlier(fit$raw)),
    BH_significant = sum(fit$bh != "NS"), BH_outliers = sum(outlier(fit$bh)))
}
write.csv(do.call(rbind, counts), "results/1_permutations.csv", row.names = FALSE)
reference <- fit$bh

# 2. Compare the direction of each outlier across four neighbourhoods.
xy <- st_coordinates(st_centroid(st_geometry(g)))
neighbours <- list(KNN6 = knn2nb(knearneigh(xy, k = 6)),
                   KNN10 = knn2nb(knearneigh(xy, k = 10)),
                   Band25km = dnearneigh(xy, 0, 25000))
classes <- data.frame(Queen = reference)
for (key in names(neighbours)) {
  w <- nb2listw(neighbours[[key]], style = "W")
  classes[[key]] <- lisa(g$inc_w4, w)$bh
}
print(sapply(classes, function(x) sum(outlier(x))))
robust <- outlier(reference) & apply(classes, 1, function(x) length(unique(x)) == 1)
places <- data.frame(unit = g$atu, county = g$county)
write.csv(cbind(places, classes)[robust, ], "results/2_robust.csv", row.names = FALSE)

# 3. Global empirical Bayes estimates from the reconstructed counts.
eb <- EBest(g$cases_w4, g$pop)$estmm * 1000
smoothed <- lisa(eb, queen)$bh
lost <- reference == "High-Low" & smoothed != "High-Low"
changes <- data.frame(places, population = g$pop, raw = g$inc_w4, eb, after = smoothed)
write.csv(changes[lost, ], "results/3_lost_HL.csv", row.names = FALSE)
print(c(raw_mean = mean(g$inc_w4), EB_mean = mean(eb)))

# 4. Fit both spatial lag models by two-stage least squares.
g$log_density <- log1p(g$density)
base <- vac_oct ~ elderly + poverty + low_edu + log_density + doctors +
  neoprot + roma + migration + remote + core_city + periurban
get_z <- function(formula) {
  fit <- stsls(formula, data = g, listw = queen, zero.policy = TRUE)
  as.numeric(scale(residuals(fit)))
}
z0 <- get_z(base)
z1 <- get_z(update(base, . ~ . + vac_may))
print(table(before = abs(z0) > 3, after = abs(z1) > 3))
flagged <- data.frame(places, May = g$vac_may, October = g$vac_oct,
                      z_base = z0, z_with_May = z1)
write.csv(flagged[abs(z0) > 3 | abs(z1) > 3, ], "results/4_residuals.csv", row.names = FALSE)

# Figure 1. The panels have separate scales for all discoveries and HL/LH only.
d <- read.csv("results/1_permutations.csv")
png("results/permutations.png", width = 1800, height = 425, res = 240)
par(mar = rep(0, 4), xaxs = "i", yaxs = "i")
plot.new()
plot.window(c(0, 100), c(0, 23))
ink <- "#183e62"
accent <- "#ad4518"
text(1, 21, "Permutations", adj = 0, font = 2)
text(22, 21, "All significant units", adj = 0, font = 2)
text(62, 21, "HL / LH outliers", adj = 0, font = 2)
y <- c(16.5, 10.5, 4.5)
text(1, y, format(d$permutations, big.mark = ",", trim = TRUE), adj = 0)
panel <- function(x, raw, adjusted) {
  values <- c(raw, adjusted)
  row <- c(y + 1.2, y - 1.2)
  end <- x + 30 * values / max(values)
  rect(x, row - .85, end, row + .85, col = rep(c(ink, accent), each = 3), border = NA)
  text(end + 1, row, values, adj = 0, cex = .94)
}
panel(22, d$significant, d$BH_significant)
panel(62, d$outliers, d$BH_outliers)
dev.off()
