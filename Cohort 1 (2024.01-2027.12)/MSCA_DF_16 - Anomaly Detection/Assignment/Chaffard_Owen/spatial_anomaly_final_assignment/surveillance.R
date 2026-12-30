# Exercises 5 and 6. Reconstruct the Lab 4 experiment from slides 37–40.
library(sf)
library(spdep)
g <- st_read("data/ro_course.gpkg", quiet = TRUE)
nb <- read.gal("data/ro_course_queen.gal", region.id = as.character(g$siruta))
n <- nrow(g)
xy <- st_coordinates(st_centroid(st_geometry(g)))
nearest <- t(apply(as.matrix(dist(xy)), 1, order))[, 1:40]
A <- nearest[match("Vaslui", g$atu), 1:30]
B <- which(g$county == "Teleorman" & g$pop < 5000)[1]
C <- nearest[match("Cluj-Napoca", g$atu), ]
bucharest <- which.max(g$pop)
rr <- EBest(g$cases_w4, g$pop)$estmm / (sum(g$cases_w4) / sum(g$pop))
season <- 1 + .6 * sin(seq(0, 1.6*pi, length.out = 30))
mu <- outer(g$pop * rr * .4 / 1000, season)
shock <- matrix(1, n, 30)
shock[A, 23:30] <- 1.8   # R column 23 is week 22
shock[B, 16] <- 6
shock[C, 11:12] <- 1.6
simulate_counts <- function(k) {
  set.seed(2021)
  matrix(rnbinom(length(mu), size = k, mu = mu * shock), n, 30)
}

# Each row of W sums counts over a candidate circle (including its centre).
sizes <- c(1, 5, 10, 20, 30, 40)
members <- do.call(c, lapply(sizes, function(k) {
  lapply(seq_len(n), function(i) nearest[i, seq_len(k)])
}))
W <- Matrix::sparseMatrix(i = rep(seq_along(members), lengths(members)),
                          j = unlist(members), x = 1, dims = c(length(members), n))

# Keep the highest one-sided log likelihood ratio per circle.
scores <- function(y, current) {
  Tn <- ncol(y)
  total <- sum(y)
  counts <- as.matrix(W %*% y)
  spatial <- rowSums(counts)
  temporal <- colSums(y)
  best <- numeric(nrow(W))
  start <- end <- integer(nrow(W))
  for (duration in 1:min(8, Tn)) {
    ends <- if (current) Tn else duration:Tn
    for (t in ends) {
      weeks <- (t-duration+1):t
      observed <- rowSums(counts[, weeks, drop = FALSE])
      expected <- spatial * sum(temporal[weeks]) / total
      i <- which(observed > expected)
      a <- observed[i]
      b <- expected[i]
      llr <- a * log(a/b) + (total-a) * log((total-a)/(total-b))
      improve <- llr > best[i]
      j <- i[improve]
      best[j] <- llr[improve]
      start[j] <- weeks[1]
      end[j] <- t
    }
  }
  list(value = best, start = start, end = end)
}

scan_alarms <- function(y, current = FALSE, nb_size = NULL) {
  fit <- scores(y, current)
  null <- replicate(99, {
    # Fixed margins under permutation, or a no-outbreak NB panel.
    simulated <- if (is.null(nb_size)) {
      r2dtable(1, rowSums(y), colSums(y))[[1]]
    } else {
      matrix(rnbinom(length(y), size = nb_size, mu = mu), n, 30)
    }
    max(scores(simulated, current)$value)
  })
  flags <- matrix(FALSE, n, ncol(y))
  accepted <- 0L
  for (i in order(fit$value, decreasing = TRUE)) {
    p <- (1 + sum(null >= fit$value[i])) / (length(null) + 1)
    if (p > .05 || accepted == 5L || fit$value[i] <= 0) break
    units <- members[[i]]
    weeks <- fit$start[i]:fit$end[i]
    if (any(flags[units, weeks])) next
    flags[units, weeks] <- TRUE
    accepted <- accepted + 1L
  }
  flags
}

