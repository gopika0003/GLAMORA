import io
import os
import shutil
import tempfile
from datetime import timedelta
from unittest import mock

import numpy as np
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape
from PIL import Image

from . import garment_prep, private_media, tryon_limit
from .hf_spaces import AIServiceError
from .models import ActivityLog, Cloth, PrivateImage, Profile, SavedLook, TryOnQuota
from .outfit_rating import rate_outfit
from .outfits import suggest_outfits
from .tryon_ai import plan_outfit, segmentation_free

TEMP_MEDIA = tempfile.mkdtemp()


def png_bytes(color='navy', size=(40, 40)):
    buf = io.BytesIO()
    Image.new('RGB', size, color).save(buf, 'PNG')
    return buf.getvalue()


def photo(name='item.png', color='navy'):
    return SimpleUploadedFile(name, png_bytes(color), content_type='image/png')


def fake_tryon(avatar_path, steps, out_path, work_dir):
    """Stands in for the AI try-on: writes a result picture where the real one would go."""
    with open(out_path, 'wb') as f:
        f.write(png_bytes('olive'))


def fake_avatar(face_path, gender, out_path):
    with open(out_path, 'wb') as f:
        f.write(png_bytes('beige', (60, 80)))


def media_files(*folders):
    found = []
    for folder in folders:
        for root, _, files in os.walk(os.path.join(TEMP_MEDIA, folder)):
            found += files
    return found


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class AppTestCase(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)
        os.makedirs(TEMP_MEDIA, exist_ok=True)

    def setUp(self):
        self.user = User.objects.create_user('ana', password='a-long-test-pass-1')
        self.profile = Profile.objects.create(user=self.user, gender='female')
        self.client.force_login(self.user)

    def give_avatar(self, user=None):
        user = user or self.user
        profile = user.profile
        profile.avatar = PrivateImage.objects.create(owner=user, kind=PrivateImage.AVATAR, data=png_bytes('beige'))
        profile.save()
        return profile.avatar

    def cloth(self, category, color='Black', subtype='none', user=None, style='', pattern=''):
        return Cloth.objects.create(user=user or self.user, image_data=png_bytes(), content_type='image/png',
                                    category=category, color=color, subtype=subtype, style=style, pattern=pattern)


# ---------------------------------------------------------------- pages, logo, sign up

class PageTests(AppTestCase):
    def test_dashboard_has_no_limit_count_card(self):
        page = self.client.get(reverse('dashboard'))
        self.assertContains(page, 'Total Items')
        self.assertContains(page, 'Saved Looks')
        self.assertNotContains(page, 'Try-ons left today')

    def test_logo_and_favicon_on_every_page(self):
        for name in ['dashboard', 'my_wardrobe', 'saved_looks', 'outfit_suggestions', 'match_checker',
                     'add_cloth', 'generate_avatar']:
            page = self.client.get(reverse(name))
            self.assertContains(page, 'glamora-logo.webp', msg_prefix=name)
            self.assertContains(page, 'favicon.ico', msg_prefix=name)
            for section in ['virtual_tryon', 'match_checker', 'outfit_suggestions', 'my_wardrobe', 'add_cloth']:
                self.assertContains(page, f'href="{reverse(section)}"', msg_prefix=name)
        self.client.logout()
        for name in ['landing', 'login', 'register']:
            page = self.client.get(reverse(name))
            self.assertContains(page, 'glamora-logo.webp', msg_prefix=name)
            self.assertContains(page, 'favicon.ico', msg_prefix=name)

    def test_login_and_register_are_separate_pages(self):
        self.client.logout()
        login_page = self.client.get(reverse('login')).content.decode()
        self.assertIn('Welcome back', login_page)
        self.assertNotIn('Create your Glamora account', login_page)
        self.assertNotIn('name="password2"', login_page)
        self.assertIn("Don't have an account?", login_page)
        self.assertIn(f'href="{reverse("register")}">Register here', login_page)
        register_page = self.client.get(reverse('register')).content.decode()
        self.assertIn('Create your Glamora account', register_page)
        self.assertNotIn('Welcome back', register_page)
        self.assertIn(f'href="{reverse("login")}">Login here', register_page)

    def test_sign_up_needs_a_gender_choice(self):
        self.client.logout()
        details = {'username': 'Riya', 'email': 'riya@gmail.com',
                   'password1': 'a-long-test-pass-2', 'password2': 'a-long-test-pass-2'}
        self.client.post(reverse('register'), {**details, 'gender': ''})
        self.assertFalse(User.objects.filter(username='Riya').exists())
        self.client.post(reverse('register'), {**details, 'gender': 'female'})
        self.assertEqual(User.objects.get(username='Riya').profile.gender, 'female')

    def test_sign_up_rules(self):
        # her rules: a name of letters and spaces, a Gmail address used only once, a password of 8 or more
        self.client.logout()
        good = {'username': 'Riya', 'email': 'riya@gmail.com', 'gender': 'female',
                'password1': 'a-long-test-pass-2', 'password2': 'a-long-test-pass-2'}
        for change, message in [({'username': 'riya123'}, 'only letters and spaces'),
                                ({'email': 'riya@yahoo.com'}, 'valid Gmail address'),
                                ({'password1': 'short1', 'password2': 'short1'}, 'at least 8 characters')]:
            page = self.client.post(reverse('register'), {**good, **change})
            self.assertContains(page, message)
        self.assertFalse(User.objects.filter(email='riya@gmail.com').exists())
        self.client.post(reverse('register'), good)
        self.assertTrue(User.objects.filter(email='riya@gmail.com').exists())
        self.client.logout()
        page = self.client.post(reverse('register'), {**good, 'username': 'Riyatwo'})
        self.assertContains(page, 'already registered')

    def test_login_without_remember_me_ends_with_the_browser(self):
        self.client.logout()
        self.client.post(reverse('login'), {'username': 'ana', 'password': 'a-long-test-pass-1'})
        self.assertTrue(self.client.session.get_expire_at_browser_close())

    def test_login_returns_to_the_page_asked_for(self):
        self.client.logout()
        page = self.client.post(reverse('login'), {'username': 'ana', 'password': 'a-long-test-pass-1',
                                                   'next': reverse('my_wardrobe'), 'remember_me': 'on'})
        self.assertRedirects(page, reverse('my_wardrobe'))

    def test_signed_out_visitors_are_sent_to_login(self):
        self.client.logout()
        page = self.client.get(reverse('dashboard'))
        self.assertRedirects(page, f"{reverse('login')}?next={reverse('dashboard')}")

    def test_get_started_leads_to_login_and_the_nav_has_nothing_else(self):
        self.client.logout()
        page = self.client.get(reverse('landing')).content.decode()
        nav = page[page.index('<nav class="hero-nav"'):page.index('</nav>')]
        self.assertIn(f'href="{reverse("login")}" class="nav-cta">Get Started', nav)
        for gone in ['>Home<', '>Login<', '>Register<']:
            self.assertNotIn(gone, nav)
        self.assertIn(f'href="{reverse("login")}" class="btn-hero btn-hero-solid">Get Started', page)
        self.assertIn('glamora-lifestyle.webp', page)

    def test_profile_button_is_a_plain_icon_never_the_avatar(self):
        self.give_avatar()
        for name in ['dashboard', 'my_wardrobe', 'add_cloth', 'match_checker', 'outfit_suggestions']:
            page = self.client.get(reverse(name)).content.decode()
            account = page[page.index('<details class="account">'):page.index('</details>')]
            self.assertIn('class="account-icon"', account, name)
            self.assertNotIn('<img', account, name)
            self.assertNotIn('/private/', account, name)

    def test_landing_has_no_made_up_numbers(self):
        self.client.logout()
        page = self.client.get(reverse('landing'))
        for claim in ['10K+', '5K+', '98%', 'Happy Users']:
            self.assertNotContains(page, claim)


# ---------------------------------------------------------------- wardrobe: add, view, delete

