with cal as materialized (
    select date d,row_number() over(order by date) k,coalesce(open,close) t
    from topix
    where close is not null
      and date<='2026-12-25'),
s as materialized (
    select code c,disclosed_date d,disclosed_time tm,disclosure_no n,type_of_document like 'FY%' fy,substr(fiscal_year_end,1,7) yr,
        coalesce(nullif(json_extract(raw_json,'$.DivAnn')*1.,0),nullif(json_extract(raw_json,'$.Div2Q')*1.,0)+nullif(json_extract(raw_json,'$.DivFY')*1.,0)) a,
        coalesce(nullif(json_extract(raw_json,'$.FDivAnn')*1.,0),nullif(json_extract(raw_json,'$.FDiv2Q')*1.,0)+nullif(json_extract(raw_json,'$.FDivFY')*1.,0)) f,
        coalesce(nullif(json_extract(raw_json,'$.NxFDivAnn')*1.,0),nullif(json_extract(raw_json,'$.NxFDiv2Q')*1.,0)+nullif(json_extract(raw_json,'$.NxFDivFY')*1.,0)) nx,fy_operating_profit op,operating_profit actual,json_extract(raw_json,'$.NxFOP')*1. nxop,type_of_document like '%FinancialStatements%' rep
    from statements join stocks using(code)
    where product_category='011'
      and type_of_document not like '%REIT%'
      and raw_json is not null
      and disclosed_date between date('START','-16 months')
      and 'END'),
u as (
    select *,yr y,case when fy then a else f end v,0 b
    from s
    where (fy
      and a>0) or (not fy
      and f>0)
    union all select *,printf('%04d',cast(yr as int)+1)||substr(yr,5),nx,1
    from s
    where fy
      and nx>0),
l as (
    select *,lag(v) over w old,lag(d) over w od,lag(op) over w po,lag(case when b then nxop else op end) over w previous_op
    from u window w as (partition by c,y order by d,tm,n,b)),
r as materialized (
    select *,case when fy then nx else f end div,case when fy then max(coalesce(v/old-1,-9),nx/a-1) else f/old-1 end inc
    from l
    where b=0
      and d between 'START'
      and 'END'),
p as materialized (
    select r.*,k,close cl,adj_close ac,market_cap cap,row_number() over(partition by c,d order by inc desc,tm,n) rn
    from r join cal using(d) join daily_prices on code=c
      and date=d
    where div>0
      and close>0
      and inc is not null
      and (not exists(select 1
    from daily_prices z
    where z.code=c
      and z.date>od
      and z.date<=r.d
      and abs(z.adj_factor-1)>.001) or (fy
      and nx/a>=1.1))),
