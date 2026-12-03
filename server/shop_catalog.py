"""App identities and fixed destinations used by the shopping executors."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Shop:
    name: str
    android_package: str
    ios_bundle: str
    android_links: tuple[str, ...] = ()
    ios_link: str | None = None

# Android resolves either link against the installed Coupang package. The
# www path is also registered for the iOS app in its associated-domains file.
GOLD_BOX = "https://m.coupang.com/vm/ocd/mypromotion"
GOLD_BOX_NAV = ("https://www.coupang.com/mlp/web/mlp-landing-page?landingId=3712"
                "&sourceType=gm_crm_goldbox&subSourceType=gm_crm_gwsrtcut")

SHOPS = {
    "coupang": Shop("쿠팡", "com.coupang.mobile", "com.coupang.Coupang",
                    android_links=(GOLD_BOX, GOLD_BOX_NAV), ios_link=GOLD_BOX_NAV),
    "toss": Shop("토스쇼핑", "viva.republica.toss", "com.vivarepublica.cash"),
}
