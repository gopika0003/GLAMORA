from django.db import models
from django.db.models import Q
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone


# how a bottom's style reads in a name ("Blue jeans", not "Blue jean")
SUBTYPE_NAMES = {'jean': 'jeans', 'legging': 'leggings', 'trouser': 'trousers', 'palazzo': 'palazzo pants'}


class Cloth(models.Model):
    """One clothing item. Its photo is stored in this table (image_data), not as a file in the media folder."""
    STYLE_CHOICES = [('casual', 'Casual'), ('smart', 'Smart / formal'), ('ethnic', 'Ethnic'),
                     ('party', 'Party'), ('sporty', 'Sporty')]
    PATTERN_CHOICES = [('solid', 'Plain'), ('printed', 'Printed / patterned')]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='clothes', null=True, blank=True)
    image_data = models.BinaryField()
    content_type = models.CharField(max_length=50, default='image/jpeg')
    # tagged by the vision AI when the photo is uploaded
    category = models.CharField(max_length=50, blank=True)
    subtype = models.CharField(max_length=50, blank=True)
    color = models.CharField(max_length=50, blank=True)
    style = models.CharField(max_length=20, choices=STYLE_CHOICES, blank=True)
    pattern = models.CharField(max_length=20, choices=PATTERN_CHOICES, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.category or 'Uncategorized'} - {self.color or 'Unknown color'}"

    @property
    def name(self):
        """Short display name, e.g. 'White shirt' or 'Blue jeans'."""
        kind = self.subtype if self.subtype and self.subtype != 'none' else self.category
        kind = SUBTYPE_NAMES.get(kind, kind)
        return f'{self.color or ""} {kind or "item"}'.strip().capitalize()

    @property
    def image_url(self):
        """Where the page loads the photo from: the cloth_image view, which reads it from this table."""
        return reverse('cloth_image', args=[self.id])

    @property
    def extension(self):
        return {'image/png': '.png', 'image/webp': '.webp'}.get(self.content_type, '.jpg')


class PrivateImage(models.Model):
    """A user's private picture, kept inside the database instead of the media folder, so it is
    never a public file. Only its owner can load it, through the private_image view."""
    FACE, AVATAR, THUMB, TRYON, LOOK = 'face', 'avatar', 'thumb', 'tryon', 'look'
    KIND_CHOICES = [
        (FACE, 'Uploaded face photo'),
        (AVATAR, 'Avatar model'),
        (THUMB, 'Avatar thumbnail'),
        (TRYON, 'Try-on result'),
        (LOOK, 'Saved look picture'),
    ]
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='private_images')
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    data = models.BinaryField()
    content_type = models.CharField(max_length=50, default='image/png')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.owner.username} - {self.get_kind_display()}'


class Profile(models.Model):
    GENDER_CHOICES = [
        ('male', 'Male'),
        ('female', 'Female'),
        ('other', 'Other'),
    ]
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    gender = models.CharField(max_length=10, choices=GENDER_CHOICES, blank=True)
    # the personal try-on model, built once from face_photo and reused for every try-on
    avatar = models.OneToOneField(PrivateImage, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    avatar_thumb = models.OneToOneField(PrivateImage, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    face_photo = models.OneToOneField(PrivateImage, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    def __str__(self):
        return f"{self.user.username} - {self.gender or 'Not set'}"


class SavedLook(models.Model):
    """An outfit the user kept: a try-on picture, or a combination from Outfit Suggestions or Mix & Match."""
    TRYON, SUGGESTION, MIX = 'tryon', 'suggestion', 'mix'
    SOURCE_CHOICES = [(TRYON, 'Virtual Try-On'), (SUGGESTION, 'Outfit Suggestions'), (MIX, 'Mix & Match')]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='saved_looks')
    source = models.CharField(max_length=12, choices=SOURCE_CHOICES, default=TRYON)
    # the try-on picture; outfit combinations have none and show their items instead
    picture = models.OneToOneField(PrivateImage, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    label = models.CharField(max_length=200, blank=True)
    clothes = models.ManyToManyField(Cloth, blank=True, related_name='saved_looks')
    # what each item was when saved (category, colour...), so the look still lists it if it is deleted later
    items = models.JSONField(default=list, blank=True)
    # the sorted item ids, e.g. "12-40": one saved combination per set of items
    combo_key = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['user', 'combo_key'], condition=~Q(source='tryon'),
                                    name='one_saved_outfit_per_combination'),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.label or 'Look'}"


class TryOnQuota(models.Model):
    """The user's virtual try-on allowance: settings.TRYON_DAILY_LIMIT successful try-ons per 24 hours.
    The 24 hours start with the first successful try-on; the rules live in tryon_limit.py."""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='tryon_quota')
    used = models.PositiveSmallIntegerField(default=0)
    period_start = models.DateTimeField(null=True, blank=True)
    running_since = models.DateTimeField(null=True, blank=True)   # set while a try-on is being generated

    class Meta:
        verbose_name = 'try-on allowance'

    def __str__(self):
        return f'{self.user.username}: {self.used} used'


class ActivityLog(models.Model):
    """What users do in the app, for the admin dashboard: sign-ups, uploads, try-ons, saved looks."""
    SIGNUP, UPLOAD, DELETE_ITEM, AVATAR, TRYON, SAVE_LOOK, SAVE_OUTFIT = (
        'signup', 'upload', 'delete_item', 'avatar', 'tryon', 'save_look', 'save_outfit')
    ACTION_CHOICES = [
        (SIGNUP, 'Created an account'),
        (UPLOAD, 'Uploaded a clothing item'),
        (DELETE_ITEM, 'Deleted a clothing item'),
        (AVATAR, 'Created an avatar'),
        (TRYON, 'Used virtual try-on'),
        (SAVE_LOOK, 'Saved a try-on look'),
        (SAVE_OUTFIT, 'Saved an outfit'),
    ]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='activity')
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    detail = models.CharField(max_length=200, blank=True)   # e.g. "White shirt + Blue jeans"; never a picture
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['user', 'action'], name='activity_user_action_idx')]

    def __str__(self):
        return f'{self.user.username}: {self.get_action_display()}'

    @classmethod
    def record(cls, user, action, detail=''):
        cls.objects.create(user=user, action=action, detail=detail[:200])
