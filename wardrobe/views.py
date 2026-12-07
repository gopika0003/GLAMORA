import os

from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, models, transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import private_media, tryon_limit
from .ai_utils import CATEGORY_LABELS, analyze_cloth, get_categories_for_gender
from .avatar_ai import build_avatar
from .forms import ClothForm, LoginForm, RegisterForm
from .hf_spaces import AIServiceError
from .models import ActivityLog, Cloth, PrivateImage, Profile, SavedLook
from .outfit_rating import rate_outfit
from .outfits import combo_key, item_snapshot, suggest_outfits
from .tryon_ai import describe, plan_outfit, run_tryon, slot_of, sort_outfit

MAX_FACE_PHOTO = 10 * 1024 * 1024


def _profile(user):
    return Profile.objects.get_or_create(user=user, defaults={'gender': 'other'})[0]


def _ids(values):
    return [int(v) for v in values if str(v).strip().isdigit()]


def _safe_next(request, url, fallback):
    """Only follow a ?next= link that stays on this site."""
    if url and url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()},
                                               require_https=request.is_secure()):
        return url
    return reverse(fallback)


def _saved_outfit_keys(user):
    return set(SavedLook.objects.filter(user=user).exclude(source=SavedLook.TRYON)
               .values_list('combo_key', flat=True))


# ---------------------------------------------------------------- public pages

def landing(request):
    return render(request, 'wardrobe/landing.html')