class WardrobeTests(AppTestCase):
    def test_failed_ai_tagging_shows_a_message(self):
        with mock.patch('wardrobe.views.analyze_cloth', side_effect=RuntimeError('groq down')):
            page = self.client.post(reverse('add_cloth'), {'image': photo('failing.png')})
        self.assertContains(page, 'read this photo right now')
        self.assertFalse(Cloth.objects.exists())

    TAGS = {'category': 'bottom', 'color': 'Red', 'subtype': 'skirt', 'style': 'party', 'pattern': 'solid'}

    def ai_reply(self, raw):
        """A fake Groq client whose vision model answers raw."""
        reply = mock.Mock()
        reply.choices = [mock.Mock(message=mock.Mock(content=raw))]
        client = mock.Mock()
        client.chat.completions.create.return_value = reply
        return client

    def test_any_photo_is_saved_without_a_clothing_check(self):
        for raw in ['{"category": "top", "color": "Red"}',
                    '{"is_clothing": false, "clothing_confidence": 3, "category": "top", "color": "Red"}']:
            client = self.ai_reply(raw)
            with mock.patch('wardrobe.ai_utils._get_client', return_value=client):
                page = self.client.post(reverse('add_cloth'), {'image': photo('mountains.png', 'green')})
            self.assertRedirects(page, reverse('my_wardrobe'))
            question = client.chat.completions.create.call_args.kwargs['messages'][0]['content'][0]['text']
            self.assertNotIn('is_clothing', question)       # the AI is only asked for the tags
            self.assertNotIn('clothing_confidence', question)
        self.assertEqual(Cloth.objects.count(), 2)
        self.assertEqual(ActivityLog.objects.filter(action=ActivityLog.UPLOAD).count(), 2)

    def test_a_file_that_only_looks_like_a_photo_is_refused_before_the_ai_tagging(self):
        with mock.patch('wardrobe.views.analyze_cloth') as check:
            page = self.client.post(reverse('add_cloth'),
                                    {'image': SimpleUploadedFile('shirt.jpg', b'not really a picture', 'image/jpeg')})
        self.assertEqual(page.status_code, 200)
        self.assertFalse(check.called)          # the file itself is read on the server, not its name
        self.assertContains(page, 'alert-error')
        self.assertFalse(Cloth.objects.exists())

    def test_upload_needs_only_the_photo_and_stores_it_in_the_table(self):
        page = self.client.get(reverse('add_cloth'))
        self.assertNotContains(page, 'name="category"')
        self.assertNotContains(page, 'name="description"')
        data = png_bytes('red')
        with mock.patch('wardrobe.views.analyze_cloth', return_value=dict(self.TAGS)):
            page = self.client.post(reverse('add_cloth'), {'image': SimpleUploadedFile('skirt.png', data, 'image/png')})
        self.assertRedirects(page, reverse('my_wardrobe'))
        item = Cloth.objects.get()
        self.assertEqual((item.user, item.category, item.subtype, item.style, item.pattern),
                         (self.user, 'bottom', 'skirt', 'party', 'solid'))
        self.assertEqual((bytes(item.image_data), item.content_type), (data, 'image/png'))
        self.assertEqual(media_files('clothes'), [])   # nothing written to the media folder
        self.assertTrue(ActivityLog.objects.filter(user=self.user, action=ActivityLog.UPLOAD).exists())

    def test_files_that_are_not_pictures_are_refused(self):
        fake = SimpleUploadedFile('notes.png', b'not really a picture', content_type='image/png')
        with mock.patch('wardrobe.views.analyze_cloth') as ai:
            page = self.client.post(reverse('add_cloth'), {'image': fake})
        self.assertContains(page, 'Upload a valid image')
        ai.assert_not_called()
        self.assertFalse(Cloth.objects.exists())

    def test_the_photo_is_served_from_the_database_to_its_owner_only(self):
        item = self.cloth('top')
        page = self.client.get(item.image_url)
        self.assertEqual((page.status_code, page['Content-Type']), (200, 'image/png'))
        self.assertEqual(page.content, png_bytes())
        self.assertIn('private', page['Cache-Control'])
        other = User.objects.create_user('bea', password='a-long-test-pass-3')
        self.client.force_login(other)
        self.assertEqual(self.client.get(item.image_url).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(item.image_url).status_code, 302)

    def test_photos_over_5_mb_are_refused(self):
        big = SimpleUploadedFile('big.png', png_bytes() + b'0' * (5 * 1024 * 1024), content_type='image/png')
        with mock.patch('wardrobe.views.analyze_cloth') as ai:
            page = self.client.post(reverse('add_cloth'), {'image': big})
        self.assertContains(page, 'larger than 5 MB')
        ai.assert_not_called()

    def test_every_item_has_view_and_delete_buttons(self):
        item = self.cloth('top', 'White')
        page = self.client.get(reverse('my_wardrobe'))
        self.assertContains(page, f'data-view-image="{item.image_url}"')
        self.assertContains(page, f'data-confirm="{reverse("delete_cloth", args=[item.id])}"')
        self.assertContains(page, 'Are you sure you want to delete this clothing item?')
        self.assertContains(page, 'Confirm Delete')

    def test_delete_asks_first_and_only_deletes_when_confirmed(self):
        item = self.cloth('top')
        page = self.client.get(reverse('delete_cloth', args=[item.id]))
        self.assertContains(page, 'Are you sure you want to delete this clothing item?')
        self.assertTrue(Cloth.objects.filter(id=item.id).exists())   # just asking deletes nothing
        self.client.post(reverse('delete_cloth', args=[item.id]))
        self.assertFalse(Cloth.objects.filter(id=item.id).exists())   # the photo was in the row, so it is gone too

    def test_nobody_can_delete_someone_elses_item(self):
        other = User.objects.create_user('bea', password='a-long-test-pass-3')
        item = self.cloth('top', user=other)
        self.assertEqual(self.client.post(reverse('delete_cloth', args=[item.id])).status_code, 404)
        self.assertTrue(Cloth.objects.filter(id=item.id).exists())

    def test_category_counts_on_the_filters(self):
        for _ in range(3):
            self.cloth('top')
        self.cloth('bottom', subtype='jean')
        page = self.client.get(reverse('my_wardrobe'))
        counts = {f['key']: f['count'] for f in page.context['filters']}
        self.assertEqual((counts['top'], counts['bottom'], counts['saree']), (3, 1, 0))


# ---------------------------------------------------------------- try-on garment rules

def cloth(category, subtype=''):
    return Cloth(category=category, subtype=subtype, color='Black')


def steps(*items):
    return [(category, c.category) for category, c in plan_outfit(list(items))]


class FemaleTryOnRules(SimpleTestCase):
    def test_top_and_bottom_worn_together(self):
        self.assertEqual(steps(cloth('top'), cloth('bottom', 'jean')), [('bottoms', 'bottom'), ('tops', 'top')])

    def test_skirt_sits_on_lower_body(self):
        self.assertEqual(steps(cloth('bottom', 'skirt')), [('bottoms', 'bottom')])

    def test_saree_alone_is_draped(self):
        self.assertEqual(steps(cloth('saree')), [('saree', 'saree')])

    def test_saree_with_anything_is_refused(self):
        with self.assertRaises(AIServiceError):
            plan_outfit([cloth('saree'), cloth('top')])

    def test_dress_alone_is_one_piece(self):
        self.assertEqual(steps(cloth('dress')), [('one-pieces', 'dress')])

    def test_dress_with_bottom_is_refused(self):
        with self.assertRaises(AIServiceError):
            plan_outfit([cloth('dress'), cloth('bottom', 'jean')])

    def test_kurti_counts_as_a_top(self):
        self.assertEqual(steps(cloth('kurti'), cloth('bottom', 'legging')), [('bottoms', 'bottom'), ('tops', 'kurti')])


class MaleTryOnRules(SimpleTestCase):
    def test_shirt_and_pants(self):
        self.assertEqual(steps(cloth('shirt'), cloth('pants', 'trouser')), [('bottoms', 'pants'), ('tops', 'shirt')])

    def test_suit_alone_is_full_outfit(self):
        self.assertEqual(steps(cloth('suit')), [('one-pieces', 'suit')])

    def test_kurta_over_pants(self):
        self.assertEqual(steps(cloth('traditional'), cloth('pants')), [('bottoms', 'pants'), ('tops', 'traditional')])

    def test_two_tops_refused(self):
        with self.assertRaises(AIServiceError):
            plan_outfit([cloth('shirt'), cloth('suit')])

    def test_two_bottoms_refused(self):
        with self.assertRaises(AIServiceError):
            plan_outfit([cloth('pants'), cloth('pants')])

    def test_nothing_picked(self):
        with self.assertRaises(AIServiceError):
            plan_outfit([])


def figure(waist):
    """A 300x400 'photo': light background, light blue top, a band at the waist, white trousers."""
    img = np.full((400, 300, 3), 228, np.uint8)
    img[110:200, 95:205] = (170, 210, 235)    # the top
    img[200:215, 95:205] = waist               # belt, midriff skin or more top
    img[215:390, 100:200] = (242, 242, 242)    # trousers
    return img


