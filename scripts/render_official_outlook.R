#!/usr/bin/env Rscript
# Match the IFS/AIFS single-panel temperature chart. No mixing of windows.
suppressPackageStartupMessages({
  library(ggplot2); library(jsonlite); library(grid); library(ragg); library(svglite); library(png)
})
args <- commandArgs(trailingOnly=TRUE)
script_arg <- grep('^--file=', commandArgs(trailingOnly=FALSE), value=TRUE)
script_dir <- dirname(sub('^--file=', '', script_arg[1]))
source(file.path(script_dir, 'chart_curve.R'))
assets_dir <- file.path(script_dir,'assets','emoji')
d <- fromJSON(args[1], simplifyDataFrame=TRUE)
p <- as.data.frame(d$points)
a <- as.data.frame(d$annotations)
stations <- c("東京（JMA）", "香港（HKO）")
colors <- setNames(c("#1F77B4", "#FF7F0E"), stations)
FONT <- "Noto Sans CJK JP"
n_days <- length(d$dates)
stopifnot(n_days == 14L, all(p$station %in% stations),
          all(p$kind %in% c("high","low")), all(is.finite(p$value)),
          all(is.finite(p$plot_x)))
p$day_index <- p$x
p$x <- p$plot_x
p$station <- factor(p$station,levels=stations)
p$series <- paste0(p$station, ifelse(p$kind=="high"," 最高"," 最低"))
p$method <- factor(p$method, levels=c("daily","official_5day","guidance_5day"))
if (!"lower" %in% names(p)) p$lower <- NA_real_
if (!"upper" %in% names(p)) p$upper <- NA_real_
p$lower <- as.numeric(p$lower)
p$upper <- as.numeric(p$upper)
p <- p[order(p$day_index),,drop=FALSE]
groups <- split(p,p$group)
line_rows <- list()
for (g in groups) {
  if (nrow(g)<2L) next
  xs <- curve_grid(g$x)
  line_rows[[length(line_rows)+1L]] <- data.frame(
    x=xs, y=bounded_curve(g$x,g$value)(xs), series=g$series[1], group=g$group[1])
}
lines <- if(length(line_rows)) do.call(rbind,line_rows) else
  data.frame(x=numeric(),y=numeric(),series=character(),group=character())

# Use the exact same curves for the high-low fill. Pair only dates
# belonging to contiguous groups of the same station and forecast method.
ribbon_rows <- list()
for (station in stations) {
  for (method in levels(p$method)) {
    hi <- Filter(function(g) as.character(g$station[1])==station &&
                   as.character(g$method[1])==method && g$kind[1]=="high", groups)
    lo <- Filter(function(g) as.character(g$station[1])==station &&
                   as.character(g$method[1])==method && g$kind[1]=="low", groups)
    for (h in hi) for (l in lo) {
      common <- sort(intersect(h$day_index,l$day_index))
      if (!length(common)) next
      runs <- split(common,cumsum(c(TRUE,diff(common)!=1)))
      upper_fn <- bounded_curve(h$x,h$value)
      lower_fn <- bounded_curve(l$x,l$value)
      for (run in runs) {
        x0 <- min(run)-0.5; x1 <- max(run)
        xs <- curve_grid(sort(unique(c(x0,x1,h$x[h$x>=x0 & h$x<=x1],
                                       l$x[l$x>=x0 & l$x<=x1]))))
        upper <- upper_fn(xs); lower <- lower_fn(xs)
        keep <- upper >= lower
        if(any(keep)) ribbon_rows[[length(ribbon_rows)+1L]] <- data.frame(
          x=xs[keep], ymin=lower[keep], ymax=upper[keep], station=station,
          group=paste(h$group[1],l$group[1],min(run),cumsum(!keep)[keep],sep=":"))
      }
    }
  }
}
ribbons <- if(length(ribbon_rows)) do.call(rbind,ribbon_rows) else
  data.frame(x=numeric(),ymin=numeric(),ymax=numeric(),station=character(),group=character())
