"""Global product category taxonomy.

Shopify stores each organise their catalogue differently: one store uses
"Collection Handles", another uses `product_type`, a third only relies on
free-form tags.  To make 20k stores browsable as one catalogue we normalise
every product onto a single, stable category tree.

Two properties matter for the API:

*   **Stability** - a slug never changes meaning, so stored products stay
    queryable after the taxonomy is extended.
*   **Coverage** - every product lands in exactly one leaf.  Anything we
    cannot confidently classify falls back to ``other`` rather than being
    dropped, so the corpus never loses a product.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

# slug -> (display name, [subcategory slugs])
CATEGORY_TREE: Dict[str, Tuple[str, List[str]]] = {
    "apparel": ("Apparel", [
        "tops", "dresses", "outerwear", "activewear", "swimwear", "underwear",
        "socks", "kids-clothing", "maternity", "workwear", "unisex",
    ]),
    "footwear": ("Footwear", [
        "sneakers", "boots", "sandals", "heels", "flats", "slippers", "work-shoes",
    ]),
    "bags-accessories": ("Bags & Accessories", [
        "backpacks", "handbags", "luggage", "wallets", "belts", "hats-caps",
        "gloves-scarves", "eyewear", "umbrellas",
    ]),
    "jewelry-watches": ("Jewelry & Watches", [
        "necklaces", "earrings", "rings", "bracelets", "watches", "charms",
    ]),
    "beauty": ("Beauty & Personal Care", [
        "skincare", "makeup", "haircare", "fragrance", "bath-body", "oral-care",
        "mens-grooming", "nail-care",
    ]),
    "health-wellness": ("Health & Wellness", [
        "supplements", "vitamins", "protein-nutrition", "fitness-equipment",
        "wellness-devices", "first-aid",
    ]),
    "sports-outdoors": ("Sports & Outdoors", [
        "camping-hiking", "cycling", "running-gear", "team-sports", "yoga-pilates",
        "fishing-hunting", "water-sports", "winter-sports",
    ]),
    "electronics": ("Electronics", [
        "audio", "computers", "mobile-accessories", "cameras", "smart-home",
        "wearables", "gaming", "power-charging",
    ]),
    "home-living": ("Home & Living", [
        "furniture", "kitchen-cookware", "drinkware", "home-decor", "bedding-bath", "lighting",
        "storage-organization", "garden", "appliances", "household-supplies",
    ]),
    "food-beverage": ("Food & Beverage", [
        "coffee-tea", "snacks", "baking", "alcohol", "pantry", "specialty-food",
        "beverages",
    ]),
    "pet-supplies": ("Pet Supplies", [
        "dog", "cat", "fish", "small-animal", "pet-health",
    ]),
    "baby-kids": ("Baby & Kids", [
        "baby-feeding", "baby-essentials", "nursery", "toys", "games",
        "party",
    ]),
    "office-stationery": ("Office & Stationery", [
        "notebooks-journals", "pens-pencils", "desk-accessories", "planners",
        "art-supplies",
    ]),
    "books-media": ("Books & Media", [
        "books", "music-vinyl", "film-media",
    ]),
    "arts-crafts": ("Arts & Crafts", [
        "painting", "sewing", "jewelry-making", "scrapbooking", "craft-kits",
    ]),
    "automotive": ("Automotive", [
        "car-accessories", "car-care", "motorcycle", "tools-equipment",
    ]),
    "industrial": ("Industrial & B2B", [
        "safety-equipment", "restaurant-supply", "packaging", "janitorial",
    ]),
    "other": ("Other", ["uncategorized"]),
}

# Flat slug -> parent slug
LEAF_TO_PARENT: Dict[str, str] = {}
for _parent, (_name, _children) in CATEGORY_TREE.items():
    for _child in _children:
        LEAF_TO_PARENT[_child] = _parent

# All category slugs that may be used as a leaf.
VALID_CATEGORIES = set(LEAF_TO_PARENT) | set(CATEGORY_TREE)

# Ordered keyword rules.  Earlier rules win, so put the most specific first.
# Each rule maps a keyword to a leaf category.
_RULES: List[Tuple[str, str]] = [
    # --- food & beverage -------------------------------------------------
    ("coffee", "coffee-tea"), ("espresso", "coffee-tea"), ("cold brew", "coffee-tea"),
    ("tea", "coffee-tea"), ("matcha", "coffee-tea"), ("chai", "coffee-tea"),
    ("cbd", "supplements"), ("protein", "protein-nutrition"),
    ("vitamin", "vitamins"), ("supplement", "supplements"),
    ("snack", "snacks"), ("cracker", "snacks"), ("chip", "snacks"),
    ("chocolate", "snacks"), ("candy", "snacks"), ("gummy", "snacks"),
    ("baking", "baking"), ("flour", "baking"), ("chocolate baking", "baking"),
    ("wine", "alcohol"), ("beer", "alcohol"), ("whisky", "alcohol"),
    ("whiskey", "alcohol"), ("vodka", "alcohol"), ("liqueur", "alcohol"),
    ("pantry", "pantry"), ("sauce", "pantry"), ("spice", "pantry"),
    ("honey", "pantry"), ("oil", "pantry"), ("vinegar", "pantry"),
    ("drink", "beverages"), ("soda", "beverages"), ("juice", "beverages"),
    ("water bottle", "drinkware"), ("tumbler", "drinkware"), ("bottle", "drinkware"),
    ("kombucha", "beverages"),
    # --- health ----------------------------------------------------------
    ("probiotic", "supplements"), ("creatine", "supplements"),
    ("collagen", "supplements"), ("magnesium", "supplements"),
    ("melatonin", "supplements"), ("serum", "skincare"),
    ("wellness", "wellness-devices"), ("massage gun", "wellness-devices"),
    ("red light", "wellness-devices"), ("first aid", "first-aid"),
    ("bandage", "first-aid"), ("first aid kit", "first-aid"),
    # --- beauty ----------------------------------------------------------
    ("shampoo", "haircare"), ("conditioner", "haircare"), ("hair", "haircare"),
    ("makeup", "makeup"), ("lipstick", "makeup"), ("mascara", "makeup"),
    ("foundation", "makeup"), ("eyeshadow", "makeup"), ("nail", "nail-care"),
    ("fragrance", "fragrance"), ("perfume", "fragrance"), ("cologne", "fragrance"),
    ("candle", "home-decor"), ("soap", "bath-body"), ("lotion", "bath-body"),
    ("body wash", "bath-body"), ("deodorant", "bath-body"), ("shower", "bath-body"),
    ("toothbrush", "oral-care"), ("toothpaste", "oral-care"), ("floss", "oral-care"),
    ("razor", "mens-grooming"), ("grooming", "mens-grooming"), ("beard", "mens-grooming"),
    ("skincare", "skincare"), ("moisturizer", "skincare"), ("cleanser", "skincare"),
    ("sunscreen", "skincare"), ("spf", "skincare"),
    # --- apparel ---------------------------------------------------------
    ("shirt", "tops"), ("t-shirt", "tops"), ("tee", "tops"), ("tshirt", "tops"),
    ("blouse", "tops"), ("top", "tops"), ("hoodie", "tops"), ("sweatshirt", "tops"),
    ("sweater", "tops"), ("cardigan", "tops"), ("tank", "tops"), ("polo", "tops"),
    ("dress", "dresses"), ("jumpsuit", "dresses"), ("gown", "dresses"),
    ("jacket", "outerwear"), ("coat", "outerwear"),
    ("blazer", "outerwear"), ("vest", "outerwear"), ("rain jacket", "outerwear"),
    ("parka", "outerwear"), ("winter", "winter-sports"), ("puffer", "outerwear"),
    ("legging", "activewear"), ("leggings", "activewear"), ("sports bra", "activewear"),
    ("gym", "activewear"), ("yoga", "yoga-pilates"), ("performance", "activewear"),
    ("swimsuit", "swimwear"), ("swim", "swimwear"), ("bikini", "swimwear"),
    ("underwear", "underwear"), ("bralette", "underwear"), ("panties", "underwear"),
    ("sock", "socks"), ("socks", "socks"),
    ("workwear", "workwear"), ("scrub", "workwear"), ("chef coat", "workwear"),
    ("maternity", "maternity"), ("pregnancy", "maternity"),
    ("baby", "kids-clothing"), ("toddler", "kids-clothing"), ("kids", "kids-clothing"),
    ("unisex", "unisex"),
    # --- footwear --------------------------------------------------------
    ("sneaker", "sneakers"), ("shoes", "sneakers"), ("shoe", "sneakers"),
    ("runner", "running-gear"), ("trainer", "sneakers"), ("sandal", "sandals"),
    ("boot", "boots"), ("heel", "heels"), ("pump", "heels"), ("loafer", "flats"),
    ("flat", "flats"), ("slipper", "slippers"), ("clog", "work-shoes"),
    ("safety shoe", "work-shoes"),
    # --- bags & accessories ---------------------------------------------
    ("backpack", "backpacks"), ("rucksack", "backpacks"), ("daypack", "backpacks"),
    ("handbag", "handbags"), ("purse", "handbags"), ("tote", "handbags"),
    ("crossbody", "handbags"), ("luggage", "luggage"), ("suitcase", "luggage"),
    ("wallet", "wallets"), ("card holder", "wallets"), ("belt", "belts"),
    ("hat", "hats-caps"), ("cap", "hats-caps"), ("beanie", "hats-caps"),
    ("glove", "gloves-scarves"), ("scarf", "gloves-scarves"), ("beanie", "gloves-scarves"),
    ("sunglasses", "eyewear"), ("eyewear", "eyewear"), ("glasses", "eyewear"),
    ("umbrella", "umbrellas"),
    # --- jewelry ---------------------------------------------------------
    ("necklace", "necklaces"), ("earring", "earrings"), ("ring", "rings"),
    ("bracelet", "bracelets"), ("pendant", "necklaces"), ("chain", "necklaces"),
    ("watch", "watches"), ("jewel", "jewelry-making"), ("charm", "charms"),
    # --- sports & outdoors ----------------------------------------------
    ("camping", "camping-hiking"), ("tent", "camping-hiking"), ("hiking", "camping-hiking"),
    ("backpacking", "camping-hiking"), ("sleeping bag", "camping-hiking"),
    ("bicycle", "cycling"), ("bike", "cycling"), ("cycling", "cycling"),
    ("treadmill", "fitness-equipment"), ("dumbbell", "fitness-equipment"),
    ("resistance band", "fitness-equipment"), ("kettlebell", "fitness-equipment"),
    ("dumbbell", "fitness-equipment"), ("tennis", "team-sports"),
    ("basketball", "team-sports"), ("soccer", "team-sports"), ("baseball", "team-sports"),
    ("golf", "team-sports"), ("skate", "team-sports"), ("snowboard", "winter-sports"),
    ("ski", "winter-sports"), ("fish", "fishing-hunting"),
    ("surf", "water-sports"), ("paddle", "water-sports"), ("swim gear", "water-sports"),
    # --- electronics -----------------------------------------------------
    ("headphone", "audio"), ("earbud", "audio"), ("speaker", "audio"),
    ("headphone", "audio"), ("turntable", "music-vinyl"), ("vinyl", "music-vinyl"),
    ("laptop", "computers"), ("keyboard", "computers"), ("mouse", "computers"),
    ("monitor", "computers"), ("desktop", "computers"), ("ram", "computers"),
    ("iphone", "mobile-accessories"), ("phone case", "mobile-accessories"),
    ("smartphone", "mobile-accessories"), ("tablet case", "mobile-accessories"),
    ("screen protector", "mobile-accessories"), ("charger", "power-charging"), ("power bank", "power-charging"),
    ("cable", "power-charging"), ("battery", "power-charging"),
    ("camera", "cameras"), ("lens", "cameras"), ("tripod", "cameras"),
    ("smart home", "smart-home"), ("smart", "smart-home"), ("alexa", "smart-home"),
    ("google home", "smart-home"), ("smartwatch", "wearables"),
    ("fitness tracker", "wearables"), ("gaming", "gaming"), ("console", "gaming"),
    ("controller", "gaming"), ("nintendo", "gaming"), ("playstation", "gaming"),
    ("xbox", "gaming"), ("steam", "gaming"),
    # --- home & living ---------------------------------------------------
    ("furniture", "furniture"), ("chair", "furniture"), ("table", "furniture"),
    ("sofa", "furniture"), ("couch", "furniture"), ("desk", "furniture"),
    ("mattress", "furniture"), ("pillow", "bedding-bath"), ("cushion", "bedding-bath"),
    ("bedding", "bedding-bath"), ("sheet", "bedding-bath"), ("towel", "bedding-bath"),
    ("bath", "bedding-bath"), ("mat", "home-decor"),
    ("cookware", "kitchen-cookware"), ("pan", "kitchen-cookware"),
    ("skillet", "kitchen-cookware"), ("saucepan", "kitchen-cookware"),
    ("cookbook", "books"),
    ("knife", "kitchen-cookware"), ("pot", "kitchen-cookware"),
    ("kitchen", "kitchen-cookware"), ("mug", "kitchen-cookware"),
    ("blender", "appliances"), ("toaster", "appliances"), ("mixer", "appliances"),
    ("air fryer", "appliances"), ("kettle", "appliances"),
    ("deco", "home-decor"), ("wall art", "home-decor"), ("vase", "home-decor"),
    ("rug", "home-decor"), ("curtain", "home-decor"), ("cushion", "home-decor"),
    ("light", "lighting"), ("lamp", "lighting"), ("chandelier", "lighting"),
    ("storage", "storage-organization"), ("organizer", "storage-organization"),
    ("garden", "garden"), ("plant", "garden"), ("planter", "garden"),
    ("cleaning", "household-supplies"), ("laundry", "household-supplies"),
    ("trash", "household-supplies"), ("detergent", "household-supplies"),
    # --- pet -------------------------------------------------------------
    ("dog", "dog"), ("cat", "cat"), ("puppy", "dog"), ("kitten", "cat"),
    ("litter", "cat"), ("leash", "dog"), ("collar", "dog"), ("kibble", "dog"),
    ("pet food", "pet-health"), ("aquarium", "fish"), ("hamster", "small-animal"),
    ("rabbit", "small-animal"),
    # --- baby & kids -----------------------------------------------------
    ("diaper", "baby-essentials"), ("pacifier", "baby-essentials"),
    ("stroller", "baby-essentials"), ("car seat", "baby-essentials"),
    ("bottle", "baby-feeding"), ("nursery", "nursery"), ("crib", "nursery"),
    ("toy", "toys"), ("puzzle", "games"), ("board game", "games"),
    ("doll", "toys"), ("lego", "toys"), ("plush", "toys"), ("party", "party"),
    # --- office & stationery --------------------------------------------
    ("notebook", "notebooks-journals"), ("journal", "notebooks-journals"),
    ("diary", "planners"), ("planner", "planners"), ("calendar", "planners"),
    ("pen", "pens-pencils"), ("pencil", "pens-pencils"), ("marker", "pens-pencils"),
    ("crayon", "art-supplies"), ("paint", "painting"), ("brush", "painting"),
    ("canvas", "painting"), ("paper", "art-supplies"), ("sketch", "painting"),
    ("desk", "desk-accessories"), ("stapler", "desk-accessories"),
    ("printer", "desk-accessories"), ("toner", "desk-accessories"),
    # --- books & media ---------------------------------------------------
    ("book", "books"), ("novel", "books"), ("cookbook", "books"),
    ("paperback", "books"), ("hardcover", "books"), ("magazine", "books"),
    ("cd", "film-media"), ("dvd", "film-media"), ("blu-ray", "film-media"),
    # --- arts & crafts ---------------------------------------------------
    ("yarn", "sewing"), ("fabric", "sewing"), ("thread", "sewing"),
    ("sewing", "sewing"), ("embroidery", "sewing"), ("knit", "sewing"),
    ("bead", "jewelry-making"), ("resin", "jewelry-making"),
    ("scrapbook", "scrapbooking"), ("sticker", "scrapbooking"),
    ("craft", "craft-kits"), ("diy", "craft-kits"),
    # --- automotive / industrial ----------------------------------------
    ("car", "car-accessories"), ("auto", "car-accessories"), ("vehicle", "car-accessories"),
    ("car wax", "car-care"), ("car wash", "car-care"), ("oil filter", "car-care"),
    ("motorcycle", "motorcycle"), ("helmet", "motorcycle"),
    ("tool", "tools-equipment"), ("drill", "tools-equipment"),
    ("wrench", "tools-equipment"), ("saw", "tools-equipment"),
    ("safety vest", "safety-equipment"), ("gloves", "safety-equipment"),
    ("hard hat", "safety-equipment"), ("respirator", "safety-equipment"),
    ("restaurant", "restaurant-supply"), ("commercial", "restaurant-supply"),
    ("packaging", "packaging"), ("shipping", "packaging"),
    ("janitorial", "janitorial"), ("mop", "janitorial"), ("cleaner", "janitorial"),
]

# Pre-compile the rules for speed: list of (compiled regex, category).
# The optional plural suffix lets one rule cover "shoe" and "shoes".
_COMPILED: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"(?<![a-z])" + re.escape(kw) + r"(?:s|es)?(?![a-z])"), cat)
    for kw, cat in _RULES
    if isinstance(kw, str)
]

_TOKEN_SPLIT = re.compile(r"[^a-z0-9]+")


def _tokens(text: str) -> List[str]:
    return [t for t in _TOKEN_SPLIT.split(text.lower()) if t]


def classify(*sources: Optional[str]) -> str:
    """Return the leaf category slug for the first confident match.

    ``sources`` are searched in order of authority: store collection titles,
    then the Shopify ``product_type``, then product tags, then the title.
    The first source that yields a match wins, so a curated collection
    ("Summer Dresses") outranks a generic tag.
    """
    for source in sources:
        if not source:
            continue
        text = source.lower()
        # Exact/whole-phrase match first - strongest signal.
        for pattern, category in _COMPILED:
            if pattern.search(text):
                return category
        # Fall back to token-level matching for compound terms.
        tokens = set(_tokens(text))
        if tokens:
            for keyword, category in _RULES:
                if not isinstance(keyword, str):
                    continue
                parts = set(_tokens(keyword))
                if parts and parts.issubset(tokens):
                    return category
    return "uncategorized"


def parent_of(category: str) -> str:
    return LEAF_TO_PARENT.get(category, category)


def category_path(category: str) -> List[str]:
    parent = parent_of(category)
    return [parent, category] if parent != category else [category]


def display_name(category: str) -> str:
    parent = parent_of(category)
    if parent == category:
        return CATEGORY_TREE.get(category, (category.replace("-", " ").title(), []))[0]
    child_names = CATEGORY_TREE.get(parent, ("", []))[1]
    for name in child_names:
        if name == category:
            return name.replace("-", " ").title()
    return category.replace("-", " ").title()


def all_categories() -> List[Dict[str, object]]:
    """Full taxonomy as a nested structure ready for the /categories endpoint."""
    out = []
    for slug, (name, children) in CATEGORY_TREE.items():
        out.append({
            "slug": slug,
            "name": name,
            "children": [
                {"slug": child, "name": display_name(child)} for child in children
            ],
        })
    return out