class UntuckedTops(SimpleTestCase):
    def test_the_waist_band_comes_from_the_untucked_edit_and_nothing_else(self):
        from .tryon_ai import blend_waist
        tucked = figure((20, 20, 20))                       # FASHN: top tucked in, black belt
        loose = figure((170, 210, 235))                     # the edit: the top covers the belt
        loose[215:232, 95:205] = (170, 210, 235)            # and hangs a little over the trousers
        blended = blend_waist(tucked, loose)
        self.assertTrue((np.abs(blended[207, 150].astype(int) - (170, 210, 235)) < 6).all())   # no belt any more
        self.assertTrue((blended[60, 150] == tucked[60, 150]).all())     # above the band: FASHN's own pixels
        self.assertTrue((blended[350, 150] == tucked[350, 150]).all())   # below the band too

    def test_a_cropped_top_stays_cropped(self):
        from .tryon_ai import blend_waist
        crop = figure((205, 150, 120))                      # bare midriff between top and trousers
        self.assertIsNone(blend_waist(crop, figure((170, 210, 235))))

    def test_nothing_to_fix(self):
        from .tryon_ai import blend_waist
        self.assertIsNone(blend_waist(figure((20, 20, 20)), figure((20, 20, 20))))

    def test_kurti_blend_waist_preserves_pants_below_hem(self):
        from .tryon_ai import blend_waist
        # Canvas: 1000h x 700w
        h, w = 1000, 700
        tucked = np.full((h, w, 3), (240, 240, 240), dtype=np.uint8)  # white jeans on legs
        tucked[280:480, 200:500] = (200, 100, 100)                    # tucked kurti top
        tucked[480:520, 200:500] = (20, 20, 20)                        # black belt / waistband

        loose = tucked.copy()
        # Untucked kurti hangs down to y=720 (mid-thigh/knee)
        loose[480:720, 200:500] = (200, 100, 100)
        # FLUX might draw salwar artifacts on the lower legs (y > 800)
        loose[820:950, 150:550] = (180, 180, 180)

        blended = blend_waist(tucked, loose, cloth=cloth('kurti'))
        self.assertIsNotNone(blended)
        # Kurti hem is untucked: belt is gone
        self.assertTrue((blended[500, 350] == (200, 100, 100)).all())
        # Bottom pant legs below kurti hem are strictly preserved from tucked (white jeans, not salwar)
        self.assertTrue((blended[850, 350] == tucked[850, 350]).all())
        self.assertTrue((blended[900, 250] == tucked[900, 250]).all())

    def test_kurti_untuck_prompt_instructs_to_keep_exact_bottoms(self):
        from .tryon_ai import untuck_prompt
        prompt = untuck_prompt(cloth('kurti'))
        self.assertIn('salwar or pyjama', prompt)
        self.assertIn('Keep the bottoms', prompt)

    def test_kurti_untuck_prompt_enforces_long_length(self):
        from .tryon_ai import untuck_prompt
        prompt = untuck_prompt(cloth('kurti'))
        self.assertIn('past the knees to calf level', prompt)
        self.assertIn('keep the kurti long as it is', prompt)
        self.assertIn('CRITICAL GARMENT LENGTH REQUIREMENT', prompt)
        self.assertNotIn('mid-thigh', prompt)

    def test_untuck_prompt_strictly_preserves_sleeve_lengths(self):
        from .tryon_ai import untuck_prompt
        top_prompt = untuck_prompt(cloth('top'))
        self.assertIn('half sleeves or short sleeves, they must remain exact half/short sleeves', top_prompt)
        self.assertIn('long sleeves, they must remain full long sleeves', top_prompt)
        self.assertIn('Never alter, lengthen, shorten, or redraw the sleeves', top_prompt)

        kurti_prompt = untuck_prompt(cloth('kurti'))
        self.assertIn('half sleeves or short sleeves, keep them exact half/short sleeves', kurti_prompt)
        self.assertIn('full long sleeves, keep them full long sleeves', kurti_prompt)

    def test_top_with_skirt_instructs_to_drape_over_skirt(self):
        from .tryon_ai import untuck_prompt
        skirt = cloth('bottom', subtype='skirt')
        prompt = untuck_prompt(cloth('top'), bottom_cloth=skirt)
        self.assertIn('outside over the skirt', prompt)
        self.assertIn('Keep the skirt, pleats, hem, bare legs', prompt)

    def test_top_short_sleeves_prompt_requires_bare_forearms_and_no_cuffs(self):
        import cv2
        from .tryon_ai import untuck_prompt, detect_top_sleeves
        import tempfile
        # Create a synthetic short-sleeve top image (wider at top shoulders, narrower below)
        im = np.full((400, 400, 3), 255, dtype=np.uint8)
        # Shoulders / short sleeves at y=50:150, x=50:350 (width=300)
        im[50:150, 50:350] = 50
        # Torso waist at y=150:350, x=130:270 (width=140)
        im[150:350, 130:270] = 50
        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tf:
            tmp_path = tf.name
        try:
            cv2.imwrite(tmp_path, im)
            sleeve = detect_top_sleeves(tmp_path)
            self.assertEqual(sleeve, 'short')
            prompt = untuck_prompt(cloth('top'), garment_path=tmp_path)
            self.assertIn('short sleeves', prompt)
            self.assertIn('Both forearms, wrists, and hands must be completely bare', prompt)
            self.assertIn('NO cuffs', prompt)
            self.assertNotIn('long sleeves down to the wrists', prompt)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_shirt_untuck_prompt_instructs_to_cover_belt_and_waistband(self):
        from .tryon_ai import untuck_prompt
        shirt_prompt = untuck_prompt(cloth('shirt'))
        self.assertIn('Untuck the shirt', shirt_prompt)
        self.assertIn('NO belt', shirt_prompt)
        self.assertIn('NO waistband is visible anywhere', shirt_prompt)
        self.assertIn('half sleeves or short sleeves, they must remain exact half/short sleeves', shirt_prompt)
        self.assertIn('long sleeves, they must remain full long sleeves', shirt_prompt)

    def test_shirt_short_sleeves_prompt_requires_bare_forearms_and_no_double_sleeves(self):
        import cv2
        from .tryon_ai import untuck_prompt, detect_garment_sleeves
        import tempfile
        # Create a synthetic short-sleeve shirt image (t-shirt shape)
        im = np.full((400, 400, 3), 255, dtype=np.uint8)
        im[50:150, 50:350] = 50
        im[150:350, 130:270] = 50
        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tf:
            tmp_path = tf.name
        try:
            cv2.imwrite(tmp_path, im)
            sleeve = detect_garment_sleeves(tmp_path)
            self.assertEqual(sleeve, 'short')
            prompt = untuck_prompt(cloth('shirt'), garment_path=tmp_path)
            self.assertIn('SHORT SLEEVES', prompt)
            self.assertIn('Both forearms, wrists, and hands must be completely bare', prompt)
            self.assertIn('NO long sleeves', prompt)
            self.assertIn('Both arms must have symmetrical, matching short sleeves', prompt)
            self.assertNotIn('full long sleeves down to the wrists', prompt)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_men_shirt_three_quarter_sleeves_prompt(self):
        from .tryon_ai import untuck_prompt
        from unittest import mock
        with mock.patch('wardrobe.tryon_ai.detect_garment_sleeves', return_value='three-quarter'):
            with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tf:
                tmp_path = tf.name
            try:
                prompt = untuck_prompt(cloth('shirt'), garment_path=tmp_path)
                self.assertIn('THREE-QUARTER (3/4th) SLEEVES', prompt)
                self.assertIn('mid-forearm', prompt)
                self.assertNotIn('FULL LONG SLEEVES', prompt)
            finally:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)

    def test_men_shirt_full_long_sleeves_prompt(self):
        from .tryon_ai import untuck_prompt
        from unittest import mock
        with mock.patch('wardrobe.tryon_ai.detect_garment_sleeves', return_value='long'):
            with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tf:
                tmp_path = tf.name
            try:
                prompt = untuck_prompt(cloth('shirt'), garment_path=tmp_path)
                self.assertIn('FULL LONG SLEEVES', prompt)
                self.assertIn('down to the wrists', prompt)
                self.assertNotIn('HALF SLEEVES', prompt)
                self.assertNotIn('THREE-QUARTER', prompt)
            finally:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)

    def test_men_sleeveless_shirt_detected_and_kept_bare(self):
        import cv2
        from .tryon_ai import untuck_prompt, detect_garment_sleeves
        import tempfile
        # Create a synthetic men's sleeveless shirt (tank/vest shape)
        im = np.full((400, 400, 3), 255, dtype=np.uint8)
        im[50:350, 130:270] = 50
        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tf:
            tmp_path = tf.name
        try:
            cv2.imwrite(tmp_path, im)
            sleeve = detect_garment_sleeves(tmp_path, cloth('shirt'))
            self.assertEqual(sleeve, 'sleeveless')
            prompt = untuck_prompt(cloth('shirt'), garment_path=tmp_path)
            self.assertIn('strictly SLEEVELESS', prompt)
            self.assertIn('bare, natural skin tone from shoulders to hands', prompt)
            self.assertNotIn('SHORT SLEEVES', prompt)
            self.assertNotIn('FULL LONG SLEEVES', prompt)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_blend_waist_preserves_sleeves_on_arms(self):
        from .tryon_ai import blend_waist
        h, w = 1000, 700
        tucked = np.full((h, w, 3), (240, 240, 240), dtype=np.uint8)
        # Model has half sleeves: bare skin on forearms at x=100 (left) and x=600 (right)
        tucked[450:650, 50:180] = (210, 180, 160)   # bare left arm
        tucked[450:650, 520:650] = (210, 180, 160)  # bare right arm
        tucked[380:480, 200:500] = (200, 100, 100)  # top
        tucked[480:520, 200:500] = (20, 20, 20)      # tucked waistband

        loose = tucked.copy()
        loose[480:580, 200:500] = (200, 100, 100)   # untucked hem on torso
        # FLUX hallucinated long sleeves on the arms
        loose[450:650, 50:180] = (200, 100, 100)    # hallucinated sleeve on left arm
        loose[450:650, 520:650] = (200, 100, 100)   # hallucinated sleeve on right arm

        blended = blend_waist(tucked, loose, cloth=cloth('top'))
        self.assertIsNotNone(blended)
        # Waistband is untucked
        self.assertTrue((blended[500, 350] == (200, 100, 100)).all())
        # Forearms strictly remain bare skin; sleeves were not altered or lengthened
        self.assertTrue((blended[550, 100] == (210, 180, 160)).all())
        self.assertTrue((blended[550, 600] == (210, 180, 160)).all())

    def test_female_sleeveless_peplum_top_detected_as_sleeveless(self):
        import cv2, tempfile
        from .tryon_ai import untuck_prompt, detect_garment_sleeves
        # Create a synthetic sleeveless peplum top: narrow chest & waist, flared bottom hem, overall aspect >= 0.72
        im = np.full((300, 300, 3), 255, dtype=np.uint8)
        # Narrow chest at y=50:150, x=100:200 (width=100, height=250 -> aspect_chest=0.40)
        im[50:150, 100:200] = 50
        # Narrow waist at y=150:230, x=105:195 (width=90 -> aspect_mid=0.36)
        im[150:230, 105:195] = 50
        # Flared peplum hem at bottom y=230:300, x=50:250 (width=200 -> overall aspect=200/250=0.80)
        im[230:300, 50:250] = 50
        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tf:
            tmp_path = tf.name
        try:
            cv2.imwrite(tmp_path, im)
            sleeve = detect_garment_sleeves(tmp_path, cloth('top'))
            self.assertEqual(sleeve, 'sleeveless')
            prompt = untuck_prompt(cloth('top'), garment_path=tmp_path)
            self.assertIn('strictly SLEEVELESS', prompt)
            self.assertIn('bare, natural skin from shoulders to hands', prompt)
            self.assertNotIn('FULL LONG SLEEVES', prompt)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_kurti_with_bottom_cloth_preserves_exact_bottom_colour_in_prompt(self):
        from .tryon_ai import untuck_prompt
        bottom = Cloth(category='bottom', subtype='palazzo', color='Beige')
        prompt = untuck_prompt(cloth('kurti'), bottom_cloth=bottom)
        self.assertIn('Beige palazzo pants', prompt)
        self.assertIn('exact Beige colour', prompt)
        self.assertIn('not be changed to blue', prompt)

    def test_top_with_bottom_cloth_preserves_exact_bottom_colour_in_prompt(self):
        from .tryon_ai import untuck_prompt
        bottom = Cloth(category='bottom', subtype='palazzo', color='Beige')
        prompt = untuck_prompt(cloth('top'), bottom_cloth=bottom)
        self.assertIn('Beige palazzo pants', prompt)
        self.assertIn('exact Beige colour', prompt)
        self.assertIn('not be changed to blue', prompt)

    def test_untuck_does_not_call_blend_waist_for_kurti(self):
        from . import tryon_ai
        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tf:
            real_path = tf.name
        try:
            with mock.patch.object(tryon_ai, 'is_tucked', return_value=True), \
                    mock.patch.object(tryon_ai, 'client') as mock_client, \
                    mock.patch.object(tryon_ai, 'fit_canvas'), \
                    mock.patch.object(tryon_ai, 'discard'), \
                    mock.patch.object(tryon_ai, 'gallery', return_value=['mock']), \
                    mock.patch.object(tryon_ai.face_utils, 'load_rgb', return_value=np.zeros((100, 100, 3), dtype=np.uint8)), \
                    mock.patch.object(tryon_ai.face_utils, 'align_to_reference', return_value=np.zeros((100, 100, 3), dtype=np.uint8)), \
                    mock.patch.object(tryon_ai.face_utils, 'save_rgb'), \
                    mock.patch.object(tryon_ai, 'blend_waist', return_value=np.ones((100, 100, 3), dtype=np.uint8)) as mock_blend:
                mock_client.return_value.predict.return_value = 'mock_result.png'
                tryon_ai._untuck(real_path, tempfile.gettempdir(), cloth=cloth('kurti'))
                mock_blend.assert_not_called()
        finally:
            if os.path.exists(real_path):
                os.remove(real_path)

    def test_untuck_calls_blend_waist_for_top(self):
        from . import tryon_ai
        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tf:
            real_path = tf.name
        try:
            with mock.patch.object(tryon_ai, 'is_tucked', return_value=True), \
                    mock.patch.object(tryon_ai, 'client') as mock_client, \
                    mock.patch.object(tryon_ai, 'fit_canvas'), \
                    mock.patch.object(tryon_ai, 'discard'), \
                    mock.patch.object(tryon_ai, 'gallery', return_value=['mock']), \
                    mock.patch.object(tryon_ai.face_utils, 'load_rgb', return_value=np.zeros((100, 100, 3), dtype=np.uint8)), \
                    mock.patch.object(tryon_ai.face_utils, 'align_to_reference', return_value=np.zeros((100, 100, 3), dtype=np.uint8)), \
                    mock.patch.object(tryon_ai.face_utils, 'save_rgb'), \
                    mock.patch.object(tryon_ai, 'blend_waist', return_value=np.ones((100, 100, 3), dtype=np.uint8)) as mock_blend:
                mock_client.return_value.predict.return_value = 'mock_result.png'
                tryon_ai._untuck(real_path, tempfile.gettempdir(), cloth=cloth('top'))
                mock_blend.assert_called_once()
        finally:
            if os.path.exists(real_path):
                os.remove(real_path)


    def test_paste_face_preserves_native_neck_below_chin(self):
        from . import face_utils
        shape = (400, 300, 3)
        avatar = np.full(shape, 160, dtype=np.uint8)  # skin
        tryon = np.full(shape, 220, dtype=np.uint8)   # lighter tryon

        box = np.array([50, 30, 150, 150])
        lms = np.array([[100, 80], [180, 80], [140, 120], [115, 160], [165, 160]], dtype=np.float32)

        with mock.patch.object(face_utils, 'detect_face', return_value=(box, lms)), \
                mock.patch.object(face_utils, 'skin_tone', return_value=np.array([160., 128., 128.])):
            # Neck row (y=255, mouth is at 160, eye_dist=80) is untouched; keeps AI model's native neck
            pasted_face = face_utils.paste_face(avatar, tryon)
            self.assertEqual(pasted_face[255, 140, 0], 220)
            # Face center (y=120) receives avatar face
            self.assertEqual(pasted_face[120, 140, 0], 160)

    def test_if_the_editor_fails_the_try_on_keeps_its_result(self):
        from . import tryon_ai
        with mock.patch.object(tryon_ai, 'is_tucked', return_value=True), \
                mock.patch.object(tryon_ai, 'client', side_effect=RuntimeError('quota')):
            self.assertEqual(tryon_ai._untuck('result.png', tempfile.gettempdir()), 'result.png')

    def test_tops_that_are_not_tucked_are_left_exactly_as_drawn(self):
        from . import tryon_ai
        with mock.patch.object(tryon_ai, 'is_tucked', return_value=False), \
                mock.patch.object(tryon_ai, 'client') as editor:
            self.assertEqual(tryon_ai._untuck('result.png', tempfile.gettempdir()), 'result.png')
        editor.assert_not_called()   # no edit, no extra GPU use

    def test_if_the_tuck_check_fails_nothing_is_edited(self):
        from . import tryon_ai
        with mock.patch.object(tryon_ai, 'is_tucked', side_effect=RuntimeError('groq down')), \
                mock.patch.object(tryon_ai, 'client') as editor:
            self.assertEqual(tryon_ai._untuck('result.png', tempfile.gettempdir()), 'result.png')
        editor.assert_not_called()

    def test_untucking_passes_garment_photo_to_flux_to_preserve_motifs(self):
        from . import tryon_ai
        with mock.patch.object(tryon_ai, 'is_tucked', return_value=True), \
                mock.patch.object(tryon_ai, 'client') as client_mock, \
                mock.patch('os.path.exists', return_value=True):
            instance = client_mock.return_value
            instance.predict.return_value = 'raw.png'
            with mock.patch.object(tryon_ai, 'gallery', return_value=['dummy_gallery']), \
                    mock.patch.object(tryon_ai, 'result_path', return_value='raw.png'), \
                    mock.patch.object(tryon_ai, 'fit_canvas'), \
                    mock.patch.object(tryon_ai, 'discard'), \
                    mock.patch.object(tryon_ai.face_utils, 'load_rgb', return_value=np.zeros((100, 100, 3), dtype=np.uint8)), \
                    mock.patch.object(tryon_ai.face_utils, 'align_to_reference', side_effect=lambda a, b: a), \
                    mock.patch.object(tryon_ai.face_utils, 'save_rgb'):
                tryon_ai._untuck('result.png', tempfile.gettempdir(), cloth=cloth('kurti'), garment_path='garment.png')
                instance.predict.assert_called_once()
                _, kwargs = instance.predict.call_args
                prompt = kwargs.get('prompt')
                self.assertIn('Untuck the kurti', prompt)
                self.assertIn('image 2', prompt)
                self.assertIn('floral buttis', prompt)

    def test_tops_kurtis_and_dresses_are_untucked(self):
        from . import tryon_ai
        work = tempfile.mkdtemp()
        avatar = os.path.join(work, 'avatar.png')
        Image.new('RGB', (75, 100), 'white').save(avatar)

        def dressed(person, garment, cloth, category):
            out = os.path.join(work, f'raw_{category}.png')
            Image.new('RGB', (75, 100), 'olive').save(out)
            return out

        def photographed(*items):
            for c in items:
                c.image_data = png_bytes()   # the photo stored in the row
            return list(items)

        for items, expected in [(photographed(cloth('top'), cloth('bottom', 'jean')), 1),
                                (photographed(cloth('kurti')), 1), (photographed(cloth('dress')), 1)]:
            with mock.patch.object(tryon_ai, 'prepare_garment', side_effect=lambda src, out, **kw: out), \
                    mock.patch.object(tryon_ai, '_dress', side_effect=dressed), \
                    mock.patch.object(tryon_ai, '_untuck', side_effect=lambda path, work_dir, **kw: path) as untuck:
                tryon_ai.run_tryon(avatar, plan_outfit(items), os.path.join(work, 'out.png'), work)
            self.assertEqual(untuck.call_count, expected, [c.category for c in items])
        shutil.rmtree(work, ignore_errors=True)

    def test_fashn_runs_in_its_default_mode(self):
        self.assertTrue(segmentation_free(cloth('shirt'), 'tops'))
        self.assertTrue(segmentation_free(cloth('bottom', 'jean'), 'bottoms'))
        self.assertFalse(segmentation_free(cloth('dress'), 'one-pieces'))
        self.assertFalse(segmentation_free(cloth('bottom', 'skirt'), 'bottoms'))
        self.assertFalse(segmentation_free(cloth('bottom', 'shorts'), 'bottoms'))
        self.assertTrue(segmentation_free(cloth('kurti'), 'tops'))

    def test_kurti_uses_tops_category_in_fashn_to_preserve_bottoms(self):
        from . import tryon_ai
        with mock.patch.object(tryon_ai, 'client') as client_mock, \
                mock.patch.object(tryon_ai, 'handle_file', return_value='dummy_handle'), \
                mock.patch.object(tryon_ai, 'result_path', return_value='out.png'):
            instance = client_mock.return_value
            instance.predict.return_value = 'raw.png'
            tryon_ai._fashn('person.png', 'garment.png', cloth('kurti'), 'tops')
            instance.predict.assert_called_once()
            _, kwargs = instance.predict.call_args
            self.assertEqual(kwargs.get('category'), 'tops')
            self.assertTrue(kwargs.get('segmentation_free'))

    def test_clean_neckline_removes_floating_back_collar_and_preserves_clean_necks(self):
        from . import face_utils
        shape = (200, 200, 3)
        avatar = np.full(shape, 180, dtype=np.uint8)  # skin
        tryon_clean = np.full(shape, 180, dtype=np.uint8)  # skin

        # Mock detect_face and skin_tone
        box = np.array([40, 20, 120, 120])
        lms = np.array([[70, 60], [130, 60], [100, 90], [80, 120], [120, 120]], dtype=np.float32)

        with mock.patch.object(face_utils, 'detect_face', return_value=(box, lms)), \
                mock.patch.object(face_utils, 'skin_tone', return_value=np.array([180., 128., 128.])), \
                mock.patch.object(face_utils, 'align_to_reference', side_effect=lambda a, b: a):
            # 1. Clean neck is preserved exactly
            res_clean = face_utils.ensure_clean_neckline(avatar, tryon_clean)
            self.assertTrue(np.array_equal(tryon_clean, res_clean))

            # 2. Try-on with a floating collar band across the neck (non-skin) with skin below it
            tryon_artifact = tryon_clean.copy()
            # mouth is at y=120, chin is at y=159. Add floating collar gap at y=170..180
            tryon_artifact[170:180, 70:130] = [20, 20, 20]  # dark collar band
            res_fixed = face_utils.ensure_clean_neckline(avatar, tryon_artifact)
            # The dark collar band should be removed/replaced with skin
            self.assertFalse(np.array_equal(tryon_artifact, res_fixed))
            self.assertTrue(res_fixed[175, 100, 0] > 100)

    def test_fashn_selects_photo_type_based_on_model_or_flat_lay(self):
        from . import tryon_ai, face_utils
        with mock.patch.object(tryon_ai, 'client') as client_mock, \
                mock.patch.object(tryon_ai, 'handle_file', return_value='dummy_handle'), \
                mock.patch.object(tryon_ai, 'result_path', return_value='out.png'):
            instance = client_mock.return_value
            instance.predict.return_value = 'raw.png'

            # 1. Flat-lay garment (no human face) selects 'flat-lay' to faithfully preserve sleeve lengths
            tryon_ai._fashn('person.png', 'garment.png', cloth('top'), 'tops')
            instance.predict.assert_called_once()
            _, kwargs = instance.predict.call_args
            self.assertEqual(kwargs.get('garment_photo_type'), 'flat-lay')

            # 2. Garment with a model's face selects 'model'
            instance.predict.reset_mock()
            with mock.patch.object(face_utils, 'load_rgb', return_value=np.zeros((100, 100, 3), dtype=np.uint8)), \
                    mock.patch.object(face_utils, 'detect_face', return_value=(None, None)), \
                    mock.patch('os.path.exists', return_value=True):
                tryon_ai._fashn('person.png', 'model_garment.png', cloth('top'), 'tops')
                instance.predict.assert_called_once()
                _, kwargs = instance.predict.call_args
                self.assertEqual(kwargs.get('garment_photo_type'), 'model')


