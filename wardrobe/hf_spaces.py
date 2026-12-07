"""Small helpers for calling the free Hugging Face Spaces the app relies on."""
import logging
import os

from django.conf import settings
from gradio_client import Client, handle_file
from gradio_client.client import DEFAULT_TEMP_DIR
from PIL import Image, ImageOps

CANVAS = (768, 1024)  # every avatar and try-on result is saved at this exact 3:4 size


class AIServiceError(Exception):
    """Raised with a message that is safe to show to the user."""


_token_index = 0


def get_tokens():
    tokens = getattr(settings, 'HF_TOKENS', [])
    if isinstance(tokens, str):
        tokens = [t.strip() for t in tokens.split(',') if t.strip()]
    else:
        tokens = list(tokens)
    single = getattr(settings, 'HF_TOKEN', '')
    if single and single not in tokens:
        tokens.insert(0, single)
    return tokens


def current_token():
    tokens = get_tokens()
    if not tokens:
        return None
    global _token_index
    return tokens[_token_index % len(tokens)]


def rotate_token():
    tokens = get_tokens()
    if len(tokens) > 1:
        global _token_index
        _token_index = (_token_index + 1) % len(tokens)
        logger.warning('Rotating Hugging Face token to index %d', _token_index)
        return True
    return False


def client(space, timeout=300, token=None):
    tok = token if token is not None else current_token()
    return Client(space, token=tok, verbose=False, httpx_kwargs={'timeout': timeout})


def gallery(*paths):
    return [{'image': handle_file(p), 'caption': None} for p in paths]


def result_path(result):
    """Pull the image file path out of whatever shape a Space returns."""
    item = result
    while isinstance(item, (list, tuple)):
        item = item[0]
    if isinstance(item, dict):
        item = item.get('image', item)
        if isinstance(item, dict):
            item = item.get('path') or item.get('url')
    return item


def discard(path):
    """Delete a picture the AI server sent back, once it has been read. gradio_client keeps every
    download in its own temp folder; these pictures show the user, so they are not left there."""
    try:
        path = os.path.realpath(path)
        if os.path.commonpath([path, os.path.realpath(DEFAULT_TEMP_DIR)]) != os.path.realpath(DEFAULT_TEMP_DIR):
            return
        os.remove(path)
        os.rmdir(os.path.dirname(path))   # its one-file folder, if now empty
    except (OSError, TypeError, ValueError):
        pass


logger = logging.getLogger('glamora.ai')


def log_error(context, errors):
    """Print the real server errors in the runserver terminal, so failures can be diagnosed."""
    for error in errors:
        logger.warning('%s: %s', context, str(error)[:500])


def is_quota_error(error):
    text = str(error).lower()
    return any(w in text for w in (
        'quota', 'limit', '429', 'too many requests', 'exceeded',
        'zerogpu', 'zero-gpu', 'capacity', 'busy', 'queue full',
        'overloaded', 'daily', 'allowance', 'nonetype', 'read', 'broken pipe'
    ))


def friendly_error(errors):
    log_error('AI request failed', errors)
    if any(is_quota_error(e) for e in errors):
        return "Today's limit is over. Please try again tomorrow or come back after 24 hours."
    return 'The AI server could not finish this request. Please try again in a minute.'


def fit_canvas(src_path, out_path, size=CANVAS):
    """Save an image at exactly `size`, padding with its own corner colour if the ratio differs."""
    img = ImageOps.exif_transpose(Image.open(src_path)).convert('RGB')
    if img.size == size:
        img.save(out_path, 'PNG')
        return
    bg = img.getpixel((5, 5))
    fitted = ImageOps.contain(img, size, Image.LANCZOS)
    canvas = Image.new('RGB', size, bg)
    canvas.paste(fitted, ((size[0] - fitted.width) // 2, (size[1] - fitted.height) // 2))
    canvas.save(out_path, 'PNG')
