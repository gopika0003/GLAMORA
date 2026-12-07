"""
Mix & Match rating: how well a set of clothing items works as one outfit, scored 0 to 100.

The vision AI (ai_utils.analyze_cloth) reads each photo when it is uploaded and stores what it sees:
the category, colour, style of bottom (subtype), overall style and whether it is plain or printed.
This module turns those tags into a rating with four factors, each scored 0 to 100:

  Colour      colour harmony on the colour wheel: neutrals, tonal, analogous and complementary
              pairings, plus a chart of classic combinations (color_matching.py)
  Type        whether the garments are meant to be worn together (a top with a bottom, a blazer
              over a shirt, a kurti with leggings), using the same garment rules as the try-on
  Style       whether their styles agree (casual, smart, ethnic, party, sporty), and that two
              busy prints are not competing
  Complete    whether the set is a whole, wearable outfit or still needs a piece

The overall score is the weighted average (WEIGHTS). A combination that cannot be worn together,
such as two bottoms or a saree with jeans, is capped at 35 whatever its colours, and an outfit with
one clearly weak factor is capped at "Fair match" (WEAK_CAPS).
The same rating ranks the pairs on the Outfit Suggestions page.
"""
from itertools import combinations

from .color_matching import COMPATIBILITY_CHART
from .tryon_ai import slot_of, sort_outfit

WEIGHTS = {'colour': 0.35, 'type': 0.25, 'style': 0.25, 'complete': 0.15}
WRONG_TYPE_CAP = 35
# one clearly weak factor (clashing colours, mixed styles, a missing piece) keeps the outfit at "Fair" at best,
# however good the rest is: below 50 caps the score at 64, below 60 at 70
WEAK_CAPS = (64, 70)

# hue on the colour wheel (degrees); None for neutrals, which go with almost anything
HUES = {
    'Red': 0, 'Maroon': 350, 'Pink': 335, 'Light Pink': 345, 'Orange': 28, 'Mustard': 45, 'Gold': 45,
    'Yellow': 55, 'Olive': 75, 'Green': 125, 'Teal': 180, 'Light Blue': 200, 'Blue': 218, 'Dark Blue': 225,
    'Purple': 280, 'Lavender': 270,
}
NEUTRALS = {'Black', 'White', 'Gray', 'Dark Gray', 'Charcoal', 'Beige', 'Cream', 'Silver', 'Tan', 'Khaki',
            'Navy', 'Brown'}
SOFT = {'Light Pink', 'Lavender', 'Light Blue', 'Cream', 'Beige'}   # pastels soften a contrast
DENIM_COLOURS = {'Blue', 'Dark Blue', 'Light Blue', 'Navy', 'Black', 'Gray'}
NEUTRAL_CLASHES = {frozenset({'Black', 'Navy'}): 66, frozenset({'Black', 'Brown'}): 62,
                   frozenset({'Navy', 'Brown'}): 72}

STYLE_NAMES = {'casual': 'casual', 'smart': 'smart', 'ethnic': 'ethnic', 'party': 'party', 'sporty': 'sporty'}
STYLE_PAIRS = {
    frozenset({'casual', 'smart'}): 74, frozenset({'casual', 'party'}): 70, frozenset({'casual', 'ethnic'}): 66,
    frozenset({'casual', 'sporty'}): 82, frozenset({'smart', 'party'}): 82, frozenset({'smart', 'ethnic'}): 62,
    frozenset({'smart', 'sporty'}): 35, frozenset({'party', 'ethnic'}): 72, frozenset({'party', 'sporty'}): 40,
    frozenset({'ethnic', 'sporty'}): 30,
}
KURTI_BOTTOMS = {'legging', 'palazzo', 'jean', 'trouser'}


def _kind(c):
    return c.subtype if c.subtype and c.subtype != 'none' else c.category


BOTTOM_NAMES = {'jean': 'jeans', 'legging': 'leggings', 'trouser': 'trousers', 'palazzo': 'palazzo pants',
                'skirt': 'a skirt', 'shorts': 'shorts', 'pants': 'pants', 'bottom': 'a bottom'}


def _bottom_name(c):
    """How a bottom reads in a sentence: 'jeans', 'a skirt', 'palazzo pants'."""
    return BOTTOM_NAMES.get(_kind(c), _kind(c))


def _colour_name(c):
    return 'denim' if _kind(c) == 'jean' and c.color in DENIM_COLOURS else (c.color or 'Unknown')


def style_of(c):
    """The item's style as tagged by the AI; for older items without a tag, read from its type."""
    if c.style in STYLE_NAMES:
        return c.style
    kind = _kind(c)
    if c.category in ('saree', 'kurti', 'traditional') or kind == 'palazzo':
        return 'ethnic'
    if c.category in ('suit', 'blazer') or kind == 'trouser':
        return 'smart'
    if c.category == 'dress':
        return 'party' if c.color in ('Black', 'Red', 'Maroon', 'Gold', 'Silver', 'Navy') else 'casual'
    return 'casual'