class TryOnUsesTheExactGarment(SimpleTestCase):
    def test_a_failed_fashn_step_is_an_error_not_a_redrawn_garment(self):
        from . import tryon_ai
        with mock.patch.object(tryon_ai, '_fashn', side_effect=RuntimeError('space down')), \
                mock.patch.object(tryon_ai, '_drape_saree') as editor:
            with self.assertRaises(AIServiceError):
                tryon_ai._dress('person.png', 'garment.png', cloth('top'), 'tops')
        editor.assert_not_called()


class QuotaAndLimitMessageTests(SimpleTestCase):
    def test_is_quota_error_identifies_all_limit_and_quota_errors(self):
        from .hf_spaces import is_quota_error
        for err in [
            '429 Client Error: Too Many Requests',
            'You have exceeded your GPU quota',
            'Rate limit reached',
            'Daily limit reached',
            'Usage limit reached',
            'ZeroGPU quota exceeded',
            'ZeroGPU: No GPU available',
            'The server is busy. GPU limit exceeded',
            'Queue full',
            'Today\'s limit is over',
            'Capacity reached for this space',
            'Server overloaded, please try later',
        ]:
            self.assertTrue(is_quota_error(err), f'Failed to identify: {err}')

        for non_quota in ['File not found', 'Invalid JSON syntax', 'KeyError: prompt']:
            self.assertFalse(is_quota_error(non_quota), f'Incorrectly flagged: {non_quota}')

    def test_friendly_error_shows_todays_limit_is_over(self):
        from .hf_spaces import friendly_error
        msg = friendly_error(['429 Too Many Requests: GPU quota reached'])
        self.assertIn("Today's limit is over", msg)
        self.assertIn("Please try again tomorrow", msg)

        fallback = friendly_error(['Network connection reset'])
        self.assertEqual(fallback, 'The AI server could not finish this request. Please try again in a minute.')


