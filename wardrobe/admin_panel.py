"""
The Glamora admin panel: a separate sign-in and dashboard for staff accounts.

Every view here checks on the server that the signed-in user is staff (staff_required), so hiding
links is never the only protection: a normal user who types an admin address gets "forbidden",
and a visitor who is not signed in is sent to the admin sign-in page.
The panel shows account details and usage counts, never passwords, pictures or activity logs.
"""
from datetime import timedelta
from functools import wraps
from urllib.parse import quote, urlencode, urlsplit

from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import Resolver404, resolve, reverse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .ai_utils import CATEGORY_LABELS
from .forms import AdminLoginForm
from .models import ActivityLog, Cloth, Profile, SavedLook

User = get_user_model()

# The admin pages a Back button or a sign-in may send the admin to: both open with a plain link.
# (The delete and log-out addresses only accept a form post, so a link to them would be an error page.)
BACK_PAGES = {'admin_dashboard', 'admin_user_detail'}


def staff_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            # keep the whole address (with the search and the Back target) so the admin lands back on the same page
            return redirect(f"{reverse('admin_login')}?next={quote(request.get_full_path(), safe='/')}")
        if not (request.user.is_active and request.user.is_staff):
            raise PermissionDenied
        response = view(request, *args, **kwargs)
        # admin pages are never kept in the browser's cache, so the browser's own Back button asks the server
        # again: after logging out it lands on the sign-in page, and after a delete it never shows the old user
        add_never_cache_headers(response)
        return response
    return wrapper


def _admin_page(url):
    """url if it is one of this site's admin pages that opens with a plain link (BACK_PAGES), else None."""
    if not url or not url.startswith('/admin-panel/') or not url_has_allowed_host_and_scheme(url, allowed_hosts=None):
        return None
    try:
        match = resolve(urlsplit(url).path)
    except Resolver404:
        return None
    return url if match.url_name in BACK_PAGES else None


def _back_url(request):
    """Where the Back button goes: the admin page the admin came from (the user list with its search kept),
    or the user list when there is none, it is not a safe admin page, or it is this same page."""
    back = _admin_page(request.GET.get('next', ''))
    if back and urlsplit(back).path != request.path:
        return back
    return reverse('admin_dashboard')


def admin_login(request):
    if request.user.is_authenticated and request.user.is_staff:
        return redirect('admin_dashboard')
    form = AdminLoginForm(request, data=request.POST or None)
    if request.method == 'POST' and form.is_valid():
        login(request, form.get_user())
        request.session.set_expiry(60 * 60 * 8)   # an admin session ends after 8 hours
        return redirect(_admin_page(request.POST.get('next', '')) or 'admin_dashboard')
    return render(request, 'wardrobe/admin/login.html', {'form': form, 'next': request.GET.get('next', '')})


@require_POST
def admin_logout(request):
    logout(request)
    return redirect('admin_login')


def _users():
    return User.objects.annotate(
        items=Count('clothes', distinct=True),
        looks=Count('saved_looks', distinct=True),
        tryons=Count('activity', filter=Q(activity__action=ActivityLog.TRYON), distinct=True),
    ).select_related('profile').order_by('-date_joined', '-id')


@staff_required
def admin_dashboard(request):
    week_ago = timezone.now() - timedelta(days=7)
    users = _users()
    query = request.GET.get('q', '').strip()[:60]
    if query:
        users = users.filter(Q(username__icontains=query) | Q(email__icontains=query))
    activity = ActivityLog.objects.select_related('user')
    return render(request, 'wardrobe/admin/dashboard.html', {
        'users': users,
        'query': query,
        # added to each user's link, so their page's Back button returns to this list with the same search
        'back_param': f"?{urlencode({'next': request.get_full_path()})}" if query else '',
        'stats': {
            'users': User.objects.filter(is_staff=False).count(),
            'new_users': User.objects.filter(is_staff=False, date_joined__gte=week_ago).count(),
            'items': Cloth.objects.count(),
            'tryons': activity.filter(action=ActivityLog.TRYON).count(),
            'tryons_week': activity.filter(action=ActivityLog.TRYON, created_at__gte=week_ago).count(),
            'looks': SavedLook.objects.count(),
            'avatars': Profile.objects.exclude(avatar=None).count(),
        },
    })


@staff_required
def admin_user_detail(request, user_id):
    back_url = _back_url(request)
    member = _users().filter(id=user_id).first()
    if member is None:
        # e.g. the browser's Back button after this user was deleted: return to the list, not an error page
        messages.info(request, 'That user no longer exists.')
        return redirect(back_url)
    profile = Profile.objects.filter(user=member).first()
    categories = (Cloth.objects.filter(user=member).values('category').annotate(n=Count('id')).order_by('-n'))
    return render(request, 'wardrobe/admin/user_detail.html', {
        'member': member,
        'profile': profile,
        'back_url': back_url,
        'back_label': 'Back to users' if resolve(urlsplit(back_url).path).url_name == 'admin_dashboard' else 'Back',
        'has_avatar': bool(profile and profile.avatar_id),
        'categories': [{'label': CATEGORY_LABELS.get(c['category'], c['category'] or 'Other'), 'n': c['n']}
                       for c in categories],
        'by_action': dict(ActivityLog.objects.filter(user=member).values_list('action').annotate(n=Count('id'))),
    })


@staff_required
@require_POST
def admin_delete_user(request, user_id):
    member = get_object_or_404(User, id=user_id)
    if member == request.user:
        messages.error(request, "You can't delete your own admin account here.")
        return redirect('admin_user_detail', user_id=member.id)
    if member.is_staff or member.is_superuser:
        messages.error(request, 'Admin accounts can only be removed by a superuser in Django admin.')
        return redirect('admin_user_detail', user_id=member.id)
    name = member.username or '(blank account)'
    with transaction.atomic():
        # every row that belongs to the user goes with the account (on_delete=CASCADE): their clothes and
        # the photos stored in them, saved looks, avatar and face photo, try-on allowance and activity log
        member.delete()
    messages.success(request, f'{name} and all of their data were deleted.')
    return redirect('admin_dashboard')
