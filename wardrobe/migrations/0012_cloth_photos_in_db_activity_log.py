"""Moves every wardrobe photo out of media/clothes into its row in the wardrobe_cloth table
(image_data), adds the style and pattern tags used by the Mix & Match rating, and creates the
activity log for the admin dashboard, filled in from what is already in the database."""
import mimetypes
import os

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models, transaction

CONTENT_TYPES = {'.png': 'image/png', '.webp': 'image/webp', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg'}


def _content_type(name):
    ext = os.path.splitext(name)[1].lower()
    return CONTENT_TYPES.get(ext) or mimetypes.guess_type(name)[0] or 'image/jpeg'


PLURALS = {'jean': 'jeans', 'legging': 'leggings', 'trouser': 'trousers', 'palazzo': 'palazzo pants'}


def _label(cloth):
    """The item's display name, as Cloth.name gives it ("White jeans")."""
    kind = cloth.subtype if cloth.subtype and cloth.subtype != 'none' else cloth.category
    return f'{cloth.color or ""} {PLURALS.get(kind, kind) or "item"}'.strip().capitalize()


def forward(apps, schema_editor):
    Cloth = apps.get_model('wardrobe', 'Cloth')
    SavedLook = apps.get_model('wardrobe', 'SavedLook')
    ActivityLog = apps.get_model('wardrobe', 'ActivityLog')
    User = apps.get_model(*settings.AUTH_USER_MODEL.split('.'))

    moved = []
    for cloth in Cloth.objects.all():
        name = cloth.image.name if cloth.image else ''
        path = os.path.join(settings.MEDIA_ROOT, name) if name else ''
        try:
            with open(path, 'rb') as f:
                data = f.read()
        except OSError:
            continue   # the file was already gone: the row stays and shows no photo
        cloth.image_data = data
        cloth.content_type = _content_type(name)
        cloth.save(update_fields=['image_data', 'content_type'])
        moved.append(path)

    # the activity so far, from the dates already stored
    # (rows without a readable date, such as a blank account added by hand, are skipped)
    logs = []
    for user in User.objects.all():
        if user.date_joined:
            logs.append(ActivityLog(user_id=user.id, action='signup', created_at=user.date_joined))
    for cloth in Cloth.objects.exclude(user=None):
        if cloth.uploaded_at:
            logs.append(ActivityLog(user_id=cloth.user_id, action='upload', detail=_label(cloth)[:200],
                                    created_at=cloth.uploaded_at))
    for look in SavedLook.objects.all():
        if look.created_at:
            action = 'save_look' if look.source == 'tryon' else 'save_outfit'
            logs.append(ActivityLog(user_id=look.user_id, action=action, detail=look.label[:200],
                                    created_at=look.created_at))
    ActivityLog.objects.bulk_create(logs)

    def delete_files():
        for path in moved:
            try:
                os.remove(path)
            except OSError:
                pass
        try:
            os.rmdir(os.path.join(settings.MEDIA_ROOT, 'clothes'))   # only if nothing else is left in it
        except OSError:
            pass

    # the files go only once the database changes are committed
    transaction.on_commit(delete_files)


def backward(apps, schema_editor):
    Cloth = apps.get_model('wardrobe', 'Cloth')
    folder = os.path.join(settings.MEDIA_ROOT, 'clothes')
    os.makedirs(folder, exist_ok=True)
    for cloth in Cloth.objects.all():
        if not cloth.image_data:
            continue
        name = f'cloth_{cloth.id}{mimetypes.guess_extension(cloth.content_type) or ".jpg"}'
        with open(os.path.join(folder, name), 'wb') as f:
            f.write(bytes(cloth.image_data))
        cloth.image = f'clothes/{name}'
        cloth.save(update_fields=['image'])


class Migration(migrations.Migration):

    dependencies = [
        ('wardrobe', '0011_remove_media_image_fields'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='cloth',
            name='image_data',
            field=models.BinaryField(default=b''),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='cloth',
            name='content_type',
            field=models.CharField(default='image/jpeg', max_length=50),
        ),
        migrations.AddField(
            model_name='cloth',
            name='style',
            field=models.CharField(blank=True, choices=[('casual', 'Casual'), ('smart', 'Smart / formal'), ('ethnic', 'Ethnic'), ('party', 'Party'), ('sporty', 'Sporty')], max_length=20),
        ),
        migrations.AddField(
            model_name='cloth',
            name='pattern',
            field=models.CharField(blank=True, choices=[('solid', 'Plain'), ('printed', 'Printed / patterned')], max_length=20),
        ),
        migrations.CreateModel(
            name='ActivityLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('action', models.CharField(choices=[('signup', 'Created an account'), ('upload', 'Uploaded a clothing item'), ('delete_item', 'Deleted a clothing item'), ('avatar', 'Created an avatar'), ('tryon', 'Used virtual try-on'), ('save_look', 'Saved a try-on look'), ('save_outfit', 'Saved an outfit')], max_length=20)),
                ('detail', models.CharField(blank=True, max_length=200)),
                ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='activity', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ['-created_at'],
                'indexes': [models.Index(fields=['user', 'action'], name='activity_user_action_idx')],
            },
        ),
        migrations.RunPython(forward, backward),
    ]
