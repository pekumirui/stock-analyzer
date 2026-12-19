"""短信の定性フラグの質問セット（KAB-877）。

1 問に 1 つの事象だけを聞く。事象の有無と増減益の向きを 1 問に混ぜると、
増益の短信で「反動減があるか」に中間の確率が返る（9220 の 0.35）。
"""

from __future__ import annotations

VERSION = "v1"

NOW = (
    "当期（累計期間を含む）の実績として、次の内容が本文に記載されているか：{}。"
    "前年同期の出来事、次期以降の見通し、一般的な方針・リスクの説明だけなら No。"
)
PRIOR = (
    "前年同期（前期）の出来事として、次の内容が本文に記載されているか：{}。"
    "当期の増減の理由（反動・剥落）として触れている場合を含む。当期の出来事だけなら No。"
)
AHEAD = (
    "次期以降の見通し・業績予想の説明として、次の内容が本文に記載されているか：{}。"
    "当期の実績の説明だけなら No。"
)
RAW = "{}"

# (id, 事象, 前年同期の対を作るか)
_NOW: dict[str, list[tuple[str, str, bool]]] = {
    "inflate": [
        ("asset_sale_gain_in_op", "固定資産・事業・有価証券の売却益が営業利益（IFRS のその他の収益を含む）に計上され、営業利益を押し上げた", True),
        ("subsidy_in_op", "補助金・助成金・保険金・受取補償金が営業利益を押し上げた", True),
        ("cost_timing_shift", "費用の計上時期のずれ・翌期への繰り延べ・計上時期の見直しにより、当期の費用が少なくなった", True),
        ("inventory_valuation_gain", "在庫評価益・在庫の受払差・安値で仕入れた在庫の影響が利益を押し上げた", True),
        ("provision_reversal", "引当金の戻入・取崩しが利益を押し上げた", True),
        ("acquisition_growth", "新規連結・M&A（子会社の取得）が売上高または利益の増加に寄与した", True),
        ("large_project_lumpy", "大型案件・スポット案件の売上計上（検収）が当期に集中した", True),
        ("pull_forward_demand", "値上げ前・制度改正前の駆け込み需要や、顧客による前倒しの発注・材料確保が売上を押し上げた", True),
        ("special_demand", "特需（災害復旧・感染症・猛暑・補助金制度・イベントなどによる一時的な需要）が売上を押し上げた", True),
        ("accounting_change_boost", "会計方針・会計上の見積り（耐用年数・償却方法など）の変更が利益を押し上げた", False),
        ("fx_tailwind_op", "円安などの為替変動が売上高または営業利益を押し上げた", True),
        ("fx_gain_nonop", "為替差益が経常利益を押し上げた", True),
        ("equity_method_gain", "持分法による投資利益または受取配当金の増加が経常利益を押し上げた", False),
        ("extraordinary_gain", "特別利益（固定資産売却益・投資有価証券売却益・負ののれん発生益など）が純利益を押し上げた", True),
        ("tax_effect_gain", "繰延税金資産の計上や税金費用の減少が純利益を押し上げた", True),
        ("revenue_pulled_from_next", "翌四半期・翌期に予定していた売上や案件が、当期に前倒しで計上された", False),
        ("depreciation_drop", "減価償却費またはのれん償却費の減少が利益を押し上げた", False),
        ("discretionary_cost_cut", "広告宣伝費・研究開発費・採用費などの抑制や未消化が利益を押し上げた", False),
        ("low_base", "前年同期の業績が低水準（赤字・大幅減益・操業停止など）だったため、当期の増益幅が大きくなった", False),
        ("lump_sum_income", "一時金（ライセンス収入・契約一時金・マイルストン・違約金収入）が売上または利益を押し上げた", True),
        ("period_not_comparable", "決算期の変更や連結対象期間の違いにより、前年同期と単純には比較できない", False),
    ],
    "deflate": [
        ("oneoff_cost_in_op", "一過性の費用（本社移転・M&A 関連・上場関連・システム刷新・周年行事・訴訟など）が営業利益を押し下げた", True),
        ("hiring_investment", "人員の増強・採用の強化による人件費の増加が利益を押し下げた", False),
        ("ad_investment", "広告宣伝・販売促進への積極的な投資が利益を押し下げた", False),
        ("rd_investment", "研究開発費の増加が利益を押し下げた", False),
        ("startup_cost", "新工場・新店舗・新拠点の立ち上げ費用が利益を押し下げた", True),
        ("depreciation_up", "設備投資に伴う減価償却費の増加が利益を押し下げた", False),
        ("revenue_slip_to_next", "案件の検収・納入・売上計上が翌四半期または翌期にずれ込んだ", True),
        ("inventory_valuation_loss", "在庫評価損・高値で仕入れた在庫・在庫の受払差が利益を押し下げた", True),
        ("fx_headwind_op", "為替変動が売上高または営業利益を押し下げた", True),
        ("fx_loss_nonop", "為替差損が経常利益を押し下げた", True),
        ("impairment", "減損損失を計上した", True),
        ("extraordinary_loss", "減損以外の特別損失（事業整理損・災害損失・投資有価証券評価損など）を計上した", True),
        ("restructuring_cost", "不採算の事業・店舗からの撤退や構造改革の費用を計上した", True),
        ("unprofitable_project", "不採算案件・工事損失引当金・受注損失が発生した", True),
        ("quality_cost", "品質問題・リコール・製品保証の費用が発生した", True),
        ("operation_stop", "災害・事故・システム障害・工場の操業停止が業績を押し下げた", True),
        ("bad_debt", "貸倒引当金の繰入や取引先の倒産による損失が発生した", True),
        ("noncash_cost_up", "株式報酬費用・のれん償却費など現金支出を伴わない費用の増加が利益を押し下げた", False),
        ("sales_up_profit_down_by_investment", "増収だったが、先行投資や一時的な費用によって減益になった", False),
        ("wage_hike", "賃上げ・ベースアップによる人件費の増加が利益を押し下げた", False),
    ],
    "driver": [
        ("volume_up", "販売数量・出荷数量・取扱件数の増加が増収に寄与した", False),
        ("volume_down", "販売数量・出荷数量・取扱件数の減少が減収の要因になった", False),
        ("own_price_hike", "自社の製品・サービスの値上げ（価格改定、公定価格・委託料の改定を含む）が売上高または利益に寄与した", True),
        ("price_hike_volume_drop", "自社の値上げが原因で販売数量が減った", False),
        ("price_down", "販売価格の下落・値下げ・単価の低下が売上または利益を押し下げた", False),
        ("mix_improve", "高付加価値品・高単価品の比率の上昇が利益率を高めた", False),
        ("mix_worse", "低採算品の比率の上昇が利益率を下げた", False),
        ("new_product", "新製品・新サービスが売上の増加に寄与した", False),
        ("new_customer", "新規顧客の獲得・新規取引の開始が売上の増加に寄与した", False),
        ("share_gain", "シェアの拡大や競合からの切り替えが進んだ", False),
        ("existing_customer_expand", "既存顧客との取引の拡大や顧客単価の上昇が進んだ", False),
        ("recurring_up", "ストック収益（継続課金・保守・サブスクリプション）が増加した", False),
        ("churn_up", "解約の増加や顧客の離脱が発生した", False),
        ("customer_count_up", "契約数・会員数・利用者数が増加した", False),
        ("overseas_up", "海外の売上が増加した", False),
        ("overseas_down", "海外事業が不振だった", False),
        ("china_weak", "中国の需要の低迷が業績を押し下げた", False),
        ("north_america_strong", "北米の需要が好調だった", False),
        ("inbound", "インバウンド（訪日客）の需要が売上に寄与した", False),
        ("same_store_up", "既存店の売上高が前年を上回った", False),
        ("same_store_down", "既存店の売上高が前年を下回った", False),
        ("store_open", "新規出店が増収に寄与した", False),
        ("big_customer_dependence", "特定の大口顧客または特定の案件の動向が、業績を大きく左右した", False),
        ("record_sales", "売上高が過去最高（同じ期間として過去最高を含む）になった", False),
        ("record_profit", "営業利益・経常利益・純利益のいずれかが過去最高（同じ期間として過去最高を含む）になった", False),
        ("competition", "競争の激化が売上または利益率を押し下げた", False),
        ("customer_capex_strong", "顧客の設備投資・IT 投資の意欲が旺盛だった", False),
        ("customer_capex_weak", "顧客が設備投資・IT 投資を抑制・延期した", False),
        ("weather_bad", "天候不順（暖冬・冷夏・長雨・台風など）が売上を押し下げた", True),
        ("weather_good", "天候（猛暑・厳冬など）が売上を押し上げた", True),
        ("capacity_expansion_contrib", "増産・能力増強・新工場の稼働が売上の増加に寄与した", False),
    ],
    "leading": [
        ("orders_up", "受注高が前年同期を上回った", False),
        ("orders_down", "受注高が前年同期を下回った", False),
        ("backlog_up", "受注残高が増加した、または高い水準にある", False),
        ("backlog_down", "受注残高が減少した", False),
        ("orders_record", "受注高または受注残高が過去最高になった", False),
        ("inquiries_strong", "引き合い・商談が活発だった", False),
        ("inquiries_weak", "引き合い・商談が弱かった", False),
        ("inventory_adjustment_ongoing", "顧客または流通段階の在庫調整が続き、需要を押し下げた", True),
        ("inventory_adjustment_done", "顧客または流通段階の在庫調整が一巡・進展し、需要が回復に向かった", False),
        ("demand_recovery", "需要が底打ち・回復に転じた", False),
        ("demand_slowdown", "需要の減速・一服・弱含みが見られた", False),
        ("utilization_up", "工場の稼働率・操業度が上昇した", False),
        ("utilization_down", "工場の稼働率・操業度が低下した", False),
        ("quarter_accelerating", "直近の四半期（3 か月）に入って、業績の伸びが加速した・回復が鮮明になった", False),
        ("quarter_decelerating", "直近の四半期（3 か月）に入って、業績が減速・悪化した", False),
        ("contract_liability_up", "契約負債（前受金）・案件のストック・開発パイプラインが増加した", False),
    ],
    "margin": [
        ("pass_through_progress", "原材料・仕入価格の上昇分の販売価格への転嫁が進んだ", False),
        ("pass_through_lag", "原材料・仕入価格の上昇分の価格転嫁が遅れた、または不十分だった", False),
        ("material_cost_up", "原材料・仕入価格の上昇が利益を押し下げた", True),
        ("material_cost_down", "原材料・仕入価格の下落や落ち着きが利益を押し上げた", False),
        ("energy_cost_up", "電力・燃料などのエネルギー費の上昇が利益を押し下げた", True),
        ("energy_cost_down", "エネルギー費の下落が利益を押し上げた", False),
        ("logistics_cost_up", "物流費・運賃の上昇が利益を押し下げた", False),
        ("labor_cost_up", "人件費・労務費の上昇が利益を押し下げた", False),
        ("outsourcing_cost_up", "外注費の増加が利益を押し下げた", False),
        ("fixed_cost_leverage", "増収や稼働率の上昇に伴う固定費負担の低下が利益率を高めた", False),
        ("cost_reduction", "原価低減・生産性の向上・経費削減の取り組みが利益を押し上げた", False),
        ("gross_margin_up", "売上総利益率（粗利率）が改善した", False),
        ("gross_margin_down", "売上総利益率（粗利率）が悪化した", False),
        ("sga_up", "販売費及び一般管理費の増加が利益を押し下げた", False),
        ("unprofitable_resolved", "不採算の案件・事業の解消や縮小が利益を改善させた", False),
        ("turned_profitable", "営業損益が黒字に転換した", False),
        ("turned_loss", "営業損益が赤字に転落した", False),
        ("loss_narrowed", "営業損失が縮小した", False),
        ("interest_cost_up", "支払利息の増加（金利の上昇）が利益を押し下げた", False),
        ("interest_income_up", "金利の上昇が利益に寄与した", False),
        ("tariff_hit", "関税（米国の関税政策など）が売上または利益を押し下げた", False),
    ],
    "supply": [
        ("labor_shortage", "人手不足（採用難・稼働人員の不足）が売上の制約になった", False),
        ("parts_shortage", "部材・原材料の調達難や供給の制約が、生産または売上の制約になった", True),
        ("supply_normalized", "部材不足・供給の制約が解消または緩和した", False),
        ("capacity_constraint", "生産能力・供給能力の不足で、需要に応えきれなかった", False),
        ("new_capacity_online", "新工場・新ライン・増設した設備が稼働を始めた", False),
        ("headcount_up", "従業員・技術者・稼働人員の数が増えた", False),
        ("attrition_up", "離職の増加が業績の制約になった", False),
        ("customer_side_delay", "顧客の都合や工期の遅れで、納入・検収が遅れた", False),
    ],
    "redflag": [
        ("going_concern", "継続企業の前提に関する重要な疑義または注記がある", False),
        ("inventory_buildup", "棚卸資産（在庫）が増加した", False),
        ("accounting_irregularity", "不適切な会計処理・不正・過年度決算の訂正があった", False),
        ("litigation_penalty", "訴訟・行政処分・課徴金が業績に影響した", False),
        ("covenant_liquidity", "財務制限条項への抵触や資金繰りの懸念がある", False),
        ("customer_lost", "主要顧客との取引の終了・縮小があった", False),
        ("regulation_headwind", "法改正・制度変更・公定価格の引き下げが業績を押し下げた", False),
        ("regulation_tailwind", "法改正・制度変更・公定価格の引き上げが業績を押し上げた", False),
        ("development_delay", "新製品・開発・承認・出店が計画より遅れた", False),
    ],
    "theme": [
        ("ai_datacenter", "生成 AI・データセンター関連の需要が業績に寄与した", False),
        ("semiconductor_strong", "半導体関連の需要が好調だった", False),
        ("semiconductor_weak", "半導体関連の需要が低迷した", False),
        ("auto_strong", "自動車向けの需要が好調だった", False),
        ("auto_weak", "自動車の減産や自動車向けの需要の低迷が業績を押し下げた", False),
        ("ev_slowdown", "EV（電気自動車）関連の需要が減速した", False),
        ("defense", "防衛関連の需要が業績に寄与した", False),
        ("construction_strong", "建設需要・再開発・公共投資が堅調だった", False),
        ("housing_weak", "住宅着工の減少や住宅需要の低迷が業績を押し下げた", False),
        ("dx_demand", "企業の DX・IT 投資の需要が業績に寄与した", False),
        ("energy_infra", "脱炭素・再生可能エネルギー・電力インフラ関連の投資が業績に寄与した", False),
        ("consumer_weak", "物価高による節約志向や個人消費の低迷が業績を押し下げた", False),
        ("consumer_strong", "個人消費の堅調さが業績に寄与した", False),
        ("smartphone_pc", "スマートフォン・PC 向けの需要の変動が業績に影響した", False),
        ("commodity_up", "資源・商品の市況の上昇が業績を押し上げた", False),
        ("commodity_down", "資源・商品の市況の下落が業績を押し下げた", False),
        ("real_estate_sale", "不動産の販売・物件の売却が売上または利益に大きく寄与した", True),
        ("stock_market", "株式市場の活況または低迷が業績に影響した", False),
    ],
    "segment": [
        ("main_segment_up", "主力の事業セグメントが増益だった", False),
        ("main_segment_down", "主力の事業セグメントが減益だった", False),
        ("all_segments_up", "すべての報告セグメントが増益だった", False),
        ("one_segment_drives", "増益が特定の 1 つのセグメントに集中し、ほかのセグメントは減益または横ばいだった", False),
        ("loss_segment_improved", "赤字のセグメントの損失が縮小した、または黒字になった", False),
        ("loss_segment_worse", "赤字のセグメントの損失が拡大した", False),
        ("new_business_growing", "新規事業・育成中の事業が拡大した", False),
    ],
    "control": [
        ("sales_up", "売上高（営業収益）が前年同期より増加した", False),
        ("op_up", "営業利益が前年同期より増加した", False),
        ("op_loss", "営業損失を計上した", False),
        ("ahead_of_plan", "実績が会社の計画・想定を上回った", False),
        ("behind_plan", "実績が会社の計画・想定を下回った", False),
        ("in_line_with_plan", "実績がおおむね計画どおりに進んだ", False),
        ("self_attribution", "好調の要因を、自社の施策（営業・商品・コストの取り組み）の成果として説明している", False),
        ("external_attribution", "業績の変動の主な要因を、外部環境（景気・市況・為替・天候）として説明している", False),
    ],
}

