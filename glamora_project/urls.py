from django.contrib import admin
from django.urls import path
from django.conf import settings
from django.conf.urls.static import static
from wardrobe import admin_panel, views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', views.landing, name='landing'),
    path('register/', views.register, name='register'),
    path('login/', views.user_login, name='login'),
    path('logout/', views.user_logout, name='logout'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('add-cloth/', views.add_cloth, name='add_cloth'),
    path('clothes/<int:cloth_id>/photo/', views.cloth_image, name='cloth_image'),
    path('my-wardrobe/', views.my_wardrobe, name='my_wardrobe'),
    path('my-wardrobe/saved-looks/', views.saved_looks, name='saved_looks'),
    path('my-wardrobe/saved-looks/<int:look_id>/', views.saved_look_detail, name='saved_look_detail'),
    path('my-wardrobe/saved-looks/<int:look_id>/delete/', views.delete_look, name='delete_look'),
    path('delete-cloth/<int:cloth_id>/', views.delete_cloth, name='delete_cloth'),
    path('outfit-suggestions/', views.outfit_suggestions, name='outfit_suggestions'),
    path('match-checker/', views.match_checker, name='match_checker'),
    path('match-checker/rate/', views.match_rating, name='match_rating'),
    path('save-outfit/', views.save_outfit, name='save_outfit'),
    path('generate-avatar/', views.generate_avatar, name='generate_avatar'),
    path('delete-avatar/', views.delete_avatar, name='delete_avatar'),
    path('virtual-tryon/', views.virtual_tryon, name='virtual_tryon'),
    path('save-look/', views.save_look, name='save_look'),
    # private pictures (avatar, try-on results, saved looks) come from the database, for their owner only
    path('private/<int:image_id>/', views.private_image, name='private_image'),
    # the Glamora admin panel: its own sign-in, staff accounts only (Django's own admin stays at /admin/)
    path('admin-panel/login/', admin_panel.admin_login, name='admin_login'),
    path('admin-panel/logout/', admin_panel.admin_logout, name='admin_logout'),
    path('admin-panel/', admin_panel.admin_dashboard, name='admin_dashboard'),
    path('admin-panel/users/<int:user_id>/', admin_panel.admin_user_detail, name='admin_user_detail'),
    path('admin-panel/users/<int:user_id>/delete/', admin_panel.admin_delete_user, name='admin_delete_user'),
]

if settings.DEBUG:
    # nothing is served from the media folder any more (every picture is in the database); kept for anything added later
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
