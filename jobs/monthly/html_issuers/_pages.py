from __future__ import annotations

from jobs.monthly.html_issuers._page import Page

PAGES = {
    page.code: page
    for page in (
        Page(code='141A', table=0, unit=None, rows=('トライアル既存店 売上高',)),
        Page(code='1911', table=None, unit=None, rows=('戸建注文住宅',)),
        Page(code='1928', table=None, unit=None, rows=('【戸建住宅】',)),
        Page(code='2664', table=0, unit=None, rows=('全店 売上高前年同月比',)),
        Page(code='2685', table=None, unit=None, rows=('前年比（％） 売上高 全店',)),
        Page(code='2698', table=0, unit=None, rows=('全社売上高',)),
        Page(code='2702', table=None, unit=None, rows=('全店 売上高（％）',)),
        Page(code='2742', table=0, unit=None, rows=('全店 売上高',)),
        Page(code='2769', table=None, unit='yoy_index', rows=('全店',)),
        Page(code='2790', table=None, unit=None, rows=('既存店',)),
        Page(code='2791', table=None, unit=None, rows=('前年比 売上高',)),
        Page(code='3082', table=None, unit=None, rows=('全店 売上高(％)',)),
        Page(code='3222', table=None, unit=None, rows=('売上高', '全店', '既存店')),
        Page(code='3391', table=None, unit=None, rows=('既存店 単月売上',)),
        Page(code='3542', table=None, unit=None, rows=('売上高',)),
        Page(code='3549', table=0, unit=None, rows=('売上高 全店',)),
        Page(code='3733', table=None, unit=None, rows=('売上高(百万円)',)),
        Page(code='6045', table=None, unit=None, rows=('取扱高',)),
        Page(code='6537', table=None, unit=None, rows=('全店',)),
        Page(code='7416', table=None, unit=None, rows=('売上高', '全店', '既存店')),
        Page(code='7421', table=None, unit=None, rows=('既存店舗 売上高',)),
        Page(code='7494', table=None, unit=None, rows=('売上高',)),
        Page(code='7512', table=None, unit=None, rows=('企業計',)),
        Page(code='7514', table=None, unit=None, rows=('既存店',), element_aliases=(('月末', '店舗数'),)),
        Page(code='7564', table=None, unit=None, rows=('全店 売上（％）',)),
        Page(code='7616', table=0, unit=None, rows=('既存店舗（全業態） 売上高',)),
        Page(code='7679', table=None, unit=None, rows=('全店 売上高',)),
        Page(code='8011', table=None, unit=None, rows=('売上高', '全店', '既存店')),
        Page(code='8016', table=None, unit=None, rows=('既存店 売上高前年同月比',)),
        Page(code='8153', table=0, unit=None, rows=('既存店売上高',)),
        Page(code='8163', table=None, unit=None, rows=('売上高', '全店', '既存店')),
        Page(code='8194', table=None, unit=None, rows=('売上高', '全店', '既存店')),
        Page(code='8217', table=0, unit=None, rows=('既存店',)),
        Page(code='8255', table=None, unit=None, rows=('売上高 全店',)),
        Page(code='8281', table=None, unit='yoy_index', rows=('ゼビオ 単月 既存店',)),
        Page(code='9843', table=None, unit=None, rows=('売上（%） 既存店',)),
        Page(code='9900', table=None, unit=None, rows=('全店',)),
        Page(code='9948', table=None, unit=None, rows=('売上高 全店',), force_number_marks=('客数', '客単価'), force_number_unit='yoy_index'),
        Page(code='9993', table=None, unit=None, rows=('全店 売上',), force_number_marks=('客数', '客単価'), force_number_unit='yoy_index'),
    )
}
