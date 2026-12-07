# Curated color-compatibility chart based on classic fashion color pairing rules.
# Score out of 100: how well two colors are generally considered to go together.
NEUTRALS = {'Black', 'White', 'Gray', 'Dark Gray', 'Charcoal', 'Beige', 'Cream', 'Silver', 'Tan', 'Khaki'}

COMPATIBILITY_CHART = {
    ('Black', 'White'): 95, ('Black', 'Red'): 92, ('Black', 'Gold'): 90,
    ('Black', 'Pink'): 88, ('Black', 'Beige'): 85, ('Black', 'Gray'): 80,
    ('Navy', 'White'): 95, ('Navy', 'Beige'): 90, ('Navy', 'Gold'): 85,
    ('Navy', 'Light Blue'): 80, ('Navy', 'Khaki'): 88, ('Navy', 'Tan'): 85,
    ('White', 'Blue'): 90, ('White', 'Red'): 88, ('White', 'Maroon'): 85,
    ('White', 'Green'): 85, ('White', 'Olive'): 82,
    ('Beige', 'Brown'): 90, ('Beige', 'Olive'): 85, ('Beige', 'Maroon'): 82,
    ('Beige', 'Navy'): 90, ('Beige', 'Teal'): 80,
    ('Brown', 'Tan'): 85, ('Brown', 'Cream'): 85, ('Brown', 'Gold'): 80,
    ('Maroon', 'Gold'): 92, ('Maroon', 'Beige'): 85, ('Maroon', 'Cream'): 82,
    ('Red', 'Gold'): 88, ('Red', 'Beige'): 80, ('Red', 'Khaki'): 78,
    ('Pink', 'Gray'): 85, ('Pink', 'Navy'): 82, ('Pink', 'White'): 88,
    ('Light Pink', 'Gray'): 85, ('Light Pink', 'White'): 88, ('Light Pink', 'Navy'): 80,
    ('Teal', 'Gold'): 85, ('Teal', 'Beige'): 80, ('Teal', 'Cream'): 78,
    ('Olive', 'Tan'): 85, ('Olive', 'Beige'): 85, ('Olive', 'Khaki'): 82,
    ('Green', 'Beige'): 82, ('Green', 'White'): 85, ('Green', 'Gold'): 78,
    ('Blue', 'Khaki'): 85, ('Blue', 'Tan'): 82, ('Blue', 'White'): 90,
    ('Light Blue', 'White'): 88, ('Light Blue', 'Beige'): 82, ('Light Blue', 'Tan'): 80,
    ('Purple', 'Gold'): 85, ('Purple', 'Gray'): 78, ('Lavender', 'Gray'): 82,
    ('Mustard', 'Navy'): 85, ('Mustard', 'Brown'): 80, ('Mustard', 'Beige'): 82,
    ('Gold', 'Maroon'): 92, ('Gold', 'Green'): 78, ('Gold', 'Purple'): 85,
    ('Orange', 'Navy'): 80, ('Orange', 'Beige'): 78,
    ('Yellow', 'Navy'): 82, ('Yellow', 'Gray'): 78,
    ('Charcoal', 'White'): 90, ('Charcoal', 'Light Blue'): 82,
}


def _lookup_pair(c1, c2):
    if c1 == c2:
        return 90  # tonal/matching outfit
    if (c1, c2) in COMPATIBILITY_CHART:
        return COMPATIBILITY_CHART[(c1, c2)]
    if (c2, c1) in COMPATIBILITY_CHART:
        return COMPATIBILITY_CHART[(c2, c1)]
    if c1 in NEUTRALS or c2 in NEUTRALS:
        return 75  # neutrals are generally safe with anything
    return 40  # no known good pairing on the chart


def color_match_score(colors):
    colors = [c for c in colors if c and c != 'Unknown']
    if len(colors) <= 1:
        return 100, "Single item"

    pair_scores = []
    for i in range(len(colors)):
        for j in range(i + 1, len(colors)):
            pair_scores.append(_lookup_pair(colors[i], colors[j]))

    score = min(pair_scores)

    if score >= 88:
        label = "Great match"
    elif score >= 75:
        label = "Good match"
    elif score >= 60:
        label = "Okay match"
    else:
        label = "Clashing colors"

    return score, label