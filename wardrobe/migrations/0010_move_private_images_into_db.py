"""Moves every face photo, avatar and saved-look picture out of the public media folder into the
database (PrivateImage), then deletes the files. Old try-on results are only temporary, so they
are deleted rather than moved."""
import io
import mimetypes
import os

from django.conf import settings
from django.db import migrations, transaction
from PIL import Image, ImageOps

PRIVATE_FOLDERS = ['avatars', 'face_uploads', 'saved_looks', 'tryon_results', 'work']


def _read(field):
    if not field or not field.name:
        return None
    try:
        with open(os.path.join(settings.MEDIA_ROOT, field.name), 'rb') as f:
            return f.read()
    except OSError:
        return None


def _clean_photo(data, name):
    """Face photos are re-saved as JPEG without their EXIF data (phone photos can carry a GPS location)."""
    try:
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert('RGB')
    except Exception:
        return data, mimetypes.guess_type(name)[0] or 'image/jpeg'
    img.thumbnail((1600, 1600))
    buf = io.BytesIO()
    img.save(buf, 'JPEG', quality=90)
    return buf.getvalue(), 'image/jpeg'


def _label(cloth):
    kind = cloth.subtype if cloth.category in ('bottom', 'pants') and cloth.subtype and cloth.subtype != 'none' else cloth.category
    return f'{cloth.color} {kind}'.strip()


def _delete_private_folders():
    for folder in PRIVATE_FOLDERS:
        path = os.path.join(settings.MEDIA_ROOT, folder)
        if not os.path.isdir(path):
            continue
        for name in os.listdir(path):
            try:
                os.remove(os.path.join(path, name))
            except OSError:
                pass
        try:
            os.rmdir(path)
        except OSError:
            pass


def forward(apps, schema_editor):
    Profile = apps.get_model('wardrobe', 'Profile')
    SavedLook = apps.get_model('wardrobe', 'SavedLook')
    PrivateImage = apps.get_model('wardrobe', 'PrivateImage')

    for profile in Profile.objects.all():
        avatar = _read(profile.avatar_image)
        if avatar:
            profile.avatar = PrivateImage.objects.create(owner_id=profile.user_id, kind='avatar', data=avatar,
                                                         content_type='image/png')
            face = _read(profile.face_image)
            if face:
                data, content_type = _clean_photo(face, profile.face_image.name)
                profile.face_photo = PrivateImage.objects.create(owner_id=profile.user_id, kind='face', data=data,
                                                                 content_type=content_type)
        profile.avatar_image = None
        profile.face_image = None
        profile.save()

    for look in SavedLook.objects.all():
        picture = _read(look.image)
        if picture:
            look.picture = PrivateImage.objects.create(owner_id=look.user_id, kind='look', data=picture,
                                                       content_type='image/png')
        clothes = list(look.clothes.all())
        look.items = [{'id': c.id, 'category': c.category, 'subtype': c.subtype, 'color': c.color, 'label': _label(c)}
                      for c in clothes]
        look.combo_key = '-'.join(str(i) for i in sorted(c.id for c in clothes))
        look.source = 'tryon'
        look.save()

    # the files go only once the database changes are committed
    transaction.on_commit(_delete_private_folders)


def backward(apps, schema_editor):
    Profile = apps.get_model('wardrobe', 'Profile')
    SavedLook = apps.get_model('wardrobe', 'SavedLook')
    PrivateImage = apps.get_model('wardrobe', 'PrivateImage')

    def write(folder, name, image_id):
        os.makedirs(os.path.join(settings.MEDIA_ROOT, folder), exist_ok=True)
        with open(os.path.join(settings.MEDIA_ROOT, folder, name), 'wb') as f:
            f.write(bytes(PrivateImage.objects.get(id=image_id).data))
        return f'{folder}/{name}'

    for profile in Profile.objects.all():
        if profile.avatar_id:
            profile.avatar_image = write('avatars', f'avatar_{profile.user_id}_restored.png', profile.avatar_id)
        if profile.face_photo_id:
            profile.face_image = write('face_uploads', f'face_{profile.user_id}_restored.jpg', profile.face_photo_id)
        profile.save()
    for look in SavedLook.objects.exclude(picture=None):
        look.image = write('saved_looks', f'look_{look.id}_restored.png', look.picture_id)
        look.save()


class Migration(migrations.Migration):

    dependencies = [
        ('wardrobe', '0009_private_images_quota_outfits'),
    ]

    operations = [
        migrations.RunPython(forward, backward),
    ]
