"""
Private pictures (face photos, avatars, try-on results, saved looks) live in the database as
PrivateImage rows, never in the media folder. The AI steps still need real files, so they work
in a temporary folder in the operating system's temp directory (outside the project), which is
deleted as soon as the step finishes.
"""
import io
import os
import shutil
import tempfile
from contextlib import contextmanager

import numpy as np
from django.http import HttpResponse
from PIL import Image, ImageOps

from . import face_utils
from .models import PrivateImage


def store(owner, kind, data, content_type='image/png'):
    return PrivateImage.objects.create(owner=owner, kind=kind, data=data, content_type=content_type)


def image_response(image):
    response = HttpResponse(bytes(image.data), content_type=image.content_type)
    # private to this signed-in user: no shared caches, nothing kept on the device
    response['Cache-Control'] = 'private, no-store'
    response['Content-Disposition'] = f'inline; filename="glamora-{image.kind}-{image.id}.{image.content_type.split("/")[-1]}"'
    return response


@contextmanager
def workspace():
    """A temporary folder outside the project for the AI steps; removed afterwards, even on errors."""
    path = tempfile.mkdtemp(prefix='glamora-')
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def write_temp(folder, name, data):
    path = os.path.join(folder, name)
    with open(path, 'wb') as f:
        f.write(bytes(data))
    return path


def read_file(path):
    with open(path, 'rb') as f:
        return f.read()


def save_upload(upload, folder, name):
    path = os.path.join(folder, name)
    with open(path, 'wb') as f:
        for chunk in upload.chunks():
            f.write(chunk)
    return path


def photo_to_jpeg(path, max_side=1600):
    """The uploaded face photo, upright and re-saved without its EXIF data (which can hold a GPS location)."""
    img = ImageOps.exif_transpose(Image.open(path)).convert('RGB')
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, 'JPEG', quality=90)
    return buf.getvalue()


def make_thumb(avatar_data, size=160):
    """Round-friendly square crop of the avatar's face, for the account chip at the top of each page."""
    img = Image.open(io.BytesIO(bytes(avatar_data))).convert('RGB')
    w, h = img.size
    try:
        (x, y, bw, bh), _ = face_utils.detect_face(np.array(img))
        cx, cy, side = x + bw / 2, y + bh / 2, max(bw, bh) * 1.9
    except face_utils.FaceNotFound:
        cx, cy, side = w / 2, h * 0.12, w * 0.3
    side = min(side, w, h)
    left = min(max(cx - side / 2, 0), w - side)   # keep the square inside the picture
    top = min(max(cy - side / 2, 0), h - side)
    buf = io.BytesIO()
    img.crop((int(left), int(top), int(left + side), int(top + side))).resize((size, size), Image.LANCZOS).save(buf, 'PNG')
    return buf.getvalue()


def delete(*images):
    PrivateImage.objects.filter(id__in=[i.id for i in images if i]).delete()
