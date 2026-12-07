"""
Outfit suggestions built from the user's own wardrobe, and the helpers used when an outfit is
saved to Saved Looks. Every pair is scored by the Mix & Match rating (outfit_rating.py), so a
suggestion and a Mix & Match check of the same two items always show the same score.
"""
from .outfit_rating import rate_outfit
from .tryon_ai import item_label

ONE_PIECE = {'dress', 'saree', 'suit', 'traditional'}     # complete outfits on their own
MIN_SCORE = 60                                            # pairs below this are not suggested
PER_TOP = 3                                               # best bottoms suggested for each top


def combo_key(items):
    return '-'.join(str(i) for i in sorted(c.id for c in items))


def item_snapshot(items):
    """What each item is, stored with a saved look."""
    return [{'id': c.id, 'category': c.category, 'subtype': c.subtype, 'color': c.color, 'label': item_label(c)}
            for c in items]


def _pairings(gender):
    if gender == 'male':
        return [('shirt', 'pants')]
    if gender == 'female':
        return [('top', 'bottom'), ('kurti', 'bottom')]
    return [('shirt', 'pants'), ('top', 'bottom'), ('kurti', 'bottom')]


def suggest_outfits(clothes, gender):
    """Return (pairs, one_pieces). Pairs are each top with its best-rated bottoms;
    one-pieces are dresses, sarees, suits and kurtas, which are full outfits on their own."""
    pairs, seen = [], set()
    for primary_cat, secondary_cat in _pairings(gender):
        primary_items = [c for c in clothes if c.category == primary_cat]
        secondary_items = [c for c in clothes if c.category == secondary_cat]
        for p_item in primary_items:
            rated = [(s_item, rate_outfit([p_item, s_item])) for s_item in secondary_items]
            # a well-scored pair must also be garments that are worn together (not a kurti with shorts)
            rated = [r for r in rated if r[1]['score'] >= MIN_SCORE and r[1]['factors'][1]['score'] >= 60]
            rated.sort(key=lambda r: r[1]['score'], reverse=True)
            for s_item, rating in rated[:PER_TOP]:
                key = combo_key([p_item, s_item])
                if key in seen:
                    continue
                seen.add(key)
                pairs.append({
                    'label': f'{primary_cat.capitalize()} + {secondary_cat.capitalize()}',
                    'items': [p_item, s_item], 'score': rating['score'], 'match_label': rating['label'],
                    'reason': rating['summary'].split('. ')[0].rstrip('.') + '.', 'key': key,
                })
    pairs.sort(key=lambda o: o['score'], reverse=True)

    one_pieces = [{
        'label': c.category.capitalize() if c.category != 'traditional' else 'Traditional wear',
        'items': [c], 'score': None, 'match_label': 'Complete look', 'key': combo_key([c]),
    } for c in clothes if c.category in ONE_PIECE]
    return pairs[:20], one_pieces[:12]
