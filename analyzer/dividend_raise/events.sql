h as materialized (select *, (select sum(turnover)/20 from daily_prices z where z.code=c and z.date between (select d from cal where cal.k=p.k-19) and p.d) adv from p where rn=1 and k>=22 and div/cl>=.035 and div/cl<.15 and inc<5 and inc>=.1),
g as materialized (select * from h where adv>=50000000)
select c,g.d,fy,
       round(inc,5),
       round(div/cl,5),
       round(adv/1e8,3),sector33,
       round(cap/1e8),
       round(op/po-1,3),rep,
       round(nx/a-1,4),tm,
       round(x0.adj_open/ac-1,5),x0.upper_limit,
       round(ac/z.adj_close-1,4),
       round(x0.adj_open/q.adj_close-1,4),
       round(x0.adj_close/x0.adj_open-1,5),
       round(x1.adj_open/x0.adj_open-t1.t/t0.t,6),
       round(x5.adj_open/x0.adj_open-t5.t/t0.t,6),
       round(x20.adj_open/x0.adj_open-t20.t/t0.t,6),
       round(x30.adj_open/x0.adj_open-t30.t/t0.t,6),
       round(x40.adj_open/x0.adj_open-t40.t/t0.t,6),
       round(x60.adj_open/x0.adj_open-t60.t/t0.t,6),
       round(x61.adj_open/x0.adj_open-t61.t/t0.t,6),
       round(x65.adj_open/x0.adj_open-t65.t/t0.t,6),
       round(x90.adj_open/x0.adj_open-t90.t/t0.t,6),
       round(x120.adj_open/x0.adj_open-t120.t/t0.t,6),
       round(x60.adj_open/x0.adj_open-1,6),
       round(t60.t/t0.t-1,6),
       round(x0.adj_open,4),
       round(x0.adj_close,4),x0.adj_high=x0.adj_low,
       round(t0.t,3),
       round((select close from topix where date=t0.d),3)
from g join stocks on stocks.code=c
left join cal zz on zz.k=g.k-60
left join daily_prices z on z.code=c and z.date=zz.d
left join cal qq on qq.k=g.k-1
left join daily_prices q on q.code=c and q.date=qq.d
left join cal t0 on t0.k=g.k+1
left join daily_prices x0 on x0.code=g.c and x0.date=t0.d
left join cal t1 on t1.k=g.k+2
left join daily_prices x1 on x1.code=g.c and x1.date=t1.d
left join cal t5 on t5.k=g.k+6
left join daily_prices x5 on x5.code=g.c and x5.date=t5.d
left join cal t20 on t20.k=g.k+21
left join daily_prices x20 on x20.code=g.c and x20.date=t20.d
left join cal t30 on t30.k=g.k+31
left join daily_prices x30 on x30.code=g.c and x30.date=t30.d
left join cal t40 on t40.k=g.k+41
left join daily_prices x40 on x40.code=g.c and x40.date=t40.d
left join cal t60 on t60.k=g.k+61
left join daily_prices x60 on x60.code=g.c and x60.date=t60.d
left join cal t61 on t61.k=g.k+62
left join daily_prices x61 on x61.code=g.c and x61.date=t61.d
left join cal t65 on t65.k=g.k+66
left join daily_prices x65 on x65.code=g.c and x65.date=t65.d
left join cal t90 on t90.k=g.k+91
left join daily_prices x90 on x90.code=g.c and x90.date=t90.d
left join cal t120 on t120.k=g.k+121
left join daily_prices x120 on x120.code=g.c and x120.date=t120.d order by g.d,c
