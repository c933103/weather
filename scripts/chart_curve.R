# Range-preserving C1 piecewise cubic for daily extrema.
# PCHIP-style weighted harmonic slopes; explicitly zero at turns/plateaus.
# A conservative Bezier control-point limiter guarantees segment monotonicity
# even for highly asymmetric slopes. No invented extrema, no extrapolation.
bounded_curve <- function(px, py) {
  n <- length(px)
  stopifnot(n >= 1L, length(py) == n, all(is.finite(px)),
            all(is.finite(py)), all(diff(px) > 0))
  if (n == 1L) return(function(grid) rep(py[1], length(grid)))
  h <- diff(px)
  delta <- diff(py) / h
  m <- numeric(n)
  m[1] <- delta[1]
  m[n] <- delta[n - 1L]
  if (n > 2L) for (i in 2:(n - 1L)) {
    a <- delta[i - 1L]; b <- delta[i]
    if (a != 0 && b != 0 && sign(a) == sign(b)) {
      w1 <- 2 * h[i] + h[i - 1L]
      w2 <- h[i] + 2 * h[i - 1L]
      m[i] <- (w1 + w2) / (w1 / a + w2 / b)
    }
  }
  # Each segment's two internal Bezier controls must be ordered between
  # its endpoints. Only reduce slopes, preserving already-limited segments
  # and the same derivative on both sides of each interior knot.
  for (i in seq_along(delta)) {
    if (delta[i] == 0) {
      m[i] <- 0; m[i + 1L] <- 0
    } else {
      a <- m[i] / delta[i]; b <- m[i + 1L] / delta[i]
      stopifnot(a >= 0, b >= 0)
      if (a + b > 3) {
        f <- 3 / (a + b)
        m[i] <- f * m[i]; m[i + 1L] <- f * m[i + 1L]
      }
    }
  }
  function(grid) {
    stopifnot(all(is.finite(grid)))
    x <- pmin(pmax(grid, px[1]), px[n])
    i <- findInterval(x, px, rightmost.closed = TRUE, all.inside = TRUE)
    t <- (x - px[i]) / h[i]
    a <- py[i]; b <- a + h[i] * m[i] / 3
    d <- py[i + 1L]; c <- d - h[i] * m[i + 1L] / 3
    # Bernstein form: convex combination of bounded control points.
    v <- (1-t)^3*a + 3*(1-t)^2*t*b + 3*(1-t)*t^2*c + t^3*d
    lo <- pmin(a, d); hi <- pmax(a, d)
    tol <- 1e-10 * pmax(1, abs(lo), abs(hi))
    if (any(!is.finite(v) | v < lo - tol | v > hi + tol))
      stop('Interpolated daily-extrema curve escaped its adjacent extrema')
    # Only floating-point roundoff is removed, not a real overshoot.
    pmin(pmax(v, lo), hi)
  }
}

# Include every original knot in the sampled drawing, not just the regular grid.
curve_grid <- function(px, n_min = 60L) {
  n <- max(n_min, as.integer((tail(px, 1) - px[1]) * 60))
  sort(unique(c(seq(px[1], tail(px, 1), length.out = n), px)))
}
