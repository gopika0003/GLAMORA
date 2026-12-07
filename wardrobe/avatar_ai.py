"""
Builds the user's personal avatar from one face photo.

Every avatar starts from the same supplied base model (male or female), so the body is
identical for everyone. Only the face changes:
1. the base model's visible skin is shifted to the user's skin tone;
2. the face from the user's photo is lined up with the base model's face and pasted in,
   which keeps the user's own features and expression;
3. a free face-swap model re-renders that face so its light and skin texture match the
   photo, which removes the pasted look. These models run on Hugging Face's free CPU
   servers, so they never use the daily GPU allowance. If they are down, the avatar keeps
   the step 2 result instead of failing.
"""
import os
import cv2
import numpy as np
from gradio_client import handle_file
from PIL import Image, ImageOps

from . import face_utils
from .hf_spaces import CANVAS, AIServiceError, client, discard, log_error, result_path

BASE_MODEL_DIR = os.path.join(os.path.dirname(__file__), 'static', 'wardrobe', 'base_models')
BASE_MODELS = {'female': 'female.jpg', 'male': 'male.jpg'}


def base_model_path(gender):
    return os.path.join(BASE_MODEL_DIR, BASE_MODELS[gender])


def _base_canvas(gender):
    """The base model centred on a 768x1024 canvas, padded with its own background colour."""
    img = ImageOps.contain(Image.open(base_model_path(gender)).convert('RGB'), CANVAS, Image.LANCZOS)
    arr = np.array(img)
    border = np.concatenate([arr[:4].reshape(-1, 3), arr[-4:].reshape(-1, 3),
                             arr[:, :4].reshape(-1, 3), arr[:, -4:].reshape(-1, 3)])
    background = tuple(int(v) for v in np.median(border, axis=0))
    canvas = Image.new('RGB', CANVAS, background)
    canvas.paste(img, ((CANVAS[0] - img.width) // 2, (CANVAS[1] - img.height) // 2))
    return np.array(canvas)


# Free face-swap Spaces on CPU hardware (no GPU quota), tried in order
FACE_FINISHERS = [
    ('ovi054/face-swap-pro', lambda c, photo, avatar: c.predict(
        source_file=handle_file(photo), target_file=handle_file(avatar), doFaceEnhancer=True, api_name='/predict')),
    ('V0pr0S/ComfyUI-Reactor-Fast-Face-Swap-CPU', lambda c, photo, avatar: c.predict(
        source_image=handle_file(photo), target_image=handle_file(avatar), target_index=0, swap_model='inswapper_128.onnx',
        face_restore_model='GPEN-BFR-512.onnx', restore_strength=0.5, api_name='/generate_image')),
]


def _face_region(shape, box):
    """Soft area around the face. Only this part of a face-swap result is used, so the body
    always stays exactly the base model's."""
    x, y, w, h = [int(v) for v in box]
    region = np.zeros(shape[:2], np.float32)
    cv2.ellipse(region, (x + w // 2, y + h // 2), (int(w * 0.85), int(h * 0.9)), 0, 0, 360, 1.0, -1)
    return cv2.GaussianBlur(region, (31, 31), 0)[..., None]


def _finish_face(avatar, avatar_face, photo, out_path):
    paste_path, photo_path = f'{out_path}.paste.png', f'{out_path}.photo.png'
    face_utils.save_rgb(avatar, paste_path)
    face_utils.save_rgb(photo, photo_path)
    try:
        for space, run in FACE_FINISHERS:
            try:
                raw = result_path(run(client(space, timeout=120), photo_path, paste_path))
                swapped = face_utils.load_rgb(raw)
                discard(raw)
                if swapped.shape != avatar.shape:
                    swapped = np.array(Image.fromarray(swapped).resize((avatar.shape[1], avatar.shape[0]), Image.LANCZOS))
                face_utils.detect_face(swapped)  # a usable result still has a clear face
                region = _face_region(avatar.shape, avatar_face[0])
                return (swapped * region + avatar * (1 - region)).clip(0, 255).astype(np.uint8)
            except Exception as e:
                log_error(f'Face finishing with {space} failed', [e])
        return avatar
    finally:
        for temp in (paste_path, photo_path):
            if os.path.exists(temp):
                os.remove(temp)


def build_avatar(face_photo_path, gender, out_path):
    """Create the avatar at out_path (768x1024 PNG). Raises AIServiceError with a user-facing message."""
    if gender not in BASE_MODELS:
        raise AIServiceError('Please choose whether your model should be female or male.')
    try:
        photo = face_utils.load_rgb(face_photo_path)
    except (OSError, ValueError):
        raise AIServiceError("That file isn't an image we can open. Please upload a JPG or PNG photo.")
    try:
        photo_face = face_utils.detect_face(photo)
    except face_utils.FaceNotFound:
        raise AIServiceError("We couldn't find a face in that photo. Please upload a clear, front-facing photo "
                             "with your whole face visible and good light.")

    base = _base_canvas(gender)
    base_face = face_utils.detect_face(base)
    toned = face_utils.match_skin_tone(base, face_utils.skin_tone(base, base_face[1]),
                                       face_utils.skin_tone(photo, photo_face[1]))
    avatar = face_utils.paste_face(photo, toned, source_face=photo_face, target_face=base_face)
    face_utils.save_rgb(_finish_face(avatar, base_face, photo, out_path), out_path)
