"""
Gets a wardrobe photo ready for the try-on model without changing the garment itself.

The try-on model copies whatever is in the garment photo, background included: white jeans
photographed on sand came out sand-coloured and patterned. So a photo with a busy background
(sand, a bed, a room, props) has its background removed and the garment (with its mannequin, if
it is on one) is put on plain white before it is sent. Photos that already have a plain studio
background are sent as they are.
The garment's own pixels are never edited, and the wardrobe always shows the original photo.

Background removal uses the ISNet model (isnet-general-use, the one rembg uses), run through
OpenCV, which the app already needs, so there is nothing extra to install.

Also: phone photos are turned the right way up (EXIF rotation), transparent PNGs go on white
(transparency can reach the model as black), and very large photos are shrunk.
"""
import hashlib
import logging
import os
import threading
import urllib.request

import cv2
import numpy as np
from PIL import Image, ImageOps

MODEL_PATH = os.path.join(os.path.dirname(__file__), 'ml_models', 'isnet-general-use.onnx')
MODEL_URL = 'https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx'
MODEL_MD5 = 'fc16ebd8b0c10d971d3513d564d01e29'
MAX_SIDE = 2048

logger = logging.getLogger('glamora.ai')
_net = None
_lock = threading.Lock()


def _download_model():
    """Fetch the model once if its file was deleted (it ships with the project)."""
    logger.warning('Downloading the background-removal model (180 MB, one time only)...')
    part = MODEL_PATH + '.part'
    digest = hashlib.md5()
    with urllib.request.urlopen(MODEL_URL, timeout=60) as response, open(part, 'wb') as f:
        for chunk in iter(lambda: response.read(1 << 20), b''):
            digest.update(chunk)
            f.write(chunk)
    if digest.hexdigest() != MODEL_MD5:
        os.remove(part)
        raise OSError('the downloaded model file is damaged')
    os.replace(part, MODEL_PATH)


def _garment_mask(rgb):
    """0..1 mask of the main object in the photo."""
    global _net
    h, w = rgb.shape[:2]
    x = cv2.resize(rgb.astype(np.float32) / 255.0, (1024, 1024), interpolation=cv2.INTER_LINEAR) - 0.5
    with _lock:
        if _net is None:
            if not os.path.exists(MODEL_PATH):
                _download_model()
            _net = cv2.dnn.readNetFromONNX(MODEL_PATH)
        _net.setInput(x.transpose(2, 0, 1)[None].astype(np.float32))
        pred = _net.forward()[0, 0]
    pred = (pred - pred.min()) / (pred.max() - pred.min() + 1e-8)
    return cv2.resize(pred, (w, h), interpolation=cv2.INTER_LINEAR)


def has_plain_background(rgb):
    """True when the photo's edges are one even colour, i.e. a studio or plain backdrop."""
    h, w = rgb.shape[:2]
    b = max(4, int(min(h, w) * 0.04))
    border = np.concatenate([rgb[:b].reshape(-1, 3), rgb[-b:].reshape(-1, 3),
                             rgb[:, :b].reshape(-1, 3), rgb[:, -b:].reshape(-1, 3)]).astype(np.float32)
    spread = np.linalg.norm(border - np.median(border, axis=0), axis=1)
    return float(np.percentile(spread, 90)) < 24


def _on_white(rgb):
    mask = _garment_mask(rgb)
    coverage = float((mask > 0.5).mean())
    if not 0.03 < coverage < 0.97:
        return None   # the model did not find one clear garment; keep the photo as it is
    alpha = mask[..., None]
    clean = (rgb * alpha + 255 * (1 - alpha)).astype(np.uint8)
    ys, xs = np.where(mask > 0.5)
    pad = int(max(np.ptp(ys), np.ptp(xs)) * 0.08)
    crop = clean[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    return cv2.copyMakeBorder(crop, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=[255, 255, 255])


def prepare_garment(src_path, out_path, remove_bg=True):
    img = ImageOps.exif_transpose(Image.open(src_path))
    if img.mode in ('RGBA', 'LA', 'P'):
        img = img.convert('RGBA')
        img = Image.alpha_composite(Image.new('RGBA', img.size, (255, 255, 255, 255)), img)
    img = img.convert('RGB')
    if max(img.size) > MAX_SIDE:
        img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)

    rgb = np.array(img)
    if remove_bg and not has_plain_background(rgb):
        try:
            clean = _on_white(rgb)
            if clean is not None:
                img = Image.fromarray(clean)
        except Exception as e:
            logger.warning('Garment background removal skipped: %s', e)
    img.save(out_path, 'PNG')
    return out_path