# ---------------------------------------------------------------- colour

def _pair_colour(a, b):
    """(score, reason) for two items' colours."""
    ca, cb = a.color or 'Unknown', b.color or 'Unknown'
    if 'Unknown' in (ca, cb):
        return 70, "one colour couldn't be read, so the colour score is a neutral guess"
    if _colour_name(a) == 'denim' or _colour_name(b) == 'denim':
        other = cb if _colour_name(a) == 'denim' else ca
        return 86, f'denim goes with almost any colour, including {other.lower()}'
    if ca == cb:
        if ca in NEUTRALS:
            return 86, f'all-{ca.lower()} is a clean, tonal look'
        return 76, f'head-to-toe {ca.lower()} is bold; a neutral piece would break it up'
    chart = COMPATIBILITY_CHART.get((ca, cb)) or COMPATIBILITY_CHART.get((cb, ca))
    if chart:
        return chart, f'{ca.lower()} and {cb.lower()} is a classic pairing'
    pair = frozenset({ca, cb})
    if pair in NEUTRAL_CLASHES:
        return NEUTRAL_CLASHES[pair], f'{ca.lower()} and {cb.lower()} are close enough to look like a mismatch'
    if ca in NEUTRALS and cb in NEUTRALS:
        return 84, f'{ca.lower()} and {cb.lower()} are both neutrals, so they sit together easily'
    if ca in NEUTRALS or cb in NEUTRALS:
        neutral, colour = (ca, cb) if ca in NEUTRALS else (cb, ca)
        return 82, f'{neutral.lower()} is a neutral that lets the {colour.lower()} stand out'
    ha, hb = HUES.get(ca), HUES.get(cb)
    if ha is None or hb is None:
        return 65, f'{ca.lower()} and {cb.lower()} are an unusual pairing'
    d = abs(ha - hb) % 360
    d = min(d, 360 - d)
    soft = bool({ca, cb} & SOFT)
    if d <= 35:
        return 80, f'{ca.lower()} and {cb.lower()} sit side by side on the colour wheel (analogous)'
    if d >= 140:
        return (78 if soft else 72), f'{ca.lower()} and {cb.lower()} are opposite on the colour wheel, a bold contrast'
    if d <= 70:
        return (64 if soft else 56), f'{ca.lower()} and {cb.lower()} are near each other but not close enough, so they can clash'
    return (60 if soft else 48), f'{ca.lower()} and {cb.lower()} compete for attention'


def colour_factor(items):
    pairs = [_pair_colour(a, b) for a, b in combinations(items, 2)]
    worst = min(pairs, key=lambda p: p[0])
    mean = sum(p[0] for p in pairs) / len(pairs)
    score = 0.6 * worst[0] + 0.4 * mean
    strong = {c.color for c in items if c.color in HUES and _colour_name(c) != 'denim'}
    note = worst[1]
    if len(strong) >= 3:
        score -= 12
        note = 'three or more strong colours make the outfit busy'
    return round(max(0, min(100, score))), note


# ---------------------------------------------------------------- garment types

def type_factor(items):
    """(score, reason): are these garments meant to be worn together?"""
    slots = [slot_of(c) for c in items]
    solos = [c for c in items if slot_of(c) == 'solo']
    if solos:
        what = 'a saree' if solos[0].category == 'saree' else 'a dress'
        return 15, f'{what} is worn on its own, not with other garments'
    uppers = [c for c in items if slot_of(c) == 'upper']
    layers = [c for c in items if slot_of(c) == 'layer']
    lowers = [c for c in items if slot_of(c) == 'lower']
    if len(lowers) > 1:
        return 15, 'two bottoms cannot be worn together'
    if len(uppers) > 1:
        return 25, 'two tops compete for the same place'
    if len(layers) > 1:
        return 30, 'two outer layers on top of each other is too much'
    if layers and uppers:
        layer, top = layers[0], uppers[0]
        if layer.category in ('suit', 'blazer') and top.category in ('shirt', 'top'):
            return 95, f'a {layer.category} layered over a {_kind(top)} is a sharp combination'
        return 40, f'a {_kind(layer)} over a {_kind(top)} is an unusual layering'
    if uppers and lowers:
        top, bottom = uppers[0], lowers[0]
        if top.category == 'kurti':
            sub = _kind(bottom)
            if sub in KURTI_BOTTOMS:
                return 95, f'a kurti with {_bottom_name(bottom)} is a natural pairing'
            if sub == 'skirt':
                return 60, 'a kurti over a skirt is an unusual pairing'
            return 40, f'a kurti is usually worn with leggings, palazzos or jeans, not {_bottom_name(bottom)}'
        return 95, f'a {_kind(top)} with {_bottom_name(bottom)} is a well-matched top and bottom'
    if layers and lowers:
        layer = layers[0]
        if layer.category == 'traditional':
            return 90, 'a kurta over pants is a classic pairing'
        return 85, f'a {layer.category} with pants works as a set'
    # a single garment (or a top / bottom only) is fine by type; completeness says what is missing
    return 90, 'the pieces are worn in the right places'