series_levels <- c(paste0(stations," 最高"),paste0(stations," 最低"))
series_colors <- setNames(rep(unname(colors),2),series_levels)
colour_map <- c(series_colors,colors)
lines$series <- factor(lines$series,levels=series_levels)
p$series <- factor(p$series,levels=series_levels)
bounds <- p[is.finite(p$lower)&is.finite(p$upper)&p$lower<=p$upper,,drop=FALSE]
y_min <- floor(min(c(p$value,bounds$lower))-2)
y_max <- ceiling(max(c(p$value,bounds$upper))+2)
# Keep a common zero baseline for ordinary positive-temperature outlooks.
y_min <- min(0,y_min)
y_max <- max(30,y_max)
date_obj <- as.Date(d$dates)
date_labels <- paste0(format(date_obj,"%m/%d"),"(",
                      c("日","月","火","水","木","金","土")[as.POSIXlt(date_obj)$wday+1],")")
# The first day's calendar minimum is to the left of its date tick.
xlim <- c(-0.60,n_days)
g <- ggplot() +
  geom_ribbon(data=ribbons,aes(x=x,ymin=ymin,ymax=ymax,fill=station,group=group),
              alpha=.13,linewidth=0) +
  geom_linerange(data=bounds,aes(x=x,ymin=lower,ymax=upper,colour=station),
                 linewidth=.8,alpha=.25,show.legend=FALSE) +
  geom_line(data=lines[lines$series %in% series_levels[1:2],],
            aes(x=x,y=y,colour=series,linetype=series,group=group),linewidth=1.05) +
  geom_line(data=lines[lines$series %in% series_levels[3:4],],
            aes(x=x,y=y,colour=series,linetype=series,group=group),linewidth=.85) +
  geom_point(data=p,aes(x=x,y=value,colour=station,shape=method),
             size=1.6,alpha=.95,show.legend=FALSE) +
  scale_fill_manual(values=colors,guide="none") +
  scale_colour_manual(values=colour_map,breaks=series_levels,limits=names(colour_map),drop=FALSE) +
  scale_linetype_manual(values=setNames(rep(c("solid","dashed"),each=2),series_levels),
                        breaks=series_levels,limits=series_levels,drop=FALSE) +
  scale_shape_manual(values=c(daily=16,official_5day=17,guidance_5day=15)) +
  scale_x_continuous(breaks=0:(n_days-1),labels=date_labels,limits=xlim,expand=c(0,0)) +
  scale_y_continuous(breaks=seq(ceiling(y_min/5)*5,y_max,5),minor_breaks=seq(y_min,y_max,1),
                     limits=c(y_min,y_max),expand=c(0,0)) +
  labs(x=NULL,y="気温（℃）",colour=NULL,linetype=NULL) +
  guides(colour=guide_legend(ncol=2,byrow=TRUE),linetype=guide_legend(ncol=2,byrow=TRUE)) +
  theme_bw(base_family=FONT,base_size=11) +
  theme(panel.grid.major.x=element_blank(),panel.grid.minor.x=element_blank(),
        panel.grid.major.y=element_line(colour="#00000033",linewidth=.25),
        panel.grid.minor.y=element_line(colour="#0000001C",linewidth=.18),
        panel.border=element_blank(),axis.line=element_line(colour="black",linewidth=.3),
        axis.ticks.x=element_blank(),axis.ticks.y=element_line(colour="black",linewidth=.3),
        axis.ticks.length=unit(.12,"cm"),axis.text.x=element_text(size=11,margin=margin(t=6)),
        axis.text.y=element_text(size=10.5),axis.title.y=element_text(size=11.5),
        legend.position=c(.995,.995),legend.justification=c(1,1),legend.background=element_blank(),
        legend.key=element_blank(),legend.text=element_text(size=10.5),
        legend.spacing.x=unit(.22,"cm"),plot.margin=margin(2,2,0,0))

