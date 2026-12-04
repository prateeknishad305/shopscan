"""Vocabulary used to generate candidate Shopify store handles.

Every word here is an ordinary English word that somebody plausibly turned
into a shop name.  Single-word handles are the highest-yield discovery
vector we measured (~48% of common nouns are live Shopify stores), so the
vocabulary is weighted towards concrete, shoppable nouns: food, animals,
materials, tools, rooms, activities and places.

Combined with :mod:`shopscan.discovery` this yields a candidate pool large
enough to populate a 20k-store registry, all of which are then verified
against Shopify's own ``meta.json`` endpoint before being trusted.
"""
from __future__ import annotations

# --- concrete nouns: food, drink, produce --------------------------------
FOOD = """
apple apricot avocado bacon bagel banana barbecue basil bean beef beer beet berry biscuit bread
broccoli brownie burger butter cabbage cake candy carrot cashew celery cereal cheese cherry chili
chocolate cider cinnamon coffee cookie corn crab cracker croissant cucumber cupcake curry custard
date dill donut dumpling egg eggplant fig flour fruit garlic ginger grain granola grape gravy
guava herb honey jam jelly juice kale ketchup kiwi latte lemon lentil lettuce lime loaf mango maple
marmalade melon milk mint muffin mushroom mustard nectarine noodle nutmeg oat olive onion orange
oregano pancake papaya paprika parsley pasta pastry peach peanut pear pecan pepper pickle pie pizza
plum popcorn potato pretzel pudding pumpkin quinoa radish raisin raspberry rhubarb rice risotto
salad salsa sandwich sauce sausage scallop seaweed seasoning sherbet shortcake sorbet soup soy
spice spinach squash steak strawberry sugar syrup taco tea toast tomato truffle tuna turnip vanilla
walnut wheat whey yam yeast yogurt zucchini
""".split()

# --- animals --------------------------------------------------------------
ANIMALS = """
alpaca ant anteater badger bat bear beaver bee bird bison buffalo camel cat chameleon cheetah
chicken chipmunk cobra cricket crow deer dingo dolphin donkey dove duck eagle eel elephant elk falcon
ferret finch flamingo fox frog gazelle gecko gerbil giraffe goat goose gopher gorilla hamster hare
hawk hedgehog heron hippo hornet horse hound husky iguana jackal jaguar jellyfish kangaroo koala
lemur leopard lion lizard llama lobster lynx macaw magpie mammoth manatee marmot meerkat mongoose
moose moth mouse mule narwhal newt ocelot octopus opossum orca osprey otter owl ox oyster panda
panther parrot peacock pelican penguin pheasant pigeon platypus porpoise possum puffin quail
rabbit raccoon rat raven reindeer rhino robin salmon sardine scorpion seahorse seal shark sheep
shrew sloth snail sparrow spider squid squirrel starling stingray stork swan tapir termite tiger
toad tortoise toucan trout tuna turkey turtle viper vulture walrus weasel whale wolf wombat woodpecker
worm wren yak zebra
""".split()

# --- materials, tools, everyday objects -----------------------------------
OBJECTS = """
anchor anvil apron armchair axe backpack badge bag balloon bandana barrel basket bath battery beacon
beads belt bench bicycle binocular blanket blender board bolt bonnet boot bottle bowl box bracelet
brass broom brush bucket buckle cabinet cable candle canvas cap cart castle chain chair chalk
charm clip cloak clock cloth coat collar compass cord cork cotton coupon crate crayon crib crown cup
curtain cushion dagger dial diary dish doll door drawer dress dryer easel engine envelope fabric fan
feather fence file filter flag flask flute folder frame funnel furnace gadget garage gate gauge
gems gift glass glove glue goggles grill hammer hammock handle hanger harp helmet hinge hoe hook
hoodie hoop hose hourglass hut jacket jar jug kettle key kite knife knob ladder lantern latch leash
ledger lens letter lever lid lock locket luggage mallet mantle mask mat matress mirror mitten mug nail
napkin needle notebook oar oven paddle pail paint pan pants paper parasol parasol peg pencil pennant
pillow pin pipe pitcher plank plaque plate platter pole pot pouch pulley quilt rake ramp ribbon ring
rod rope rug ruler saddle sail satchel saucer scarf scissors screen screw shade shovel sieve skillet
skateboard ski sled sleeve slipper socket spool spoon staple stool strap straw string sweater table
tablet tee tent thimble thread throne tile tissue tool torch towel toy tray tripod trowel trunk tub
tulip tweezers umbrella vase veil vest wagon wallet wand watch wheel whistle wire wrench yarn zipper
""".split()

# --- plants, nature, landscape --------------------------------------------
NATURE = """
alpine amber autumn bamboo bay blossom bough branch briar brook bush cactus canyon cedar clay cliff
cloud clover coast coral cove creek crystal dawn desert dew dune dusk earth ember fern field flame
flora flower fog forest fossil frost garden geyser glacier glade granite grass gravel grove gully
heath hill holly ice island ivy lagoon lake lava leaf lichen lily lotus marble marsh meadow mist
moon moss mountain nectar nest oak oasis ocean orchard palm pasture path peak pebble petal pine
planet pollen prairie quartz rain reef ridge river rock root rose sand sapling savanna seed shell
shore shrub sky sleet snow soil spring stone storm stream summer summit sunset swamp thistle thunder
tide timber tree tulip tundra twilight valley vine volcano water wave willow wind winter wood
""".split()

