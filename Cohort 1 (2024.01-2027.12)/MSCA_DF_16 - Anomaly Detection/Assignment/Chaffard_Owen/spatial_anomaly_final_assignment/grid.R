# Exercise 7. Use the same Lab 5 point sample at all three H3 resolutions.
library(sf)
library(spdep)
library(data.table)
library(h3jsr)
g <- st_read("data/ro_course.gpkg", quiet = TRUE)
set.seed(2021)
n <- nrow(g)
xy <- st_coordinates(st_centroid(st_geometry(g)))
A <- order(as.matrix(dist(xy))[match("Vaslui", g$atu), ])[1:30]
rr <- EBest(g$cases_w4, g$pop)$estmm / (sum(g$cases_w4) / sum(g$pop))
mu <- outer(g$pop * rr * .4 / 1000, 1 + .6*sin(seq(0, 1.6*pi, length.out = 30)))
mu[A, 23:30] <- 1.8 * mu[A, 23:30]
counts <- 2 * matrix(rnbinom(n*30, size = 25, mu = mu), n, 30)

# Sample uniformly within each polygon by rejection, as in the R lab.
sample_unit <- function(poly, size) {
  box <- st_bbox(poly)
  out <- matrix(numeric(), 0, 2)
  while (nrow(out) < size) {
    m <- ceiling((size - nrow(out))*2.5) + 20
    candidates <- cbind(runif(m, box[1], box[3]), runif(m, box[2], box[4]))
    points <- st_as_sf(as.data.frame(candidates), coords = 1:2, crs = st_crs(poly))
    inside <- lengths(st_intersects(points, poly)) > 0
    out <- rbind(out, candidates[inside, , drop = FALSE])
  }
  out[seq_len(size), , drop = FALSE]
}
geometry <- st_geometry(g)
coords <- do.call(rbind, lapply(seq_len(n), function(i) {
  sample_unit(geometry[i], sum(counts[i, ]))
}))
points <- st_transform(st_as_sf(as.data.frame(coords), coords = 1:2, crs = st_crs(g)), 4326)
events <- data.table(in_A = rep(seq_len(n) %in% A, rowSums(counts)),
                     week = unlist(lapply(seq_len(n), function(i) rep(1:30, counts[i, ]))))

# Two-week Gi* from the current residual and the previous week's residual.
# Update each cell's moving baseline only after scoring the current week.
stream <- function(y, W) {
  m <- nrow(y)
  level <- previous <- numeric(m)
  variance <- rep(1, m)
  z <- matrix(0, m, 30)
  k <- 2 * Matrix::rowSums(W)
  denom <- sqrt(k * (2*m-k) / (2*m-1))
  for (t in 1:30) {
    now <- y[, t]
    if (t > 8) {
      scale_t <- sum(now) / max(sum(level), 1)
      r <- (now - scale_t*level) / sqrt(pmax(scale_t*variance, 2*scale_t*level + 1))
      v <- c(r, previous)
      z[, t] <- (as.numeric(W %*% (r+previous)) - mean(v)*k) / (sd(v)*denom)
      previous <- r
    }
    delta <- now - level
    level <- if (t == 1) now else level + .15*delta
    variance <- if (t == 1) pmax(now, 1) else .85*(variance + .15*delta^2)
  }
  z
}

evaluate <- function(res) {
  cell <- point_to_cell(points, res = res, simple = TRUE)
  cells <- sort(unique(cell))
  m <- length(cells)
  disks <- get_disk(cells, ring_size = 1, simple = TRUE)
  index <- match(unlist(disks), cells)
  rows <- rep(seq_len(m), lengths(disks))
  keep <- !is.na(index)
  W <- Matrix::sparseMatrix(i = rows[keep],
                            j = index[keep], x = 1, dims = c(m,m))
  events[, id := match(cell, cells)]
  totals <- events[, .N, by = .(id, week)]
  y <- matrix(0, m, 30)
  y[cbind(totals$id, totals$week)] <- totals$N
  z <- stream(y, W)
  share <- events[, .(fraction = mean(in_A)), by = id][order(id)]$fraction
  target <- which(share > .5)
  outside <- which(share == 0)
  cutoff <- max(qnorm(.999), quantile(z[, 9:16], .999, type = 1))
  fixed <- z > qnorm(.999)
  tuned <- z > cutoff
  first <- function(alarm) {
    hit <- colSums(alarm[target, 23:30, drop = FALSE]) > 0
    which(hit)[1] + 21
  }
  data.frame(res, area_km2 = mean(cell_area(cells, units = "km2")),
             A_cells = length(target), threshold = cutoff,
             calibration_rate = mean(tuned[, 9:16]),
             false_rate_8_29 = mean(fixed[outside, 9:30]),
             false_rate_16_29 = mean(fixed[outside, 17:30]),
             tuned_rate_16_29 = mean(tuned[outside, 17:30]),
             recall_A = mean(fixed[target, 23:30]), tuned_recall_A = mean(tuned[target, 23:30]),
             first_A = first(fixed), tuned_first_A = first(tuned))
}
d <- rbindlist(lapply(5:7, evaluate))
stopifnot(all(d$calibration_rate <= .001))
write.csv(d, "results/7_resolution.csv", row.names = FALSE)

# Both curves use the same held-out weeks and the same negative cells.
png("results/false_alarms.png", width = 1650, height = 750, res = 190)
par(mar = c(4, 4.3, .7, .8), mgp = c(2.5, .7, 0), las = 1, bty = "l")
plot(d$area_km2, 100*d$false_rate_16_29, type = "n", log = "x", xaxt = "n",
     xlim = c(3.2, 430), ylim = c(0, 1.6), xlab = "Mean cell area (km², logarithmic scale)",
     ylab = "False alarms (%)")
axis(1, at = d$area_km2, labels = sprintf("%.1f (H3 %d)", d$area_km2, d$res))
abline(h = seq(0, 1.5, .5), col = "grey90")
cols <- c("#183e62", "#ad4518")
lines(d$area_km2, 100*d$false_rate_16_29, type = "o", lwd = 2, col = cols[1], pch = 16)
lines(d$area_km2, 100*d$tuned_rate_16_29, type = "o", lwd = 2, col = cols[2], lty = 2, pch = 17)
legend("topright", c("Fixed threshold", "Calibrated threshold"), col = cols,
       lty = 1:2, pch = 16:17, lwd = 2, bty = "n")
dev.off()