_AHEAD: list[tuple[str, str]] = [
    ("guidance_raised", "通期の業績予想を上方修正した"),
    ("guidance_cut", "通期の業績予想を下方修正した"),
    ("guidance_kept", "業績予想を据え置いた（変更していない）"),
    ("kept_despite_strong", "実績は計画を上回って進んでいるが、業績予想は据え置いた"),
    ("kept_for_uncertainty", "先行きの不透明さ（為替・関税・景気など）を理由に、業績予想を据え置いた"),
    ("kept_for_h2_cost", "下期に費用の発生や投資を予定していることを理由に、業績予想を据え置いた"),
    ("h2_weighted", "売上または利益が下期（または第 4 四半期）に偏る計画・季節性がある"),
    ("revision_under_review", "業績予想の修正の要否を精査している"),
    ("guidance_undisclosed", "業績予想を未定または非開示にしている"),
    ("fx_assumption_stated", "業績予想の前提とする為替レートを示している"),
    ("dividend_up", "配当予想を増額した、または増配を予定している"),
    ("dividend_cut", "配当予想を減額した、または減配を予定している"),
    ("buyback", "自己株式の取得を実施または決定した"),
    ("demand_outlook_strong", "今後も需要の拡大・好調の継続を見込んでいる"),
    ("demand_outlook_weak", "今後の需要の減速や厳しい事業環境を見込んでいる"),
    ("cost_outlook_up", "今後の費用の増加（人件費・原材料・投資）を見込んでいる"),
    ("price_hike_planned", "今後の値上げ（価格改定）を予定している、または実施した値上げの浸透を見込んでいる"),
    ("capacity_plan", "増産投資・新工場・能力増強を計画している"),
    ("new_product_planned", "新製品・新サービスの投入を予定している"),
    ("midterm_target_raised", "中期経営計画の目標を引き上げた、または前倒しで達成した"),
    ("ma_planned", "M&A を実施した、または予定している"),
    ("record_forecast", "通期で過去最高の売上または利益を見込んでいる"),
    ("profit_decline_forecast", "通期で減益を見込んでいる"),
    ("forecast_includes_oneoff", "業績予想に一過性の損益（売却益・特別損失など）を織り込んでいる"),
    ("backlog_supports_forecast", "受注残・契約済みの案件が、今後の売上の見通しを支えている"),
    ("recovery_expected_h2", "下期または来期からの業績の回復を見込んでいる"),
]