# ---------------------------------------------------------------- garment photo preparation

class GarmentPrepTests(SimpleTestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_plain_studio_photos_are_sent_unchanged(self):
        img = Image.new('RGB', (200, 240), (236, 236, 236))
        img.paste(Image.new('RGB', (100, 140), (40, 90, 160)), (50, 50))
        src, out = os.path.join(self.dir, 'a.png'), os.path.join(self.dir, 'b.png')
        img.save(src)
        with mock.patch.object(garment_prep, '_garment_mask') as model:
            garment_prep.prepare_garment(src, out)
        model.assert_not_called()
        self.assertTrue(np.array_equal(np.array(Image.open(out)), np.array(img)))

    def test_busy_backgrounds_are_replaced_with_white(self):
        rng = np.random.default_rng(1)
        busy = rng.integers(0, 255, (240, 200, 3), dtype=np.uint8)
        busy[60:180, 50:150] = (250, 250, 245)   # the white garment
        mask = np.zeros((240, 200), np.float32)
        mask[60:180, 50:150] = 1
        src, out = os.path.join(self.dir, 'a.png'), os.path.join(self.dir, 'b.png')
        Image.fromarray(busy).save(src)
        with mock.patch.object(garment_prep, '_garment_mask', return_value=mask):
            garment_prep.prepare_garment(src, out)
        result = np.array(Image.open(out))
        self.assertTrue((result[:3, :3] == 255).all())                     # background is now white
        self.assertTrue((result[result.shape[0] // 2, result.shape[1] // 2] == (250, 250, 245)).all())   # garment untouched

    def test_transparent_pngs_go_on_white(self):
        src, out = os.path.join(self.dir, 'a.png'), os.path.join(self.dir, 'b.png')
        Image.new('RGBA', (50, 50), (0, 0, 0, 0)).save(src)
        garment_prep.prepare_garment(src, out)
        self.assertEqual(Image.open(out).convert('RGB').getpixel((2, 2)), (255, 255, 255))


# ---------------------------------------------------------------- daily try-on limit

@override_settings(TRYON_DAILY_LIMIT=5)
class TryOnLimitTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.give_avatar()
        self.top = self.cloth('top', 'White')

    def try_on(self, **patches):
        with mock.patch('wardrobe.views.run_tryon', **(patches or {'side_effect': fake_tryon})) as run:
            page = self.client.post(reverse('virtual_tryon'), {'cloth_ids': [self.top.id]}, follow=True)
        return page, run

    def test_a_new_user_has_five_attempts_and_sees_them(self):
        page = self.client.get(reverse('virtual_tryon'))
        self.assertEqual(page.context['allowance'].remaining, 5)
        self.assertContains(page, 'data-remaining="5"')

    def test_each_successful_try_on_counts_down(self):
        for left in [4, 3, 2, 1, 0]:
            page, _ = self.try_on()
            self.assertEqual(page.context['allowance'].remaining, left)
            self.assertContains(page, f'data-remaining="{left}"')

    def test_failed_try_ons_do_not_count(self):
        page, _ = self.try_on(side_effect=AIServiceError('The AI server could not finish this request.'))
        self.assertContains(page, 'could not finish this request')
        self.assertEqual(tryon_limit.allowance(self.user).remaining, 5)
        self.assertIsNone(TryOnQuota.objects.get(user=self.user).running_since)

    def test_after_five_the_friendly_message_shows_and_nothing_runs(self):
        for _ in range(5):
            self.try_on()
        page, run = self.try_on()
        run.assert_not_called()
        self.assertContains(page, escape("Today's limit is over!"))
        self.assertContains(page, escape("You've used all your virtual try-on attempts for today."))
        self.assertContains(page, 'Thank you for using Glamora! ✨')
        self.assertContains(page, 'Your next 5 attempts will be available in')

    def test_the_count_survives_logging_out_and_in(self):
        self.try_on()
        self.try_on()
        self.client.logout()
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('virtual_tryon')).context['allowance'].remaining, 3)

    def test_all_five_come_back_24_hours_after_the_first_try_on(self):
        for _ in range(5):
            self.try_on()
        quota = TryOnQuota.objects.get(user=self.user)
        quota.period_start = timezone.now() - timedelta(hours=23, minutes=59)
        quota.save()
        self.assertEqual(tryon_limit.allowance(self.user).remaining, 0)
        quota.period_start = timezone.now() - timedelta(hours=24, seconds=1)
        quota.save()
        self.assertEqual(tryon_limit.allowance(self.user).remaining, 5)
        page, run = self.try_on()
        run.assert_called_once()
        self.assertEqual(page.context['allowance'].remaining, 4)

    def test_a_second_request_while_one_runs_is_refused(self):
        tryon_limit.start(self.user)                       # first request reserved its attempt
        with self.assertRaises(tryon_limit.TryOnRunning):
            tryon_limit.start(self.user)                   # a parallel request cannot start
        page, run = self.try_on()
        run.assert_not_called()
        self.assertContains(page, 'still being created')

    def test_parallel_requests_cannot_go_over_the_limit(self):
        for _ in range(4):
            tryon_limit.start(self.user)
            tryon_limit.succeeded(self.user)
        tryon_limit.start(self.user)                       # the 5th is running
        with self.assertRaises(tryon_limit.TryOnRunning):
            tryon_limit.start(self.user)
        tryon_limit.succeeded(self.user)
        with self.assertRaises(tryon_limit.LimitReached):
            tryon_limit.start(self.user)

    def test_a_try_on_cut_off_mid_way_does_not_block_forever(self):
        tryon_limit.start(self.user)
        TryOnQuota.objects.filter(user=self.user).update(running_since=timezone.now() - timedelta(minutes=20))
        tryon_limit.start(self.user)                       # the stale one is ignored

    def test_wait_text(self):
        self.assertEqual(tryon_limit.format_wait(timedelta(hours=12, minutes=30)), '12 hours and 30 minutes')
        self.assertEqual(tryon_limit.format_wait(timedelta(hours=1)), '1 hour')
        self.assertEqual(tryon_limit.format_wait(timedelta(seconds=20)), '1 minute')
        self.assertEqual(tryon_limit.format_wait(timedelta(0)), 'less than a minute')

    def test_users_have_separate_allowances(self):
        for _ in range(5):
            self.try_on()
        other = User.objects.create_user('bea', password='a-long-test-pass-3')
        self.assertEqual(tryon_limit.allowance(other).remaining, 5)


# ---------------------------------------------------------------- private pictures

class PrivatePictureTests(AppTestCase):
    def test_creating_an_avatar_stores_it_in_the_database_not_the_media_folder(self):
        with mock.patch('wardrobe.views.build_avatar', side_effect=fake_avatar):
            page = self.client.post(reverse('generate_avatar'), {'face_photo': photo('me.jpg', 'peru')})
        self.assertRedirects(page, reverse('virtual_tryon'))
        profile = Profile.objects.get(user=self.user)
        self.assertEqual(profile.avatar.kind, PrivateImage.AVATAR)
        self.assertEqual(profile.face_photo.content_type, 'image/jpeg')
        self.assertEqual(media_files('avatars', 'face_uploads', 'tryon_results', 'saved_looks', 'work'), [])

    def test_a_try_on_leaves_no_files_behind(self):
        self.give_avatar()
        top = self.cloth('top')
        with mock.patch('wardrobe.views.run_tryon', side_effect=fake_tryon):
            self.client.post(reverse('virtual_tryon'), {'cloth_ids': [top.id]})
        self.assertTrue(PrivateImage.objects.filter(owner=self.user, kind=PrivateImage.TRYON).exists())
        self.assertEqual(media_files('tryon_results', 'work'), [])

    def test_owner_can_see_their_picture_and_it_is_not_cached(self):
        avatar = self.give_avatar()
        page = self.client.get(reverse('private_image', args=[avatar.id]))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page['Content-Type'], 'image/png')
        self.assertIn('no-store', page['Cache-Control'])

    def test_nobody_else_can_see_it(self):
        avatar = self.give_avatar()
        other = User.objects.create_user('bea', password='a-long-test-pass-3')
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse('private_image', args=[avatar.id])).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(reverse('private_image', args=[avatar.id])).status_code, 302)

    def test_deleting_the_avatar_deletes_its_pictures(self):
        self.give_avatar()
        self.client.post(reverse('delete_avatar'))
        self.assertFalse(PrivateImage.objects.filter(owner=self.user).exists())
        self.assertIsNone(Profile.objects.get(user=self.user).avatar)

    def test_face_photos_lose_their_location_data(self):
        path = os.path.join(TEMP_MEDIA, 'exif.jpg')
        img = Image.new('RGB', (30, 30), 'tan')
        exif = Image.Exif()
        exif[0x010F] = 'PhoneMaker'
        img.save(path, exif=exif)
        self.assertEqual(dict(Image.open(io.BytesIO(private_media.photo_to_jpeg(path))).getexif()), {})