# ---------------------------------------------------------------- style

def style_factor(items):
    styles = [style_of(c) for c in items]
    scores = []
    for (a, sa), (b, sb) in combinations(zip(items, styles), 2):
        if sa == sb:
            scores.append((100, f'both pieces are {sa}'))
        elif 'kurti' in (a.category, b.category) and 'jean' in (_kind(a), _kind(b)):
            scores.append((86, 'kurti with jeans is a popular fusion look'))
        else:
            scores.append((STYLE_PAIRS.get(frozenset({sa, sb}), 60), f'it mixes {sa} and {sb} styles'))
    score, note = min(scores, key=lambda s: s[0])
    if all(s[0] == 100 for s in scores):
        note = f'every piece is {styles[0]}, so the look is consistent'
    elif score >= 74:
        note = f'{note}, which still works together'
    printed = [c for c in items if c.pattern == 'printed']
    if len(printed) >= 2:
        score -= 18
        note = 'two printed pieces compete; pair a print with something plain'
    elif len(printed) == 1 and len(items) > 1:
        score += 4
        note = f'{note}; the plain piece lets the print stand out'
    return round(max(0, min(100, score))), note


# ---------------------------------------------------------------- completeness

def complete_factor(items):
    cats = {c.category for c in items}
    slots = {slot_of(c) for c in items}
    if 'solo' in slots:
        return (100, 'it is a complete outfit on its own') if len(items) == 1 else (40, 'pick the one-piece on its own')
    has_top = bool(slots & {'upper', 'layer'})
    has_bottom = 'lower' in slots
    if has_top and has_bottom:
        if 'blazer' in cats and 'upper' not in slots:
            return 55, 'add a shirt or top under the blazer to finish it'
        return 100, 'it covers top and bottom, so it is ready to wear'
    if 'suit' in cats:
        return 100, 'a suit is a complete outfit'
    if 'traditional' in cats:
        return 75, 'add pants or a churidar to complete the kurta'
    if has_top:
        return 40, 'add a bottom to finish the look'
    return 40, 'add a top to finish the look'


# ---------------------------------------------------------------- overall

def label_for(score):
    if score >= 85:
        return 'Excellent match'
    if score >= 72:
        return 'Good match'
    if score >= 58:
        return 'Fair match'
    return 'Poor match'


def rate_outfit(items):
    """Rate a set of 2 or more items. Returns the score, a label, the four factors and a short explanation."""
    items = sort_outfit(items)
    colour, colour_note = colour_factor(items)
    kind, kind_note = type_factor(items)
    style, style_note = style_factor(items)
    complete, complete_note = complete_factor(items)
    score = round(colour * WEIGHTS['colour'] + kind * WEIGHTS['type'] + style * WEIGHTS['style']
                  + complete * WEIGHTS['complete'])
    if kind < 40:
        score = min(score, WRONG_TYPE_CAP)
    weakest = min(colour, style, complete)
    if weakest < 50:
        score = min(score, WEAK_CAPS[0])
    elif weakest < 60:
        score = min(score, WEAK_CAPS[1])

    factors = [
        {'key': 'colour', 'name': 'Colour harmony', 'score': colour, 'note': colour_note},
        {'key': 'type', 'name': 'Garment types', 'score': kind, 'note': kind_note},
        {'key': 'style', 'name': 'Style', 'score': style, 'note': style_note},
        {'key': 'complete', 'name': 'Completeness', 'score': complete, 'note': complete_note},
    ]
    return {
        'score': score,
        'label': label_for(score),
        'factors': factors,
        'summary': _summary(score, factors),
        'tip': _tip(factors),
    }


def _sentence(text):
    return text[0].upper() + text[1:] + '.'


def _summary(score, factors):
    """Two short sentences on colour and garment compatibility, the parts the rating is mostly about."""
    colour, kind = factors[0], factors[1]
    if kind['score'] < 40:
        return f"{_sentence(kind['note'])} Pick pieces that are worn together to get a real rating."
    return f"{_sentence(colour['note'])} {_sentence(kind['note'])}"


def _tip(factors):
    """What would raise the score most, if anything does."""
    colour, kind, style, complete = (f['score'] for f in factors)
    if kind < 40:
        return ''
    if complete < 80:
        return _sentence(factors[3]['note'])
    if colour < 65:
        return 'Swap one piece for a neutral such as white, black, beige or denim.'
    if style < 70:
        if 'print' in factors[2]['note']:
            return _sentence(factors[2]['note'])
        return 'Keep the pieces in one style, for example both casual or both smart.'
    return ''
