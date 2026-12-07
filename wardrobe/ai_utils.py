import base64
import io
import json
import mimetypes

from groq import Groq
from PIL import Image, ImageOps
from django.conf import settings

_client = None

VISION_MODEL = "qwen/qwen3.8-27b"   # Groq vision model: tags new clothes, checks try-on results

MALE_CATEGORIES = ['shirt', 'pants', 'suit', 'blazer', 'traditional']
FEMALE_CATEGORIES = ['top', 'bottom', 'saree', 'kurti', 'dress']

# how each category is named on filter buttons and menus
CATEGORY_LABELS = {
    'top': 'Tops', 'bottom': 'Bottoms', 'saree': 'Sarees', 'kurti': 'Kurtis', 'dress': 'Dresses',
    'shirt': 'Shirts', 'pants': 'Pants', 'suit': 'Suits', 'blazer': 'Blazers', 'traditional': 'Traditional',
}

MALE_COLORS = [
    'Black', 'White', 'Gray', 'Dark Gray', 'Charcoal',
    'Navy', 'Dark Blue', 'Blue', 'Light Blue', 'Teal',
    'Olive', 'Green', 'Khaki', 'Maroon', 'Red', 'Brown',
    'Beige', 'Tan', 'Mustard', 'Gold', 'Silver',
]

FEMALE_COLORS = [
    'Black', 'White', 'Gray', 'Red', 'Maroon', 'Pink', 'Light Pink',
    'Orange', 'Yellow', 'Gold', 'Green', 'Olive', 'Teal',
    'Light Blue', 'Blue', 'Dark Blue', 'Navy', 'Purple', 'Lavender',
    'Brown', 'Beige', 'Cream', 'Silver',
]


def get_categories_for_gender(gender):
    if gender == 'male':
        return MALE_CATEGORIES
    if gender == 'female':
        return FEMALE_CATEGORIES
    return MALE_CATEGORIES + FEMALE_CATEGORIES


def get_colors_for_gender(gender):
    if gender == 'male':
        return MALE_COLORS
    if gender == 'female':
        return FEMALE_COLORS
    return sorted(set(MALE_COLORS + FEMALE_COLORS))


def _get_client():
    global _client
    if _client is None:
        _client = Groq(api_key=settings.GROQ_API_KEY)
    return _client


# The answers are short JSON (about 50 tokens). Groq's free plan allows 1,000 output tokens a minute for the
# vision model and refuses any request that does not set max_tokens (it then assumes 2,048), so it is always set.
MAX_ANSWER_TOKENS = 200

MAX_AI_SIDE = 1024   # longest side sent to the vision model: plenty to read a garment, and well under Groq's 4 MB limit


def _image_data_url(image_path):
    """The picture as a data URL for the vision model, shrunk to MAX_AI_SIDE as a JPEG (a 5 MB phone photo
    is too large for the API and slow to send). If it can't be opened, the original file is sent."""
    try:
        img = ImageOps.exif_transpose(Image.open(image_path))
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            img = Image.alpha_composite(Image.new("RGBA", img.size, (255, 255, 255, 255)), img)
        img = img.convert("RGB")
        img.thumbnail((MAX_AI_SIDE, MAX_AI_SIDE))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=88)
        data, mime = buf.getvalue(), "image/jpeg"
    except Exception:
        mime = mimetypes.guess_type(image_path)[0] or "image/jpeg"
        with open(image_path, "rb") as f:
            data = f.read()
    return f"data:{mime};base64,{base64.b64encode(data).decode('utf-8')}"


SUBTYPES = ["legging", "jean", "palazzo", "trouser", "skirt", "shorts", "none"]
STYLES = ["casual", "smart", "ethnic", "party", "sporty"]
PATTERNS = ["solid", "printed"]


def _pick(value, allowed, default):
    """Match the model's answer to an allowed value, ignoring case, so the try-on rules can rely on it."""
    lookup = {a.lower(): a for a in allowed}
    return lookup.get(str(value).strip().lower(), default)


def analyze_cloth(image_path, categories, gender='other'):
    """Tag one clothing photo. Returns a dict with category, color, subtype, style and pattern,
    each one of the allowed values, so the rest of the app can rely on them."""
    client = _get_client()
    colors = get_colors_for_gender(gender)

    prompt = f"""
    Look at this clothing image. Respond with ONLY a JSON object, no extra text:
    {{
      "category": one of {categories},
      "color": one of {colors},
      "subtype": one of {SUBTYPES},
      "style": one of {STYLES},
      "pattern": one of {PATTERNS}
    }}

    Rules:
    - "color": pick the single color that best matches the main fabric of the garment, ignoring background/shadows/mannequin.
    - "subtype": only meaningful if category is "bottom" or "pants": describe the specific style
      (legging, jean, palazzo, trouser, skirt, shorts). If the category is anything else, set subtype to "none".
    - "style": the occasion the garment's design suits best: "casual" (everyday, relaxed), "smart" (office, formal,
      tailored), "ethnic" (Indian / traditional wear), "party" (evening, festive, dressy) or "sporty" (gym, athletic).
    - "pattern": "solid" if the fabric is one plain colour (small texture is fine), "printed" if it has a visible print,
      stripes, checks, embroidery all over, or several colours.
    - You must pick exactly one name from each given list, even if it's an approximate match.
    """

    response = client.chat.completions.create(
        model=VISION_MODEL,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": _image_data_url(image_path)}},
                ],
            }
        ],
        response_format={"type": "json_object"},
        max_tokens=MAX_ANSWER_TOKENS,
    )

    data = json.loads(response.choices[0].message.content)
    return {
        "category": _pick(data.get("category"), categories, categories[0]),
        "color": _pick(data.get("color"), colors, "Unknown"),
        "subtype": _pick(data.get("subtype"), SUBTYPES, "none"),
        "style": _pick(data.get("style"), STYLES, ""),
        "pattern": _pick(data.get("pattern"), PATTERNS, ""),
    }


TUCK_QUESTION = """Look at the outfit the person is wearing. Respond with ONLY a JSON object: {"tucked": true or false}
"tucked" is true if any upper garment (top, shirt, t-shirt, kurti, tunic, dress, or inner layer/undershirt) appears tucked into the trousers, jeans, skirt, or bottoms,
or if any belt, belt buckle, or pants waistband is visible at the waist or between open shirt panels,
or if a kurti is shortened or tucked into trousers/leggings instead of hanging loose and long over the bottoms.
Even if an outer shirt is unbuttoned or open, if any belt, waistband, or inner shirt is tucked into the pants, "tucked" is TRUE.
It is false ONLY if the upper garments completely hang loose and untucked outside the bottoms all the way around with NO visible belt or tucked layer, preserves its full natural long length, is naturally cropped with bare midriff, or is tied at the front."""


def is_tucked(image_path):
    """Whether the top in a try-on picture is tucked into the bottoms. Raises if the AI can't answer."""
    response = _get_client().chat.completions.create(
        model=VISION_MODEL,
        messages=[{"role": "user", "content": [
            {"type": "text", "text": TUCK_QUESTION},
            {"type": "image_url", "image_url": {"url": _image_data_url(image_path)}},
        ]}],
        response_format={"type": "json_object"},
        max_tokens=MAX_ANSWER_TOKENS,
        timeout=30,
    )
    return json.loads(response.choices[0].message.content).get("tucked") is True