# 5. The same simulated panel is assessed against two null models.
comparison <- list()
for (k in c(5, 1000)) {
  y <- simulate_counts(k)
  for (method in c("Permutation", "NB bootstrap")) {
    set.seed(42)
    flags <- scan_alarms(y, nb_size = if (method == "NB bootstrap") k else NULL)
    false <- flags & shock == 1
    comparison[[length(comparison)+1]] <- data.frame(
      k, method, Bucharest_false_weeks = sum(false[bucharest, ]),
      all_false_unit_weeks = sum(false), recall_A = mean(flags[A, 23:30]))
    message("Completed k = ", k, ", ", method)
  }
}
write.csv(do.call(rbind, comparison), "results/5_dispersion.csv", row.names = FALSE)

# 6. Compute all three detectors at the end of each observed prefix.
weights <- nb2listw(include.self(nb), style = "B")
degree <- 2 * (card(nb) + 1)
gi_now <- function(y) {
  weeks <- (ncol(y)-1):ncol(y)
  expected <- outer(rowSums(y), colSums(y)[weeks]) / sum(y)
  r <- (y[, weeks] - expected) / sqrt(pmax(expected, 1))
  local <- lag.listw(weights, r[, 1]) + lag.listw(weights, r[, 2])
  denom <- sd(c(r)) * sqrt(degree * (2*n - degree) / (2*n - 1))
  (local - mean(r) * degree) / denom > qnorm(.999)
}
panel <- simulate_counts(25)
weekly <- lapply(11:30, function(t) {
  y <- panel[, seq_len(t), drop = FALSE]
  history <- y[, (t-10):(t-3)]
  ears <- (y[, t] - rowMeans(history)) / pmax(apply(history, 1, sd), 1) > 3
  gi <- gi_now(y)
  set.seed(100+t)
  scan <- scan_alarms(y, current = TRUE)[, t]
  data.frame(week = t-1, EARS = sum(ears[A]), Gi = sum(gi[A]), Scan = sum(scan[A]))
})
weekly <- do.call(rbind, weekly)
write.csv(weekly, "results/6_weekly_alarms_in_A.csv", row.names = FALSE)
print(sapply(weekly[-1], function(x) {
  hits <- weekly$week[weekly$week >= 22 & x > 0]
  c(first_week = hits[1], delay = hits[1] - 22, earlier_weeks = sum(x[weekly$week < 22] > 0))
}))

# Figure 2. A blank cell denotes zero alarms among the 30 municipalities.
d <- read.csv("results/6_weekly_alarms_in_A.csv")
png("results/weekly_alarms.png", width = 1800, height = 365, res = 240)
par(mar = rep(0, 4), xaxs = "i", yaxs = "i")
plot.new()
plot.window(c(6.6, 29.6), c(.35, 5.05))
text(6.7, 3:1, c("EARS", "Gi*", "Scan"), adj = 0, font = 2)
text(6.7, 3.95, "Week", adj = 0)
text(d$week, 3.95, d$week, cex = .9)
text(c(15.5, 25.5), 4.72, c("Before outbreak", "Outbreak A"), font = 2,
     col = c("#445361", "#ad4518"))
for (i in 1:3) {
  count <- d[[i+1]]
  y <- 4-i
  shade <- ifelse(count == 0, "#f1f3f5", ifelse(count < 10, "#c2d9e8",
                  ifelse(count < 20, "#6194b7", "#183e62")))
  rect(d$week-.48, y-.47, d$week+.48, y+.47, col = shade, border = NA)
  text(d$week, y, ifelse(count == 0, "", count), col = ifelse(count >= 20, "white", "black"))
}
segments(21.5, .47, 21.5, 4.4, col = "#ad4518", lwd = 3)
dev.off()
