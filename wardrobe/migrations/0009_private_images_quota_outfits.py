import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('wardrobe', '0008_saved_look'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='PrivateImage',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('face', 'Uploaded face photo'), ('avatar', 'Avatar model'), ('thumb', 'Avatar thumbnail'), ('tryon', 'Try-on result'), ('look', 'Saved look picture')], max_length=10)),
                ('data', models.BinaryField()),
                ('content_type', models.CharField(default='image/png', max_length=50)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('owner', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='private_images', to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name='TryOnQuota',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('used', models.PositiveSmallIntegerField(default=0)),
                ('period_start', models.DateTimeField(blank=True, null=True)),
                ('running_since', models.DateTimeField(blank=True, null=True)),
                ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='tryon_quota', to=settings.AUTH_USER_MODEL)),
            ],
            options={'verbose_name': 'try-on allowance'},
        ),
        migrations.AddField(
            model_name='cloth',
            name='description',
            field=models.CharField(blank=True, max_length=300),
        ),
        migrations.AddField(
            model_name='profile',
            name='avatar',
            field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='wardrobe.privateimage'),
        ),
        migrations.AddField(
            model_name='profile',
            name='avatar_thumb',
            field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='wardrobe.privateimage'),
        ),
        migrations.AddField(
            model_name='profile',
            name='face_photo',
            field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='wardrobe.privateimage'),
        ),
        migrations.AddField(
            model_name='savedlook',
            name='source',
            field=models.CharField(choices=[('tryon', 'Virtual Try-On'), ('suggestion', 'Outfit Suggestions'), ('mix', 'Mix & Match')], default='tryon', max_length=12),
        ),
        migrations.AddField(
            model_name='savedlook',
            name='picture',
            field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='wardrobe.privateimage'),
        ),
        migrations.AddField(
            model_name='savedlook',
            name='items',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name='savedlook',
            name='combo_key',
            field=models.CharField(blank=True, max_length=200),
        ),
    ]