# Bottom rows match the model charts. Native weather first; starred IFS
# weather reference on missing dates. IFS grades are labelled as a reference,
# with native JMA precipitation reliability separately in parentheses.
W <- 20; H <- 7.2
PANEL <- list(x=.125*W,y=.27*H,w=.845*W,h=.60*H)
row_y <- c(.16,.105)*H
draw <- function() {
  grid.newpage()
  pushViewport(viewport(x=unit(PANEL$x-.55,"in"),y=unit(PANEL$y-.30,"in"),
                        width=unit(PANEL$w+.60,"in"),height=unit(PANEL$h+.30,"in"),
                        just=c("left","bottom")))
  grid.draw(ggplotGrob(g))
  popViewport()
  txt <- function(s,x,y,size=10.5,...) grid.text(s,x=unit(x,"in"),y=unit(y,"in"),
      just="left",gp=gpar(fontfamily=FONT,fontsize=size,...))
  txt("香港・東京｜14日間気温予報（香港天文台・気象庁）",PANEL$x,.947*H,20,fontface="bold")
  txt("実線：最高／破線：最低（翌日の日別最低を日付間に配置）｜淡色＝高低の連続帯｜縦線＝提供された予測範囲",PANEL$x,.908*H,10.8)
  txt("● 日別予報　▲ 発表予報・5日平均　■ 数値ガイダンス・5日平均　5日平均は中央日、最低点の半日ずらしは図示上の約束。",PANEL$x,.882*H,9.6,col="#595959")
  for (i in seq_along(stations)) {
    station <- stations[i]
    txt(station,.024*W,row_y[i],12,fontface="bold",col=colors[station])
    for (j in 0:(n_days-1)) {
      cell <- a[a$station==station & a$day_index==j,,drop=FALSE]
      if (!nrow(cell)) next
      get <- function(name) {
        v <- cell[[name]]
        if (is.null(v) || !length(v) || is.na(v[1])) "" else as.character(v[1])
      }
      cx <- PANEL$x+PANEL$w*(j-xlim[1])/diff(xlim)
      asset <- get("asset")
      weather_ref <- get("weather_source")=="IFS"
      grade <- get("confidence_grade")
      if (!nzchar(grade)) grade <- "―"
      rel <- get("jma_reliability")
      if (nzchar(asset) && file.exists(file.path(assets_dir,paste0(asset,".png")))) {
        img <- readPNG(file.path(assets_dir,paste0(asset,".png")))
        h_in <- 46/170
        grid.raster(img,x=unit(cx-.145,"in"),y=unit(row_y[i],"in"),
                    width=unit(h_in*dim(img)[2]/dim(img)[1],"in"),height=unit(h_in,"in"))
        if (weather_ref) txt("*",cx-.015,row_y[i]+.075,8,col="#555555")
      } else {
        txt("―",cx-.19,row_y[i],10)
      }
      label <- paste0("/",grade,if(nzchar(rel)) paste0("(",rel,")") else "")
      txt(label,cx+.03,row_y[i],10,col="#333333")
    }
  }
  txt("天気：香港天文台・気象庁（東京地方）、*＝IFS参考。高/中/低＝IFS日最高気温のアンサンブル拡散（公式予報の信頼度ではない）。(A/B/C)＝気象庁の降水信頼度。",PANEL$x,.050*H,9.1,col="#444444")
  txt("気温：香港天文台・気象庁（東京代表地点）。5日平均は単日の極値ではない。香港14日確率原図：www.hko.gov.hk/en/probfcst/tempfcst.htm　空白/―＝未取得・未評価。",PANEL$x,.022*H,9.1,col="#444444")
}
agg_png(args[2],width=W,height=H,units="in",res=170,background="white")
draw(); dev.off()
svglite(sub("[.]png$",".svg",args[2]),width=W,height=H,bg="white")
draw(); dev.off()
