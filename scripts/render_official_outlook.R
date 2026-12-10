# Official outlook companion: daily and 5-day means are never joined.
suppressPackageStartupMessages({library(ggplot2); library(jsonlite)})
args <- commandArgs(trailingOnly=TRUE)
d <- fromJSON(args[1], simplifyDataFrame=TRUE)
p <- as.data.frame(d$points)
stations <- c("香港（HKO）", "東京（JMA）", "高松（JMA）")
p$station <- factor(p$station, levels=stations)
if (!"lower" %in% names(p)) p$lower <- NA_real_
if (!"upper" %in% names(p)) p$upper <- NA_real_
p$lower <- as.numeric(p$lower)
p$upper <- as.numeric(p$upper)
p$kind <- factor(p$kind, levels=c("high","low"))
p$method <- factor(p$method, levels=c("daily","official_5day","guidance_5day"))
dummy <- data.frame(station=factor(stations, levels=stations), x=0, value=NA_real_)
bounds <- p[is.finite(p$lower) & is.finite(p$upper), , drop=FALSE]
labels <- c(high="最高気温",low="最低気温")
methods <- c(daily="日別予報",official_5day="発表予報・5日平均",guidance_5day="数値ガイダンス・5日平均")
g <- ggplot(p, aes(x=x,y=value,color=kind,linetype=method,group=group)) +
  geom_blank(data=dummy,aes(x=x,y=value),inherit.aes=FALSE) +
  geom_linerange(data=bounds,aes(ymin=lower,ymax=upper),linewidth=1,alpha=.35,na.rm=TRUE) +
  geom_line(linewidth=.7,na.rm=TRUE) +
  geom_point(aes(shape=method),size=2.5,na.rm=TRUE) +
  facet_grid(station~.,drop=FALSE) +
  scale_x_continuous(breaks=0:13,labels=format(as.Date(d$dates),"%m/%d"),limits=c(-.35,13.35),expand=c(0,0)) +
  scale_color_manual(values=c(high="#B33C27",low="#246A9A"),labels=labels,drop=FALSE) +
  scale_linetype_manual(values=c(daily="solid",official_5day="longdash",guidance_5day="dotted"),labels=methods) +
  scale_shape_manual(values=c(daily=16,official_5day=17,guidance_5day=15),labels=methods) +
  labs(title="香港天文台・気象庁　気温予報／2週間展望",
       subtitle="日別最高・最低気温は暦日。5日平均は対象期間の中央日（単日の極値ではない）。",
       x=NULL,y="気温（℃）",color=NULL,linetype=NULL,shape=NULL,
       caption=paste0("出典：香港天文台（9日予報・14日確率予報は原図参照）、気象庁（週間・2週間気温予報／確率予測資料）。\n",
                      "縦線：提供された予測範囲又はガイダンスの10–90百分位。空白：有効な数値なし。\n",
                      "香港の14日確率原図：https://www.hko.gov.hk/en/probfcst/tempfcst.htm　東京は気象庁代表地点（港区格子点とは異なる）。")) +
  theme_minimal(base_size=11,base_family="Noto Sans CJK JP") +
  theme(legend.position="bottom",panel.grid.minor=element_blank(),panel.grid.major.x=element_line(color="#E2E8F0"),strip.text=element_text(face="bold",size=12),plot.title=element_text(face="bold",size=17),plot.caption=element_text(hjust=0,size=9),plot.margin=margin(14,16,14,16))
ggsave(args[2],g,device=ragg::agg_png,width=14,height=10,dpi=150,bg="white")
ggsave(sub("[.]png$",".svg",args[2]),g,device=svglite::svglite,width=14,height=10,bg="white")