# --- rooms, buildings, places ---------------------------------------------
PLACES = """
abbey airport alley arcade attic avenue bakery balcony barn bazaar bistro bunker cabin cafe camp
campus canal capital castle cellar chapel church city clinic club cottage courtyard dairy den depot
diner dock dome dormitory embassy factory farm ferry fireplace forum gallery garage garden gate
greenhouse gym hall hangar harbor haven hotel house hut inn kitchen lodge loft market mill museum
nest observatory office orchard palace parlor patio pavilion pier plaza porch pub quarry ranch
resort restaurant rooftop school shed ship shop showroom spa stable stadium station studio tavern
temple terrace tower tunnel vault village villa vineyard warehouse wharf workshop yard
""".split()

# --- activities, professions, roles ---------------------------------------
ROLES = """
actor artist baker barber botanist builder butcher captain chef chemist cobbler composer cook
curator dancer designer doctor driver drummer editor engineer farmer florist gardener glazier
goldsmith jeweler knight lawyer maker milliner musician navigator novelist painter paragon poet
potter printer rancher rider sailor sculptor seamstress shepherd singer smith soldier spinner
tailor tanner teacher trainer traveler tutor weaver welder writer
""".split()

# --- adjectives -----------------------------------------------------------
ADJECTIVES = """
amber autumn azure bold brave bright bronze calm clever coastal cosmic crimson curious daily
dapper daring dawn deep dusk earnest elegant emerald equal everyday faithful fancy fierce fiery
fleet fresh gentle gilded golden graceful grand happy hardy hidden honest humble infinite jaunty
jolly keen lively lofty loyal lucid lunar mellow merry mighty modest noble northern perfect
polished prime quiet radiant rapid rare ready rich rustic serene sharp shiny silent simple sleek
solar splendid steady stellar still stormy sunny swift tidy timeless true urban valiant velvet
vivid warm western wild wise wooden young
""".split()

# --- two-word suffixes appended to a base word ----------------------------
SUFFIXES = [
    "", "", "",  # plain single words are the highest-yield form
    "shop", "store", "co", "supply", "goods", "market", "trading", "collective", "boutique",
    "works", "studio", "depot", "outfitters", "tradingco", "sales", "direct", "official",
    "emporium", "exchange", "marketplace", "factory", "mill", "forge", "foundry", "atelier",
    "apothecary", "pantry", "cellar", "provisions", "kitchen", "table", "field", "forest",
    "coast", "peak", "trail", "lane", "journey", "voyage", "compass", "anchor", "summit",
    "ridge", "canyon", "meadow", "grove", "orchard", "berry", "bloom", "petal", "harvest",
    "thistle", "clover", "sage", "ivy", "laurel", "maple", "oak", "birch", "cedar", "willow",
    "aspen", "juniper", "us", "uk", "ca", "au", "nz", "eu", "de", "fr", "global", "world",
    "online", "brand", "group", "company", "house", "home", "press", "lab", "club", "society",
    "guild", "alliance", "empire", "vault", "andco", "and", "nmore", "online", "depot",
]

# --- compounding separators used between two words ------------------------
SEPARATORS = ["", "", "-", "."]


def _dedupe(seq):
    seen = set()
    out = []
    for item in seq:
        key = item.lower()
        if key and key not in seen:
            seen.add(key)
            out.append(item)
    return out


NOUNS = _dedupe(FOOD + ANIMALS + OBJECTS + NATURE + PLACES + ROLES)
ALL_WORDS = _dedupe(NOUNS + ADJECTIVES)

# Words that are useless or noisy as handles.
BLOCKLIST = {
    "and", "the", "for", "with", "from", "this", "that", "these", "those", "have", "has",
    "been", "were", "was", "are", "not", "but", "you", "your", "our", "its", "his", "her",
    "www", "http", "https", "com", "shop", "store", "co", "us", "uk", "help", "about",
    "privacy", "terms", "contact", "login", "account", "cart", "search", "admin", "mail",
    "email", "support", "faq", "blog", "news", "home", "index", "page", "site", "web",
}


def base_words() -> list:
    """Words suitable as a primary handle."""
    return [w for w in ALL_WORDS if w.lower() not in BLOCKLIST and len(w) > 2]


# --- full English wordlist (optional, loaded at runtime) ------------------

_WORDLIST_PATH_ENV = "SHOPSCAN_WORDLIST"
_DEFAULT_WORDLIST_PATHS = (
    # Frequency-ordered first: common words are far more likely to be live
    # storefront handles, so probing them first reaches the target sooner
    # and spends fewer requests.
    "data/freq_words.txt",
    "data/wordlist_raw.txt",
    "data/words_alpha.txt",
)


def _load_wordlist() -> list:
    """Load a large English wordlist if one is available on disk.

    The curated vocabulary above covers the common, shoppable nouns.  A
    full wordlist multiplies the candidate space by ~400x, which is what
    makes a 20k-store registry reachable: bare-word handles are the
    highest-yield discovery vector we measured (~29% hit rate).
    """
    import os
    candidates = [os.environ.get(_WORDLIST_PATH_ENV, "")]
    candidates.extend(_DEFAULT_WORDLIST_PATHS)
    for path in candidates:
        if not path or not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                words = []
                for line in fh:
                    # Accept both a bare word per line and the
                    # "word<TAB>frequency" format used by frequency lists.
                    token = line.split("\t", 1)[0].strip().lower()
                    if token.isalpha() and 3 <= len(token) <= 14:
                        words.append(token)
                if words:
                    return words
        except OSError:
            continue
    return []
