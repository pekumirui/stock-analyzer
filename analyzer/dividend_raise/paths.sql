h as materialized (select *, (select sum(turnover)/20 from daily_prices z where z.code=c and z.date between (select d from cal where cal.k=p.k-19) and p.d) adv from p where rn=1 and k>=22 and div/cl>=.035 and div/cl<.15 and inc<5 and inc>=.1),
g as materialized (select * from h where adv>=50000000)
select c,g.d,group_concat(coalesce(round(z.adj_open/x.adj_open*10000),''),'|' order by b.k)
from g join cal t on t.k=g.k+1 join daily_prices x on x.code=c and x.date=t.d join cal b on b.k between g.k+1 and g.k+61
left join daily_prices z on z.code=c and z.date=b.d group by c,g.d order by g.d,c