_RAW: list[tuple[str, str]] = [
    ("boilerplate_only", "本文は、一般的な経済環境の説明と業績の数値の列挙だけで、増減の具体的な要因を説明していないか？"),
    ("quantified_factors", "本文は、増減の要因を金額または比率つきで定量的に説明しているか？"),
]


# 「本当の好決算か」に直接つながる仮説がある質問だけの小さい版。
# 相乗りで確率が動くので、全問の版の確率とは混ぜない。
COMPACT_VERSION = "v1c31"
COMPACT = (
    "now-inflate-asset_sale_gain_in_op",
    "now-inflate-subsidy_in_op",
    "now-inflate-pull_forward_demand",
    "now-inflate-special_demand",
    "now-inflate-large_project_lumpy",
    "now-inflate-low_base",
    "now-inflate-fx_tailwind_op",
    "prior-inflate-pull_forward_demand",
    "now-deflate-oneoff_cost_in_op",
    "now-deflate-hiring_investment",
    "now-deflate-ad_investment",
    "now-deflate-revenue_slip_to_next",
    "now-driver-volume_up",
    "now-driver-own_price_hike",
    "now-driver-new_customer",
    "now-driver-recurring_up",
    "now-driver-record_profit",
    "now-driver-mix_improve",
    "now-margin-fixed_cost_leverage",
    "now-margin-pass_through_progress",
    "now-margin-material_cost_up",
    "now-leading-orders_up",
    "now-leading-backlog_up",
    "now-leading-inventory_adjustment_done",
    "now-leading-demand_recovery",
    "now-leading-quarter_accelerating",
    "now-leading-demand_slowdown",
    "now-control-ahead_of_plan",
    "ahead-outlook-kept_despite_strong",
    "ahead-outlook-kept_for_uncertainty",
    "ahead-outlook-demand_outlook_strong",
)


