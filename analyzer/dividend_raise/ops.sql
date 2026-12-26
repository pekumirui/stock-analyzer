h as materialized (select *, (select sum(turnover)/20 from daily_prices z where z.code=c and z.date between (select d from cal where cal.k=p.k-19) and p.d) adv from p where rn=1 and k>=22 and div/cl>=.035 and div/cl<.15 and inc<5 and inc>=-.001 and rep=1),
g as materialized (select * from h where adv>=50000000)
select c,d,
       round(case when fy and actual>0 then nxop/actual-1 when not fy and previous_op>0 then op/previous_op-1 end,4)
from g order by d,c
