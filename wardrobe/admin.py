from django.contrib import admin
from .models import ActivityLog, Cloth, Profile, SavedLook, TryOnQuota


@admin.register(Cloth)
class ClothAdmin(admin.ModelAdmin):
    # the photo itself (image_data) is not shown: the admin sees what the AI tagged, not the picture
    list_display = ['id', 'user', 'category', 'subtype', 'color', 'style', 'pattern', 'uploaded_at']
    list_filter = ['category', 'style', 'pattern']
    fields = ['user', 'category', 'subtype', 'color', 'style', 'pattern']


@admin.register(ActivityLog)
class ActivityLogAdmin(admin.ModelAdmin):
    list_display = ['user', 'action', 'detail', 'created_at']
    list_filter = ['action']
    readonly_fields = ['user', 'action', 'detail', 'created_at']


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    # the avatar and face photo are private pictures, so the admin shows only whether they exist
    list_display = ['user', 'gender', 'has_avatar']
    fields = ['user', 'gender']

    @admin.display(boolean=True)
    def has_avatar(self, obj):
        return obj.avatar_id is not None


@admin.register(SavedLook)
class SavedLookAdmin(admin.ModelAdmin):
    list_display = ['user', 'label', 'source', 'created_at']
    list_filter = ['source']
    exclude = ['picture']


@admin.register(TryOnQuota)
class TryOnQuotaAdmin(admin.ModelAdmin):
    list_display = ['user', 'used', 'period_start', 'running_since']
    actions = ['reset_allowance']

    @admin.action(description='Give back all try-on attempts (e.g. before a demo)')
    def reset_allowance(self, request, queryset):
        queryset.update(used=0, period_start=None, running_since=None)
