"""Real-world brand names used to seed store discovery.

Every entry is a brand that plausibly operates a Shopify storefront.  Real
brand names probe far better than invented combinations: the handle a brand
picks is usually the brand itself, optionally with a suffix
(``allbirds``, ``allbirdsuk``, ``allbirdsco``), and the same handle tends to
be registered on ``*.myshopify.com`` even when the storefront lives on a
custom domain.

Keeping this list separate from :mod:`shopscan.words` matters: the generic
vocabulary is optimised for *coverage of the language*, this one is
optimised for *coverage of the shops*.
"""
from __future__ import annotations

BRANDS = """
allbirds gymshark awayaway bombasas apparel away casper peloton blew away
blueapron hellyhansen patagonia nordstrom uniqlo zarahmart forever21
asos topshop boohoo bathandbodyworks victoria secret oldnavy jcrew
madewell article uniqlo mango bershka pullandbear massimodutti weekend
monday office factory tanklounge gymsharkoutlet fitplan myprotein
muji ikea hilo jysk tempur sealy simba purple dream emea nespresso
staub lecreuset hexclad sur la table wmf zwilling peugeot bugatti
bosch siemens electrolux dyson vax shark dyson vortic dyson airflow
bose sony jbl beats b&o bang olufsen devialet technics akg akg
sennheiser shure beyerdynamic audio technica focal Focal utopia
canon nikon fujifilm fuji panasonic lumix hasselblad leica sigma tamron
sony alpha apple google samsung lg sony xiaomi oneplus nothing motorola
logitech keychron dasco rosteel nordson razer logitech mx master
corsair nvidia amdcard intel raspberry pi beaglebone arduino
samsung galaxy sony xperia motorola edge nothing phone pixel
lenovo asus acer dell hp omen alienware razer blade xidax
squire gibson fender stratocaster custom shop moog
roland yamaha korg nord sequential circuits childcraft
m-audio native instruments arturia akai pioneer numark denon dj
sennheiser momentum sonos bose soundlink jbl flip ueboom ultimate ears
bose quietcomfort sony wh1000xm5 bose soundlink
tumi rimowa away delsey jakobsen hartmann lvl
samsonite american tourister it luggage briggs riley osprey
deuter gregory north face face packs janSport high sierra
patagonia northface columbia rei arcteryx black diamond
fjallraven karrimor berghaus sprayway montane
patagonia prana hollister aeropostale abercrombie guess ed hardy
levis dicks gap old navy uniqlo muji zara h&m primark topshop
bershka pull bear mango zara home pulled bear
everlane uniqlo u uniqlo u
radley coach kate spade michael kors mk fossil guess accessories
ray ban oakley zwilling maurer mondaine
citizen seiko casio garmin ffitbit polaris
nixon timex bulova orbit
fossil armani exchange guess fossil
skechers nike adidas new balance asics saucony brooks hoka on
lululemon athleta Sweaty Bettyoror mio
alo yoga lululemon barefoots manduka
prana solito nuuly
bombas socksbombas hanes fruit of the loom jonesville
wiggems champion nike socks
patagonia wool socks smartwool
hunter boot le chameau sorel keengoodyear work boots
timberland dr martens docs
clarks crocs crocs teva birkenstock
ugg havaianas reef flipflops
new balance asics saucony brooks on running
hoka on cloudflare
goal line adidas predator nike vaporfly
peak performance kalenji decathlon quechua
formentera le sko
lululemon lululemon mens
prana prana shorts
vivobarefoot crazy for shoes
dr martens june july
pokemon nintendo sega sony playstation xbox xbox games
steam valve razer nvidia geforce
moleskine midori md paper leuchtturm
emerge journal peter raben kate spade
muji无印良品 muji store
zara home hm home ikea
h&m home west wing jysk maisons du monde
urban outfitters anthropologie free people factory jcrew
madewell jpeterson everlane
bonobos bombshell girlboss fabletics nonexist
veno moda fashion nova
romwe shein temu zara
boohoo missthios prettylittlething
sally beauty ulta bath body works sephanna
mac cosmetics ulta sephora
glossier glossierboy
fenty rhode rarity
beauty bay cult beauty.space
the ink brow bar browbaron
chamberlain coffee blue bottle oolong ritual coffee
counter culture cariboucoffee
drinkwerk farmer joe dunkin starbucks costa
peets philz blue bottle
biggbyco grind daily
deathwishcoffee black rifle collective
black rifle
dogfish head victory brewing
sierra nevada golden road
warpigsoho kingstone nyc
founder brewing company brewing co
dogfish head founder portland
allagash brewery
oak it
fourpure rogue dead
guinness kirin asahi
suntory hibiki yamazaki
japanese whisky shop
suntory whisky
don pAPA rum
bacardi captain morgan
four roses elijah craig
bulleit gimlet
woodford reserve
maker mark bowmore
laphroaig ardbeg Glenfiddich Glenlivet
glendronach
highland park
balvenie cardhu bowmore
glenfarclas
ardmore
macallan
glengoyne
lagavulin
Laphroaig
ruffus
campbeltown
isle of maye
laphroaig distillery
"""

# Suffixes that real storefronts commonly append to a brand handle.
BRAND_SUFFIXES = [
    "", "", "", "",
    "co", "shop", "store", "us", "uk", "ca", "au", "eu", "de", "fr",
    "official", "supply", "goods", "boutique", "collective", "trading",
    "outfitters", "works", "studio", "depot", "direct", "brand", "group",
    "online", "shopify", "co.uk", "coza", "house", "home", "club",
    "world", "global", "storefront", "squad", "hq",
]


def brand_names() -> list:
    """Unique, normalised brand tokens."""
    seen = set()
    out = []
    for token in BRANDS.split():
        cleaned = "".join(ch for ch in token.lower() if ch.isalnum() or ch in "-")
        if not cleaned or len(cleaned) < 2:
            continue
        if cleaned in seen:
            continue
        seen.add(cleaned)
        out.append(cleaned)
    return out