def register(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    form = RegisterForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        Profile.objects.create(user=user, gender=form.cleaned_data['gender'])
        ActivityLog.record(user, ActivityLog.SIGNUP)
        login(request, user)
        messages.success(request, f'Welcome to Glamora, {user.username}! ✨')
        return redirect('dashboard')
    return render(request, 'wardrobe/register.html', {'form': form})


def user_login(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    form = LoginForm(request, data=request.POST or None)
    if request.method == 'POST' and form.is_valid():
        login(request, form.get_user())
        if not form.cleaned_data.get('remember_me'):
            request.session.set_expiry(0)   # signed out when the browser is closed
        return redirect(_safe_next(request, request.POST.get('next'), 'dashboard'))
    return render(request, 'wardrobe/login.html', {
        'form': form,
        'next': request.POST.get('next') or request.GET.get('next', ''),
    })


def user_logout(request):
    logout(request)
    return redirect('landing')


# ---------------------------------------------------------------- dashboard and wardrobe

@login_required
def dashboard(request):
    clothes = Cloth.objects.filter(user=request.user).defer('image_data')
    profile = _profile(request.user)
    return render(request, 'wardrobe/dashboard.html', {
        'total_items': clothes.count(),
        'saved_count': SavedLook.objects.filter(user=request.user).count(),
        'allowance': tryon_limit.allowance(request.user),
        'category_breakdown': [{'label': CATEGORY_LABELS.get(row['category'], row['category'] or 'Other'), 'count': row['count']}
                               for row in clothes.values('category').annotate(count=models.Count('id')).order_by('-count')],
        'recent': clothes.order_by('-uploaded_at')[:6],
        'has_avatar': bool(profile.avatar_id),
    })


@login_required
def add_cloth(request):
    """Upload a photo. The AI reads its category, colour, style and pattern, and the item is saved
    as one row of the wardrobe_cloth table with the photo inside it."""
    gender = _profile(request.user).gender
    form = ClothForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        upload = form.cleaned_data['image']
        upload.seek(0)
        data = upload.read()
        try:
            with private_media.workspace() as tmp:
                ext = {'image/png': '.png', 'image/webp': '.webp'}.get(upload.content_type, '.jpg')
                tags = analyze_cloth(private_media.write_temp(tmp, f'upload{ext}', data),
                                     get_categories_for_gender(gender), gender)
        except Exception:
            form.add_error('image', "The AI couldn't read this photo right now. Please try again, "
                                    "or use a clearer photo of one item.")
        else:
            cloth = Cloth.objects.create(user=request.user, image_data=data, content_type=upload.content_type, **tags)
            ActivityLog.record(request.user, ActivityLog.UPLOAD, cloth.name)
            messages.success(request, f'{cloth.name} was added to your wardrobe.')
            return redirect('my_wardrobe')
    return render(request, 'wardrobe/add_cloth.html', {'form': form})


@login_required
def cloth_image(request, cloth_id):
    """A wardrobe photo, read from the wardrobe_cloth table. Only its owner can load it."""
    cloth = get_object_or_404(Cloth.objects.only('image_data', 'content_type', 'user'), id=cloth_id, user=request.user)
    response = HttpResponse(bytes(cloth.image_data), content_type=cloth.content_type)
    # a photo never changes once uploaded, so the browser may keep it; private: only for this user
    response['Cache-Control'] = 'private, max-age=86400'
    return response


@login_required
def my_wardrobe(request):
    gender = _profile(request.user).gender
    clothes = Cloth.objects.filter(user=request.user).defer('image_data').order_by('-uploaded_at')
    counts = dict(clothes.order_by().values_list('category').annotate(n=models.Count('id')))   # no ordering, or it splits the groups
    selected = request.GET.get('category', '')
    filters = [{'key': c, 'label': CATEGORY_LABELS.get(c, c.capitalize()), 'count': counts.get(c, 0)}
               for c in get_categories_for_gender(gender)]
    return render(request, 'wardrobe/wardrobe.html', {
        'tab': 'clothes',
        'clothes': clothes.filter(category=selected) if selected else clothes,
        'total': clothes.count(),
        'saved_count': SavedLook.objects.filter(user=request.user).count(),
        'filters': filters,
        'selected_category': selected,
    })


@login_required
def delete_cloth(request, cloth_id):
    """GET shows the 'are you sure' page (the wardrobe page asks in a popup instead); POST deletes."""
    cloth = get_object_or_404(Cloth, id=cloth_id, user=request.user)
    if request.method == 'POST':
        name = cloth.name
        cloth.delete()
        ActivityLog.record(request.user, ActivityLog.DELETE_ITEM, name)
        messages.success(request, f'{name} was deleted from your wardrobe.')
        return redirect(_safe_next(request, request.POST.get('next'), 'my_wardrobe'))
    return render(request, 'wardrobe/confirm_delete.html', {'cloth': cloth})


# ---------------------------------------------------------------- outfits

@login_required
def outfit_suggestions(request):
    """Outfits from the user's own wardrobe, ranked by the same rating as Mix & Match."""
    clothes = list(Cloth.objects.filter(user=request.user).defer('image_data').order_by('-uploaded_at'))
    pairs, one_pieces = suggest_outfits(clothes, _profile(request.user).gender)
    saved = _saved_outfit_keys(request.user)
    for outfit in pairs + one_pieces:
        outfit['saved'] = outfit['key'] in saved
        outfit['ids'] = ','.join(str(c.id) for c in outfit['items'])
    return render(request, 'wardrobe/outfit_suggestions.html', {
        'pairs': pairs,
        'one_pieces': one_pieces,
        'has_clothes': bool(clothes),
    })


def _match_context(request, selected_ids):
    """The rating for the picked items (None when fewer than two of them are the user's), and how many are picked."""
    items = sort_outfit(Cloth.objects.filter(user=request.user, id__in=selected_ids).defer('image_data'))
    result = None
    if len(items) >= 2:
        key = combo_key(items)
        ids = ','.join(str(c.id) for c in items)
        rating = rate_outfit(items)
        result = dict(rating, items=items, key=key, ids=ids,
                      wearable=rating['factors'][1]['score'] >= 40,   # no Save / Try on for e.g. two bottoms
                      saved=key in _saved_outfit_keys(request.user),
                      url=f"{reverse('match_checker')}?items={ids}")
    return {'result': result, 'picked': len(items)}


@login_required
def match_checker(request):
    clothes = Cloth.objects.filter(user=request.user).defer('image_data').order_by('-uploaded_at')
    if request.method == 'POST':
        # without JavaScript the form posts; show the result on a normal page address
        selected_ids = _ids(request.POST.getlist('items'))
        return redirect(f"{reverse('match_checker')}?items={','.join(map(str, selected_ids))}")
    selected_ids = _ids(request.GET.get('items', '').split(','))
    return render(request, 'wardrobe/match_checker.html', {
        'clothes': clothes,
        'selected_ids': selected_ids,
        **_match_context(request, selected_ids),
    })


@login_required
def match_rating(request):
    """The rating panel alone, for the Mix & Match page to update as items are ticked."""
    selected_ids = _ids(request.GET.get('items', '').split(','))
    html = render_to_string('wardrobe/_match_result.html', _match_context(request, selected_ids), request=request)
    return HttpResponse(html)


@login_required
@require_POST
def save_outfit(request):
    """Save a combination from Outfit Suggestions or Mix & Match to Saved Looks."""
    source = request.POST.get('source')
    if source not in (SavedLook.SUGGESTION, SavedLook.MIX):
        source = SavedLook.SUGGESTION
    fallback = 'outfit_suggestions' if source == SavedLook.SUGGESTION else 'match_checker'
    next_url = _safe_next(request, request.POST.get('next'), fallback)
    ids = set(_ids(request.POST.getlist('cloth_ids')))
    items = sort_outfit(Cloth.objects.filter(user=request.user, id__in=ids))
    if not items or len(items) != len(ids):
        messages.error(request, "This outfit couldn't be saved because one of its items is no longer in your wardrobe.")
        return redirect(next_url)

    key = combo_key(items)
    if key in _saved_outfit_keys(request.user):
        messages.info(request, 'This outfit is already in your Saved Looks.')
        return redirect(next_url)
    try:
        with transaction.atomic():
            look = SavedLook.objects.create(user=request.user, source=source, label=describe(items),
                                            items=item_snapshot(items), combo_key=key)
            look.clothes.set(items)
    except IntegrityError:   # the same outfit saved a moment ago, e.g. a double click
        messages.info(request, 'This outfit is already in your Saved Looks.')
    else:
        ActivityLog.record(request.user, ActivityLog.SAVE_OUTFIT, look.label)
        messages.success(request, 'Outfit saved to your Saved Looks ✨')
    return redirect(next_url)


def _with_pieces(look):
    """The look's items that are still in the wardrobe, top first."""
    by_id = {c.id: c for c in look.clothes.all()}
    look.pieces = sort_outfit(by_id.values())
    return look


@login_required
def saved_looks(request):
    looks = [_with_pieces(look) for look in SavedLook.objects.filter(user=request.user).prefetch_related('clothes')]
    return render(request, 'wardrobe/saved_looks.html', {
        'tab': 'looks',
        'looks': looks,
        'total': Cloth.objects.filter(user=request.user).count(),
        'saved_count': len(looks),
    })


@login_required
def saved_look_detail(request, look_id):
    look = _with_pieces(get_object_or_404(SavedLook.objects.prefetch_related('clothes'), id=look_id, user=request.user))
    present = {c.id for c in look.pieces}
    return render(request, 'wardrobe/saved_look.html', {
        'look': look,
        'missing': [i for i in look.items if i.get('id') not in present],
        'ids': ','.join(str(c.id) for c in look.pieces),
    })


@login_required
@require_POST
def delete_look(request, look_id):
    look = get_object_or_404(SavedLook, id=look_id, user=request.user)
    picture_id = look.picture_id
    look.delete()
    PrivateImage.objects.filter(id=picture_id).delete()
    messages.success(request, 'The look was deleted from your Saved Looks.')
    return redirect('saved_looks')


# ---------------------------------------------------------------- avatar and private pictures

@login_required
def private_image(request, image_id):
    """Serves a private picture to its owner only; anyone else gets 'not found'."""
    image = get_object_or_404(PrivateImage, id=image_id, owner=request.user)
    return private_media.image_response(image)


@login_required
def generate_avatar(request):
    """Create the user's personal model from a face photo and save it to their profile.
    A user who already has a model must delete it first."""
    profile = _profile(request.user)
    gender_known = profile.gender in ('male', 'female')
    error = None

    if request.method == 'POST' and not profile.avatar_id:
        face_photo = request.FILES.get('face_photo')
        gender = profile.gender if gender_known else request.POST.get('gender', '')
        if not face_photo:
            error = 'Please choose a photo of your face.'
        elif face_photo.size > MAX_FACE_PHOTO:
            error = 'That photo is too large. Please use one under 10 MB.'
        elif gender not in ('male', 'female'):
            error = 'Please choose whether your model should be female or male.'
        else:
            with private_media.workspace() as tmp:
                face_path = private_media.save_upload(face_photo, tmp, 'face-photo')
                avatar_path = os.path.join(tmp, 'avatar.png')
                try:
                    build_avatar(face_path, gender, avatar_path)
                except AIServiceError as e:
                    error = str(e)
                else:
                    with transaction.atomic():
                        profile.face_photo = private_media.store(request.user, PrivateImage.FACE,
                                                                 private_media.photo_to_jpeg(face_path), 'image/jpeg')
                        profile.avatar = private_media.store(request.user, PrivateImage.AVATAR,
                                                             private_media.read_file(avatar_path))
                        if not gender_known:
                            profile.gender = gender
                        profile.save()
                    ActivityLog.record(request.user, ActivityLog.AVATAR)
                    messages.success(request, 'Your avatar is ready. Pick an outfit to try on!')
                    return redirect('virtual_tryon')

    return render(request, 'wardrobe/generate_avatar.html', {
        'profile': profile,
        'gender_known': gender_known,
        'error': error,
    })


@login_required
@require_POST
def delete_avatar(request):
    """Remove the user's model, its face photo and their try-on result, so they can create a new one."""
    profile = _profile(request.user)
    old = [profile.avatar_id, profile.avatar_thumb_id, profile.face_photo_id]
    profile.avatar = profile.avatar_thumb = profile.face_photo = None
    profile.save()
    PrivateImage.objects.filter(id__in=[i for i in old if i]).delete()
    PrivateImage.objects.filter(owner=request.user, kind=PrivateImage.TRYON).delete()
    request.session.pop('last_tryon', None)
    messages.success(request, 'Your avatar was deleted. You can create a new one now.')
    return redirect('generate_avatar')


# ---------------------------------------------------------------- virtual try-on

TRYON_GROUPS = [
    # (heading, categories) in the order they appear on the try-on page
    ('Tops', ['top', 'kurti']),
    ('Shirts & T-Shirts', ['shirt']),
    ('Bottoms & Skirts', ['bottom']),
    ('Pants', ['pants']),
    ('Dresses', ['dress']),
    ('Sarees', ['saree']),
    ('Suits & Blazers', ['suit', 'blazer']),
    ('Traditional Wear', ['traditional']),
]


def _last_tryon(request):
    """The user's latest try-on result, if it still exists."""
    last = request.session.get('last_tryon')
    if last and PrivateImage.objects.filter(id=last.get('image_id'), owner=request.user,
                                            kind=PrivateImage.TRYON).exists():
        return last
    request.session.pop('last_tryon', None)
    return None


def _generate_tryon(user, profile, steps):
    with private_media.workspace() as tmp:
        avatar_path = private_media.write_temp(tmp, 'avatar.png', profile.avatar.data)
        out_path = os.path.join(tmp, 'result.png')
        run_tryon(avatar_path, steps, out_path, tmp)
        return private_media.store(user, PrivateImage.TRYON, private_media.read_file(out_path))


@login_required
def virtual_tryon(request):
    profile = _profile(request.user)
    if not profile.avatar_id:
        return redirect('generate_avatar')

    clothes = Cloth.objects.filter(user=request.user).defer('image_data').order_by('-uploaded_at')
    error = None
    limit_reached = False
    selected_ids = []

    if request.method == 'POST':
        selected_ids = _ids(request.POST.getlist('cloth_ids'))
        items = sort_outfit(clothes.filter(id__in=selected_ids))
        if tryon_limit.allowance(request.user).exhausted:
            limit_reached = True
            error = "Today's limit is over. Please try again tomorrow or come back after 24 hours."
        else:
            try:
                steps = plan_outfit(items)
                tryon_limit.start(request.user)
            except tryon_limit.LimitReached:
                limit_reached = True
                error = "Today's limit is over. Please try again tomorrow or come back after 24 hours."
            except tryon_limit.TryOnRunning:
                error = 'Your last try-on is still being created. Please wait for it to finish.'
            except AIServiceError as e:
                error = str(e)
                if 'limit is over' in error.lower() or 'today\'s limit' in error.lower():
                    limit_reached = True
            else:
                # a failed try-on gives its attempt back; only successful ones are counted
                try:
                    result = _generate_tryon(request.user, profile, steps)
                except AIServiceError as e:
                    tryon_limit.failed(request.user)
                    error = str(e)
                    if 'limit is over' in error.lower() or 'today\'s limit' in error.lower():
                        limit_reached = True
                except Exception:
                    tryon_limit.failed(request.user)
                    raise
                else:
                    tryon_limit.succeeded(request.user)
                    ActivityLog.record(request.user, ActivityLog.TRYON, describe(items))
                    PrivateImage.objects.filter(owner=request.user, kind=PrivateImage.TRYON).exclude(id=result.id).delete()
                    request.session['last_tryon'] = {'image_id': result.id, 'label': describe(items),
                                                     'ids': [c.id for c in items]}
                    return redirect('virtual_tryon')
    elif request.GET.get('items'):
        selected_ids = _ids(request.GET['items'].split(','))   # "Try this on" from a saved or suggested outfit

    last = _last_tryon(request)
    if not selected_ids and last:
        selected_ids = last['ids']

    groups = []
    for heading, cats in TRYON_GROUPS:
        group_items = [c for c in clothes if c.category in cats]
        if group_items:
            groups.append({'heading': heading, 'items': [
                {'cloth': c, 'slot': slot_of(c), 'kind': c.category} for c in group_items
            ]})
    known = {cat for _, cats in TRYON_GROUPS for cat in cats}
    others = [c for c in clothes if c.category not in known]
    if others:
        groups.append({'heading': 'Other', 'items': [
            {'cloth': c, 'slot': slot_of(c), 'kind': c.category} for c in others
        ]})

    allowance = tryon_limit.allowance(request.user)
    return render(request, 'wardrobe/virtual_tryon.html', {
        'groups': groups,
        'has_clothes': clothes.exists(),
        'avatar_id': profile.avatar_id,
        'result': last,
        'error': error,
        'selected_ids': selected_ids,
        'gender': profile.gender,
        'allowance': allowance,
        'limit_reached': limit_reached,
        'limit_message': tryon_limit.LIMIT_MESSAGE,
    })


@login_required
@require_POST
def save_look(request):
    """Keep the latest try-on result in Saved Looks."""
    last = _last_tryon(request)
    if not last:
        return redirect('virtual_tryon')
    if last.get('saved_id') and SavedLook.objects.filter(id=last['saved_id'], user=request.user).exists():
        messages.info(request, 'This look is already in your Saved Looks.')
        return redirect('virtual_tryon')

    result = PrivateImage.objects.get(id=last['image_id'], owner=request.user)
    items = sort_outfit(Cloth.objects.filter(user=request.user, id__in=last.get('ids', [])))
    with transaction.atomic():
        picture = private_media.store(request.user, PrivateImage.LOOK, bytes(result.data))
        look = SavedLook.objects.create(user=request.user, source=SavedLook.TRYON, picture=picture,
                                        label=last.get('label', ''), items=item_snapshot(items),
                                        combo_key=combo_key(items))
        look.clothes.set(items)
    last['saved_id'] = look.id
    request.session['last_tryon'] = last
    ActivityLog.record(request.user, ActivityLog.SAVE_LOOK, look.label)
    messages.success(request, 'Look saved to your Saved Looks ✨')
    return redirect('virtual_tryon')