# ---------------------------------------------------------------- saved looks and outfits

class SavedOutfitTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.top = self.cloth('top', 'White')
        self.jeans = self.cloth('bottom', 'Black', 'jean')

    def save(self, source='suggestion', ids=None, follow=False):
        return self.client.post(reverse('save_outfit'), {
            'source': source, 'cloth_ids': ids or [self.jeans.id, self.top.id], 'next': reverse('outfit_suggestions'),
        }, follow=follow)

    def test_save_outfit_keeps_the_exact_items(self):
        page = self.save(follow=True)
        self.assertContains(page, 'Outfit saved to your Saved Looks')
        look = SavedLook.objects.get()
        self.assertEqual((look.source, look.label), ('suggestion', 'White top + Black jeans'))
        self.assertEqual(set(look.clothes.all()), {self.top, self.jeans})
        self.assertEqual({i['color'] for i in look.items}, {'White', 'Black'})

    def test_the_same_outfit_is_not_saved_twice(self):
        self.save()
        page = self.save(source='mix', follow=True)   # the same pair from Mix & Match
        self.assertContains(page, 'already in your Saved Looks')
        self.assertEqual(SavedLook.objects.count(), 1)

    def test_someone_elses_items_cannot_be_saved(self):
        other = User.objects.create_user('bea', password='a-long-test-pass-3')
        theirs = self.cloth('top', user=other)
        self.save(ids=[theirs.id, self.jeans.id])
        self.assertFalse(SavedLook.objects.exists())

    def test_suggestions_and_mix_and_match_have_save_buttons(self):
        page = self.client.get(reverse('outfit_suggestions'))
        self.assertContains(page, 'Save Outfit')
        page = self.client.get(reverse('match_checker') + f'?items={self.top.id},{self.jeans.id}')
        self.assertContains(page, 'Save Outfit')
        self.save()
        self.assertContains(self.client.get(reverse('outfit_suggestions')), 'Saved')

    def test_saved_looks_live_inside_my_wardrobe(self):
        self.save()
        page = self.client.get(reverse('saved_looks'))
        self.assertContains(page, 'White top + Black jeans')
        self.assertContains(page, f'href="{reverse("my_wardrobe")}"')   # the wardrobe tabs
        self.assertContains(self.client.get(reverse('my_wardrobe')), 'Saved Looks <span class="count">1</span>')

    def test_a_look_still_lists_an_item_deleted_later(self):
        self.save()
        look = SavedLook.objects.get()
        self.client.post(reverse('delete_cloth', args=[self.top.id]))
        page = self.client.get(reverse('saved_look_detail', args=[look.id]))
        self.assertContains(page, 'deleted from your wardrobe')

    def test_other_users_looks_are_private(self):
        self.save()
        look = SavedLook.objects.get()
        other = User.objects.create_user('bea', password='a-long-test-pass-3')
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse('saved_look_detail', args=[look.id])).status_code, 404)

    def test_saving_a_try_on_copies_its_picture_once(self):
        self.give_avatar()
        with mock.patch('wardrobe.views.run_tryon', side_effect=fake_tryon):
            self.client.post(reverse('virtual_tryon'), {'cloth_ids': [self.top.id, self.jeans.id]})
        self.client.post(reverse('save_look'))
        self.client.post(reverse('save_look'))
        look = SavedLook.objects.get()
        self.assertEqual(look.source, 'tryon')
        self.assertEqual(look.picture.kind, PrivateImage.LOOK)

    def test_deleting_a_look_deletes_its_picture(self):
        picture = PrivateImage.objects.create(owner=self.user, kind=PrivateImage.LOOK, data=png_bytes())
        look = SavedLook.objects.create(user=self.user, picture=picture, label='x')
        self.client.post(reverse('delete_look', args=[look.id]))
        self.assertFalse(PrivateImage.objects.filter(id=picture.id).exists())

    def test_mix_and_match_needs_two_items(self):
        page = self.client.get(reverse('match_checker') + f'?items={self.top.id}')
        self.assertContains(page, 'Pick one more piece')
        self.assertIsNone(page.context['result'])


