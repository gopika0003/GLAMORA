from django.db import migrations


class Migration(migrations.Migration):
    """The photo now lives in image_data, and the upload form no longer asks for a description."""

    dependencies = [
        ('wardrobe', '0012_cloth_photos_in_db_activity_log'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='cloth',
            name='image',
        ),
        migrations.RemoveField(
            model_name='cloth',
            name='description',
        ),
    ]
