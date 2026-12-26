h as materialized (select *, (select sum(turnover)/20 from daily_prices z where z.code=c and z.date between (select d from cal where cal.k=p.k-19) and p.d) adv from p where rn=1 and k>=22 and div/cl>=.035 and div/cl<.15 and inc<5 and inc>=-.001 and inc<.1 and rep=1),
g as materialized (select * from h where adv>=50000000)
select c,g.d,fy,
       round(inc,5),
       round(div/cl,5),
       round(adv/1e8,3),sector33,
       round(cap/100),
       round(op/po-1,3),rep,
       round(nx/a-1,4),tm,
       round(x0.adj_open/ac-1,5),x0.upper_limit,
       round(ac/z.adj_close-1,4),
       round(x0.adj_open/q.adj_close-1,4),
       round(x60.adj_open/x0.adj_open-t60.t/t0.t,6)
from g join stocks on stocks.code=c
left join cal zz on zz.k=g.k-60
left join daily_prices z on z.code=c and z.date=zz.d
left join cal qq on qq.k=g.k-1
left join daily_prices q on q.code=c and q.date=qq.d
left join cal t0 on t0.k=g.k+1
left join daily_prices x0 on x0.code=g.c and x0.date=t0.d
left join cal t60 on t60.k=g.k+61
left join daily_prices x60 on x60.code=g.c and x60.date=t60.d
