class NoFeeds:
    def valuation(self, date):
        return []

    def margin_alert(self, pub_date):
        return []

    def margin_interest(self, date=None, published_date=None):
        return []

    def index_bars(self, date):
        return []

    def short_ratio(self, date):
        return []

    def short_sale_report(self, disc_date):
        return []
