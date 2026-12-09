"""The plotted curves must never invent a colder low or hotter high."""
import os
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parent.parent
RSCRIPT = os.environ.get("WEATHER_RSCRIPT", "Rscript")


class TestBoundedChartCurve(unittest.TestCase):
    @unittest.skipUnless(shutil.which(RSCRIPT), "Rscript not installed")
    def test_production_curve_is_bounded_monotone_and_hits_knots(self):
        code = r'''
source("scripts/chart_curve.R")
check <- function(x, y) {
  f <- bounded_curve(x, y)
  stopifnot(isTRUE(all.equal(f(x), y, tolerance=1e-12)))
  stopifnot(f(x[1]-1) == y[1], f(tail(x,1)+1) == tail(y,1))
  g <- curve_grid(x)
  stopifnot(all(x %in% g))
  if (length(x) < 2) return(invisible(NULL))
  for (i in seq_len(length(x)-1L)) {
    v <- f(seq(x[i], x[i+1L], length.out=1001))
    lo <- min(y[i], y[i+1L]); hi <- max(y[i], y[i+1L])
    stopifnot(all(v >= lo-1e-10), all(v <= hi+1e-10))
    if (y[i+1L] >= y[i]) stopifnot(all(diff(v) >= -1e-10))
    else stopifnot(all(diff(v) <= 1e-10))
  }
}
# 10 Dec 2026 Hong Kong IFS night lows, from the original plotted points.
# Old monoH.FC invented a lower point between 19/20 and 20/21 Dec.
check(seq(0.5, 13.5), c(15.3,15.7,20.2,17.3,17.1,20,16.3,20,20.4,9.3,7.7,14.7,16.5,12.2))
check(0:13, c(21.3,18.1,21.5,24.2,24.8,21.1,21.4,23.2,20.7,22.6,15.9,17.3,19.7,20.7))
check(0:5, c(18,18,17,17,20,20))
check(c(0,0.3,1.1,4,9), c(0,-12,-11.9,20,20))
check(0:1, c(2,1))
check(0, 2)
set.seed(20261210)
for (i in seq_len(100)) {
  x <- cumsum(runif(14,0.1,3))
  y <- round(rnorm(14,15,8),1)
  check(x,y)
}
'''
        subprocess.run([RSCRIPT, "-e", code], cwd=ROOT, check=True,
                       capture_output=True, text=True, timeout=90)
