from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):

    dependencies = [
        ('wardrobe', '0010_move_private_images_into_db'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='profile',
            name='avatar_image',
        ),
        migrations.RemoveField(
            model_name='profile',
            name='face_image',
        ),
        migrations.RemoveField(
            model_name='savedlook',
            name='image',
        ),
        migrations.AddConstraint(
            model_name='savedlook',
            constraint=models.UniqueConstraint(condition=~Q(source='tryon'), fields=('user', 'combo_key'),
                                               name='one_saved_outfit_per_combination'),
        ),
    ]
