from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from app.filing_category import Category

OTHER: tuple[Category, str] = ("other", "その他")
TANSHIN_TYPES = ("annual", "quarterly", "semiannual")
REVISION_TYPES = ("forecast_revision", "dividend_revision")
_SPACE = re.compile(r"\s+")
_JAPANESE = re.compile(r"[ぁ-んァ-ヶ一-鿿]")
_ENGLISH_VERSION = re.compile(r"英語版|英文|英訳|English", re.I)

_OWN = "自己(?:株式|投資口)|自社株"
_STOCK_PAY = "ストック・?オプション|株式報酬|譲渡制限付|インセンティブ|持株会|株式給付|株式交付制度|業績連動型|信託型|株価コミットメント"


@dataclass(frozen=True)
class Rule:
    key: str
    category: Category
    label: str
    words: str
    unless: str = ""
    english: bool = False
    in_corpus: bool = True


RULES: tuple[Rule, ...] = (
    Rule("tanshin", "earnings", "決算", "決算短信|Financial", english=True, in_corpus=False),
    Rule("forecast_revision", "revision", "修正", (
        "^(?=.*(?:修正|Revision))(?=.*(?:業績予想|EarnForecastRevision))"), english=True),
    Rule("dividend_revision", "revision", "修正", (
        "^(?=.*(?:修正|Revision))(?=.*(?:配当予想|分配金|DividendForecastRevision))"), english=True),
    Rule("briefing", "briefing", "説明資料", "説明資料|説明会資料|プレゼンテーション", english=True),
    Rule("monthly", "monthly", "月次", "月次|月度|速報", english=True, in_corpus=False),
    Rule("forecast_revision", "revision", "修正", (
        "業績予想.*(?:差異|取り?下げ|公表|開示|見送り|未定|について$|に関するお(?:知|し)らせ)"
        "|(?:業績|決算|実績|利益|予想).*差異"
        "|^(?!.*中期).*業績(?:計画|目標|見通し|見込み).*(?:修正|見直し)"
    ), "書き起こし|説明会"),
    Rule("m_and_a", "timely", "M&A", (
        "子会社化|子会社の異動|(?<!自己)株式の?(?:取得|譲渡)|事業の?譲受|事業の?譲渡|買収"
    ), "株式報酬|買収への対応|買収防衛|譲渡報告", english=True),
    Rule("borrowing", "timely", "資金調達", "借入", english=True),
    Rule("extraordinary", "timely", "特別・営業外損益", "特別損失|特別利益|減損損失", english=True),
    Rule("asset_sale", "timely", "資産譲渡", "固定資産の譲渡", english=True),
    Rule("order", "timely", "受注・契約", "受注", "受注速報|受注状況|受注損失", english=True),
    Rule("incident", "timely", "事故・不正", (
        "不正(?:アクセス|ログイン|行為|な?取引|会計|請求|受給|使用|流用|事案|疑義|の疑い)|サイバー(?:攻撃|テロ)|ランサム|マルウェア"
        "|システムの?(?:障害|停止)|(?:情報|データ)の?(?:漏えい|漏洩|流出)"
        "|(?:操業|稼働|生産|出荷|営業|業務|事業|サービス|製造|運転|販売)の?(?:一部|一時|全面)*(?:停止|休止)"
        "|火災(?!保険|現場)|爆発|事故(?!等対処)|不適切|(?:調査|第三者)委員会"
        "|(?:決算|四半期報告書|半期報告書|有価証券報告書).*(?:延期|遅延|延長)|(?:45|50)日を超える"
        "|(?:有価証券報告書|四半期報告書|半期報告書|過年度).*訂正|内部統制.*(?:不備|訂正報告)"
        "|継続企業|課徴金|行政処分|業務改善(?:命令|計画|報告)|措置命令|自主回収|リコール|分配可能額を?超"
        "|監理銘柄|特別注意銘柄|特設注意|改善(?:計画|状況)?・?(?:状況)?報告書"
        "|(?:地震|台風|豪雨|大雪|津波|噴火).*(?:影響|被害|被災状況)"
    ), ("支援|義援|寄付|寄贈|説明会|対策(?:サービス|ソリューション)|に強い|VR|行使停止|上場維持基準|上場申請|被災者|支配株主等に関する"
        "|^(?!.*(?:不正|漏|サイバー|障害)).*サイトの")),
    Rule("briefing", "briefing", "説明資料", (
        "補足(?:説明)?資料|補足説明|質疑応答|Q&A|質問(?:と|及び|および)回答|ご質問|よくある質問|書き起こし|ファクト(?:ブック|シート)"
        "|(?:決算|業績)(?:の|実績)?(?:概要|概況|ハイライト|サマリー|ダイジェスト)"
        "|決算.*(?:資料|データ|FAQ|説明会?(?:$|\\())"
    ), "開催|受付|総会|公告|Q&Aプラットフォーム"),
    Rule("m_and_a", "timely", "M&A", (
        "(?<!自己株式の)(?<!自己株式の取得及び)(?<!自己株式に係る取得及び)公開買付|公開買付けへの応募|MBO|TOB|資本(?:・|及び|および)?業務提携|業務資本提携|資本提携|資本参加|経営統合|共同持株会社|売渡請求"
        "|(?<!自己)株式\\(証券コード[^)]*\\)の(?:取得|買付)|(?:株式|持分)の?追加取得|持分の?取得|(?:株式|権益)の一部を?譲渡"
        "|持分法適用(?:関連)?会社(?:化|の異動)|関連会社の異動|子会社(?:等|\\([^)]*\\))の異動"
        "|出資(?:に関する|について|参画|を?決定|契約|の実行|のお知らせ|しました|$)|に出資|への(?:追加|共同|戦略的)?出資"
        "|(?:会社|法人)[」』)]*の?設立|(?:子会社|合弁会社|現地法人|新会社|株式会社[^、]{1,30}).*設立|株式交換|合併"
    ), ("法定事[前後]|出資先|現物出資|KOTOBUKIYA|準備会社|支店|端数"
        "|(?:学校|財団|社団)法人|持株会社体制|周年|年設立|買収への対応|買収防衛|合併記念"
        "|(?:子会社|孫会社|子銀行|グループ|簡易|略式).*合併|合併.*(?:子会社|簡易|略式)")),
    Rule("extraordinary", "timely", "特別・営業外損益", (
        "特別損益|営業外|評価[損益]|引当金|為替差[損益]|減損|売却[損益]|繰延税金|法人税等|持分法による投資|有価証券の?売却"
        "|(?:損失|利益|費用|収益|損益|収入)(?:\\([^)]*\\))?の?(?:計上|発生)|取立不能"
    ), "運用資産"),
    Rule("financing", "timely", "資金調達", (
        "新株式|新株予約権.*(?:発行|払込|取得|消却|割当|募集|資金使途)|新株予約権付社債|増資|募集株式|株式の?売り?出し"
        "|社債(?![務権])|ボンド[」)]*の?発行(?!のお知らせ)|資金使途|第三者割当(?!.*自己株式)|(?:優先|種類)株式の?発行"
    ), f"{_STOCK_PAY}|譲渡報告|行使状況|大量行使|行使結果|行使完了|停止指定(?!条項)|大量転換|(?:価額|株式数)の調整|引き?受け?(?:の?お知らせ|に関する)|増資の?引受"),
    Rule("borrowing", "timely", "資金調達", (
        "シンジケー(?:トローン|ション)|コミットメントライン|当座(?:貸越|借越)|金銭消費貸借|(?:融資|ローン)契約|劣後.*ローン|格付に基づく融資"
        "|による資金調達|財務上の特約"
    )),
    Rule("order", "timely", "受注・契約", (
        "大型契約|落札|ライセンス契約|独占[^、]*契約|供給契約|契約一時金|マイルストー?ン(?!マネジメント)[^、]*(?:受領|達成|発生|対価)|一部変更承認"
        "|(?:製造販売|販売|薬|医療機器|FDA|厚生労働省|厚労省|効能|適応|治験|臨床)[^、]*承認"
    ), "延長|上場承認|総会|譲渡承認|不動産|取消|公開オークション|オークションの落札結果"),
    Rule("capex", "timely", "設備投資", (
        "固定資産の?取得|設備投資|設備の?取得|(?:収益|収益用)不動産の?取得|土地の?取得|生産能力|増産"
        "|(?:工場|製造所|製造棟|生産拠点|生産設備|製造設備|物流センター|配送センター|研究所|発電所|データセンター|新棟|プラント)"
        "[^、]*(?:新設|建設|増設|拡張|竣工|(?<!再)稼働|起工|着工|開設|設立)"
    )),
    Rule("buyback", "timely", "自社株買い", (
        f"(?:{_OWN})(?:の|を)?消却|(?:{_OWN}).*(?:事項|取得枠|立会外(?:買付)?取引|公開買付|市場買付|市場買い付け|買付けについて|消却)"
        f"|(?:{_OWN})(?:の|を)?取得(?:の決定|及び|および|並びに|ならびに|に関する|について|期間)|自社株買"
    ), "公開買付.*応募|端数|^(?!.*(?:事項の決定|消却|取得枠)).*(?:取得|買付け?)の?(?:状況|結果|終了)"),
    Rule("dividend", "timely", "配当", (
        "剰余金の?配当|配当予想|[増減無復]配|(?:記念|特別|中間|期末|四半期)配当|配当(?:方針|政策|の決定|の実施|に関する|について|基準日)"
        "|(?:株主還元|利益配分)(?:に関する|の)?(?:基本)?(?:方針|政策)"
    ), "受取配当|配当金の?(?:受領|受取)|会社からの配当|利回り"),
)

KINDS: dict[str, tuple[Category, str]] = {r.key: (r.category, r.label) for r in RULES}
CORPUS_KINDS = tuple(dict.fromkeys(r.key for r in RULES if r.in_corpus))
TIMELY_LABELS = tuple(dict.fromkeys(r.label for r in RULES if r.category == "timely"))


@lru_cache(maxsize=8192)
def matched(title: str) -> tuple[str, ...]:
    text = _SPACE.sub("", unicodedata.normalize("NFKC", title))
    japanese = bool(_JAPANESE.search(text)) and not _ENGLISH_VERSION.search(text)
    return tuple(dict.fromkeys(
        r.key for r in RULES
        if (japanese or r.english) and re.search(r.words, text) and not (r.unless and re.search(r.unless, text))
    ))


def category(title: str, doc_type: str | None = None) -> tuple[Category, str]:
    found = matched(title)
    if doc_type in TANSHIN_TYPES or "tanshin" in found:
        return KINDS["tanshin"]
    if doc_type in REVISION_TYPES:
        return KINDS[doc_type]
    return KINDS[found[0]] if found else OTHER