# ---------------------------------------------------------------- outfit suggestions and the Mix & Match rating

def item(id, category, color, subtype='none', style='', pattern=''):
    return Cloth(id=id, category=category, color=color, subtype=subtype, style=style, pattern=pattern)


class RatingTests(SimpleTestCase):
    def test_a_classic_outfit_scores_high_and_says_why(self):
        r = rate_outfit([item(1, 'top', 'White', style='casual'), item(2, 'bottom', 'Navy', 'jean', style='casual')])
        self.assertGreaterEqual(r['score'], 85)
        self.assertEqual(r['label'], 'Excellent match')
        self.assertEqual([f['key'] for f in r['factors']], ['colour', 'type', 'style', 'complete'])
        self.assertIn('denim', r['summary'].lower())

    def test_clashing_colours_score_lower_than_matching_ones(self):
        good = rate_outfit([item(1, 'top', 'White'), item(2, 'bottom', 'Black', 'trouser')])
        clash = rate_outfit([item(1, 'top', 'Orange'), item(2, 'bottom', 'Purple', 'trouser')])
        self.assertLess(clash['factors'][0]['score'], good['factors'][0]['score'])
        self.assertLess(clash['score'], good['score'])
        self.assertEqual(clash['label'], 'Fair match')   # a clash is never rated good, however well the rest fits

    def test_garments_that_are_not_worn_together_are_capped(self):
        for pieces in [[item(1, 'bottom', 'White', 'jean'), item(2, 'bottom', 'Black', 'skirt')],
                       [item(1, 'saree', 'Red'), item(2, 'top', 'Gold')],
                       [item(1, 'dress', 'Black'), item(2, 'bottom', 'Black', 'jean')]]:
            r = rate_outfit(pieces)
            self.assertLessEqual(r['score'], 35, [p.category for p in pieces])
            self.assertEqual(r['label'], 'Poor match')

    def test_mixed_styles_and_two_prints_lower_the_style_score(self):
        same = rate_outfit([item(1, 'shirt', 'White', style='smart'), item(2, 'pants', 'Navy', 'trouser', style='smart')])
        mixed = rate_outfit([item(1, 'shirt', 'White', style='sporty'), item(2, 'pants', 'Navy', 'trouser', style='smart')])
        prints = rate_outfit([item(1, 'top', 'White', style='casual', pattern='printed'),
                              item(2, 'bottom', 'Navy', 'skirt', style='casual', pattern='printed')])
        self.assertEqual(same['factors'][2]['score'], 100)
        self.assertLess(mixed['factors'][2]['score'], 50)
        self.assertLess(prints['factors'][2]['score'], 90)
        self.assertIn('print', prints['factors'][2]['note'])

    def test_an_incomplete_outfit_says_what_is_missing(self):
        r = rate_outfit([item(1, 'blazer', 'Navy'), item(2, 'pants', 'Gray', 'trouser')])
        self.assertLess(r['factors'][3]['score'], 100)
        self.assertIn('shirt', r['tip'])

    def test_a_kurti_goes_with_leggings_not_shorts(self):
        leggings = rate_outfit([item(1, 'kurti', 'Teal'), item(2, 'bottom', 'White', 'legging')])
        shorts = rate_outfit([item(1, 'kurti', 'Teal'), item(2, 'bottom', 'White', 'shorts')])
        self.assertGreater(leggings['factors'][1]['score'], shorts['factors'][1]['score'])

    def test_the_rating_is_the_same_every_time(self):
        pieces = [item(1, 'top', 'Pink'), item(2, 'bottom', 'Gray', 'trouser')]
        self.assertEqual(rate_outfit(pieces), rate_outfit(list(reversed(pieces))))

    def test_suggestions_use_the_rating_and_skip_odd_pairs(self):
        top = item(1, 'kurti', 'White')
        leggings = item(2, 'bottom', 'Black', 'legging')
        shorts = item(3, 'bottom', 'Black', 'shorts')
        pairs, _ = suggest_outfits([top, leggings, shorts], 'female')
        self.assertEqual([o['key'] for o in pairs], ['1-2'])
        self.assertEqual(pairs[0]['score'], rate_outfit([top, leggings])['score'])


class MixAndMatchPageTests(AppTestCase):
    def test_the_rating_panel_follows_the_picks(self):
        top = self.cloth('top', 'White', style='casual')
        jeans = self.cloth('bottom', 'Blue', 'jean', style='casual')
        page = self.client.get(reverse('match_rating') + f'?items={top.id},{jeans.id}')
        self.assertContains(page, 'out of 100')
        self.assertContains(page, 'Colour harmony')
        self.assertContains(page, 'Garment types')
        self.assertContains(page, f'value="{reverse("match_checker")}?items={top.id},{jeans.id}"')   # Save Outfit returns here
        one = self.client.get(reverse('match_rating') + f'?items={top.id}')
        self.assertContains(one, 'Pick one more piece')

    def test_no_save_or_try_on_for_garments_that_are_not_worn_together(self):
        saree = self.cloth('saree', 'Red')
        top = self.cloth('top', 'Gold')
        page = self.client.get(reverse('match_rating') + f'?items={saree.id},{top.id}')
        self.assertContains(page, 'Poor match')
        self.assertNotContains(page, 'Save Outfit')
        self.assertNotContains(page, 'Try this on')

    def test_someone_elses_items_are_never_rated(self):
        mine = self.cloth('top', 'White')
        other = User.objects.create_user('bea', password='a-long-test-pass-3')
        theirs = self.cloth('bottom', 'Black', 'jean', user=other)
        page = self.client.get(reverse('match_rating') + f'?items={mine.id},{theirs.id}')
        self.assertContains(page, 'Pick one more piece')

    def test_the_suggestions_page_has_no_search_or_occasion_buttons(self):
        self.cloth('top', 'White')
        self.cloth('bottom', 'Black', 'jean')
        page = self.client.get(reverse('outfit_suggestions'))
        self.assertNotContains(page, 'name="q"')
        self.assertNotContains(page, '?occasion=')
        self.assertNotContains(page, 'Date Night')
        self.assertContains(page, 'Your Suggested Outfits')
        self.assertContains(page, '/100')


# ---------------------------------------------------------------- admin panel

class AdminPanelTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_user('boss', password='a-long-admin-pass-9', is_staff=True)

    def test_admin_login_is_its_own_page_and_lets_only_staff_in(self):
        self.client.logout()
        page = self.client.get(reverse('admin_login'))
        self.assertContains(page, 'Admin Login')
        page = self.client.post(reverse('admin_login'), {'username': 'ana', 'password': 'a-long-test-pass-1'})
        self.assertContains(page, 'Please enter a correct username and password')   # a normal user is refused
        self.assertNotIn('_auth_user_id', self.client.session)
        page = self.client.post(reverse('admin_login'), {'username': 'boss', 'password': 'a-long-admin-pass-9'})
        self.assertRedirects(page, reverse('admin_dashboard'))

    def test_normal_users_and_visitors_cannot_open_any_admin_page(self):
        member = self.user.id
        urls = [reverse('admin_dashboard'), reverse('admin_user_detail', args=[member])]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.client.post(reverse('admin_delete_user', args=[member])).status_code, 403)
        self.assertTrue(User.objects.filter(id=member).exists())
        self.client.logout()
        for url in urls:
            self.assertRedirects(self.client.get(url), f"{reverse('admin_login')}?next={url}")

    def test_dashboard_lists_users_and_activity_without_pictures_or_passwords(self):
        self.cloth('top', 'White')
        ActivityLog.record(self.user, ActivityLog.TRYON, 'White top')
        self.give_avatar()
        self.client.force_login(self.admin)
        page = self.client.get(reverse('admin_dashboard'))
        self.assertContains(page, 'ana')
        self.assertNotContains(page, 'Recent activity')
        self.assertNotContains(page, 'used virtual try-on')   # no activity log on the dashboard
        row = page.context['users'].get(id=self.user.id)
        self.assertEqual((row.items, row.tryons), (1, 1))
        html = page.content.decode()
        self.assertNotIn('pbkdf2', html)
        self.assertNotIn('/private/', html)
        self.assertNotIn('/photo/', html)
        detail = self.client.get(reverse('admin_user_detail', args=[self.user.id]))
        self.assertContains(detail, 'Passwords are stored encrypted')
        self.assertContains(detail, 'Clothing items')   # the usage counts stay
        self.assertNotContains(detail, 'White top')        # but not what the user did
        self.assertNotContains(detail, 'uploaded a clothing item')
        self.assertNotIn('/private/', detail.content.decode())

    def test_delete_asks_first_then_removes_the_user_and_their_data(self):
        top = self.cloth('top')
        avatar = self.give_avatar()
        SavedLook.objects.create(user=self.user, label='Look')
        self.client.force_login(self.admin)
        page = self.client.get(reverse('admin_dashboard'))
        self.assertContains(page, f'data-confirm="{reverse("admin_delete_user", args=[self.user.id])}"')
        self.assertContains(page, 'Are you sure you want to delete ana?')
        self.assertTrue(User.objects.filter(id=self.user.id).exists())   # showing the page deletes nothing
        self.assertEqual(self.client.get(reverse('admin_delete_user', args=[self.user.id])).status_code, 405)
        page = self.client.post(reverse('admin_delete_user', args=[self.user.id]), follow=True)
        self.assertContains(page, 'ana and all of their data were deleted')
        self.assertFalse(User.objects.filter(id=self.user.id).exists())
        self.assertFalse(Cloth.objects.filter(id=top.id).exists())
        self.assertFalse(PrivateImage.objects.filter(id=avatar.id).exists())
        self.assertFalse(SavedLook.objects.filter(user_id=self.user.id).exists())
        self.assertFalse(ActivityLog.objects.filter(user_id=self.user.id).exists())

    def test_user_page_has_a_back_button_to_the_user_list(self):
        self.client.force_login(self.admin)
        detail = self.client.get(reverse('admin_user_detail', args=[self.user.id]))
        self.assertContains(detail, f'<a href="{reverse("admin_dashboard")}" class="btn btn-outline btn-back">')
        self.assertContains(detail, 'Back to users')
        page = self.client.get(detail.context['back_url'])
        self.assertEqual(page.status_code, 200)
        self.assertEqual(int(self.client.session['_auth_user_id']), self.admin.id)   # still signed in

    def test_back_returns_to_the_user_list_with_the_same_search(self):
        User.objects.create_user('ben', password='a-long-test-pass-2')
        self.client.force_login(self.admin)
        page = self.client.get(reverse('admin_dashboard'), {'q': 'ana'})
        link = f'{reverse("admin_user_detail", args=[self.user.id])}?next=%2Fadmin-panel%2F%3Fq%3Dana'
        self.assertContains(page, f'href="{link}"')
        detail = self.client.get(link)
        self.assertEqual(detail.context['back_url'], '/admin-panel/?q=ana')
        back = self.client.get(detail.context['back_url'])
        self.assertEqual(back.context['query'], 'ana')
        self.assertEqual([u.username for u in back.context['users']], ['ana'])   # still filtered
        plain = self.client.get(reverse('admin_dashboard'))                        # no search, plain links
        self.assertContains(plain, f'href="{reverse("admin_user_detail", args=[self.user.id])}"')

    def test_back_only_goes_to_admin_pages_that_open_without_errors(self):
        other = User.objects.create_user('ben', password='a-long-test-pass-2')
        self.client.force_login(self.admin)
        here = reverse('admin_user_detail', args=[self.user.id])
        unsafe = ['https://evil.example/', '//evil.example/admin-panel/', 'javascript:alert(1)', '/my-wardrobe/',
                  reverse('admin_delete_user', args=[other.id]), reverse('admin_logout'), '/admin-panel/no-page/',
                  here, f'{here}?next=/admin-panel/', '/admin-panel/users/99999/delete/']
        for target in unsafe:
            detail = self.client.get(here, {'next': target})
            self.assertEqual(detail.context['back_url'], reverse('admin_dashboard'), target)
        other_page = reverse('admin_user_detail', args=[other.id])
        detail = self.client.get(here, {'next': other_page})
        self.assertEqual((detail.context['back_url'], detail.context['back_label']), (other_page, 'Back'))
        self.assertEqual(self.client.get(other_page).status_code, 200)

    def test_a_deleted_user_page_goes_back_to_the_list_instead_of_an_error(self):
        self.client.force_login(self.admin)
        page = reverse('admin_user_detail', args=[self.user.id])
        self.client.post(reverse('admin_delete_user', args=[self.user.id]))
        gone = self.client.get(page, follow=True)            # e.g. the browser's Back button after the delete
        self.assertRedirects(gone, reverse('admin_dashboard'))
        self.assertContains(gone, 'That user no longer exists.')
        gone = self.client.get(page, {'next': '/admin-panel/?q=an'})
        self.assertRedirects(gone, '/admin-panel/?q=an')

    def test_admin_pages_are_not_cached_and_signing_in_again_returns_to_the_same_page(self):
        self.client.force_login(self.admin)
        for url in [reverse('admin_dashboard'), reverse('admin_user_detail', args=[self.user.id])]:
            self.assertIn('no-store', self.client.get(url)['Cache-Control'], url)
        self.client.post(reverse('admin_logout'))
        page = f'{reverse("admin_user_detail", args=[self.user.id])}?next=%2Fadmin-panel%2F%3Fq%3Dana'
        sign_in = self.client.get(page)
        self.assertEqual(sign_in.status_code, 302)
        self.assertTrue(sign_in['Location'].startswith(reverse('admin_login')))
        form = self.client.get(sign_in['Location'])
        self.assertEqual(form.context['next'], page)
        signed_in = self.client.post(reverse('admin_login'), {'username': 'boss', 'password': 'a-long-admin-pass-9',
                                                              'next': page})
        self.assertRedirects(signed_in, page)
        self.assertEqual(self.client.get(page).context['back_url'], '/admin-panel/?q=ana')
        self.client.post(reverse('admin_logout'))
        for bad in [reverse('admin_logout'), reverse('admin_delete_user', args=[self.user.id]), 'https://evil.example/']:
            signed_in = self.client.post(reverse('admin_login'), {'username': 'boss', 'password': 'a-long-admin-pass-9',
                                                                  'next': bad})
            self.assertRedirects(signed_in, reverse('admin_dashboard'), msg_prefix=bad)
            self.client.post(reverse('admin_logout'))

    def test_admins_cannot_be_deleted_from_the_panel(self):
        other_admin = User.objects.create_user('chief', password='a-long-admin-pass-8', is_staff=True)
        self.client.force_login(self.admin)
        for target in [self.admin, other_admin]:
            self.client.post(reverse('admin_delete_user', args=[target.id]))
            self.assertTrue(User.objects.filter(id=target.id).exists())


# ---------------------------------------------------------------- moving her existing pictures into the database

@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class PrivatePictureMigrationTests(TransactionTestCase):
    before = [('wardrobe', '0009_private_images_quota_outfits')]
    after = [('wardrobe', '0011_remove_media_image_fields')]

    def test_existing_pictures_move_into_the_database_and_the_files_go(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        old = executor.loader.project_state(self.before).apps
        for folder, name in [('avatars', 'avatar_1.png'), ('face_uploads', 'me.jpg'), ('saved_looks', 'look_1.png')]:
            os.makedirs(os.path.join(TEMP_MEDIA, folder), exist_ok=True)
            with open(os.path.join(TEMP_MEDIA, folder, name), 'wb') as f:
                f.write(png_bytes())
        user = old.get_model('auth', 'User').objects.create(username='old-user')
        old.get_model('wardrobe', 'Profile').objects.create(user_id=user.id, gender='female',
                                                            avatar_image='avatars/avatar_1.png',
                                                            face_image='face_uploads/me.jpg')
        old.get_model('wardrobe', 'SavedLook').objects.create(user_id=user.id, image='saved_looks/look_1.png', label='Look')

        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        new = executor.loader.project_state(self.after).apps
        profile = new.get_model('wardrobe', 'Profile').objects.get(user_id=user.id)
        self.assertEqual(new.get_model('wardrobe', 'PrivateImage').objects.get(id=profile.avatar_id).kind, 'avatar')
        self.assertIsNotNone(profile.face_photo_id)
        self.assertIsNotNone(new.get_model('wardrobe', 'SavedLook').objects.get(user_id=user.id).picture_id)
        self.assertFalse(os.path.exists(os.path.join(TEMP_MEDIA, 'avatars')))
        self.assertFalse(os.path.exists(os.path.join(TEMP_MEDIA, 'face_uploads')))

    def tearDown(self):
        # put the test database back on the newest migrations for the tests that run after this one
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class ClothPhotoMigrationTests(TransactionTestCase):
    before = [('wardrobe', '0011_remove_media_image_fields')]
    after = [('wardrobe', '0013_remove_cloth_image_description')]

    def test_wardrobe_photos_move_into_the_cloth_table_and_the_files_go(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        old = executor.loader.project_state(self.before).apps
        os.makedirs(os.path.join(TEMP_MEDIA, 'clothes'), exist_ok=True)
        data = png_bytes('teal')
        with open(os.path.join(TEMP_MEDIA, 'clothes', 'kurti.png'), 'wb') as f:
            f.write(data)
        user = old.get_model('auth', 'User').objects.create(username='old-user', date_joined=timezone.now())
        old.get_model('wardrobe', 'Cloth').objects.create(user_id=user.id, image='clothes/kurti.png',
                                                          category='kurti', color='Teal')

        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        new = executor.loader.project_state(self.after).apps
        cloth = new.get_model('wardrobe', 'Cloth').objects.get(user_id=user.id)
        self.assertEqual((bytes(cloth.image_data), cloth.content_type), (data, 'image/png'))
        self.assertFalse(os.path.exists(os.path.join(TEMP_MEDIA, 'clothes')))
        actions = set(new.get_model('wardrobe', 'ActivityLog').objects.values_list('action', flat=True))
        self.assertEqual(actions, {'signup', 'upload'})

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()