# 好決算 3,283 件で、業種をそろえても向きが残った質問と、その逆向き。全件に流す版。
FOCUS_VERSION = "v1f8"
FOCUS = (
    "now-control-ahead_of_plan",
    "now-control-behind_plan",
    "ahead-outlook-kept_despite_strong",
    "now-leading-orders_up",
    "now-leading-orders_down",
    "now-leading-backlog_up",
    "now-leading-inventory_adjustment_done",
    "now-inflate-low_base",
)
SETS = {COMPACT_VERSION: COMPACT, FOCUS_VERSION: FOCUS}


def select(version: str) -> dict[str, dict[str, str]]:
    qs = build()
    return {k: qs[k] for k in SETS[version]}


def build() -> dict[str, dict[str, str]]:
    """質問 ID → Decisions API の質問。ID は `<時制>-<系統>-<事象>`（API は英数字と `_` `-` だけを受ける）。"""
    out: dict[str, dict[str, str]] = {}
    for family, items in _NOW.items():
        for qid, event, with_prior in items:
            out[f"now-{family}-{qid}"] = {"type": "noul", "instructions": NOW.format(event)}
            if with_prior:
                out[f"prior-{family}-{qid}"] = {"type": "noul", "instructions": PRIOR.format(event)}
    for qid, event in _AHEAD:
        out[f"ahead-outlook-{qid}"] = {"type": "noul", "instructions": AHEAD.format(event)}
    for qid, text in _RAW:
        out[f"doc-style-{qid}"] = {"type": "noul", "instructions": RAW.format(text)}
    return out


if __name__ == "__main__":
    qs = build()
    print(len(qs), "問", sum(len(q["instructions"]) for q in qs.values()), "字")
