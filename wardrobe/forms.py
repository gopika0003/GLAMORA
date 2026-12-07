
import re

from django import forms
from django.contrib.auth.forms import UserCreationForm, AuthenticationForm
from django.contrib.auth.models import User
from .models import Profile

MAX_CLOTH_PHOTO = 5 * 1024 * 1024


class RegisterForm(UserCreationForm):
    username = forms.CharField(
        required=True,
        min_length=2,
        max_length=50,
        widget=forms.TextInput(attrs={
            'placeholder': 'Enter your name',
            'autocomplete': 'name',
        }),
        error_messages={
            'required': 'Name is required.',
            'min_length': 'Name must contain at least 2 characters.',
            'max_length': 'Name cannot exceed 50 characters.',
        }
    )

    email = forms.EmailField(
        required=True,
        widget=forms.EmailInput(attrs={
            'placeholder': 'example@gmail.com',
            'autocomplete': 'email',
        }),
        error_messages={
            'required': 'Email address is required.',
            'invalid': 'Enter a valid email address.',
        }
    )

    gender = forms.ChoiceField(
        choices=[('', 'Select your gender')] + Profile.GENDER_CHOICES,
        required=True,
        error_messages={
            'required': 'Please select your gender.',
            'invalid_choice': 'Please select a valid gender.',
        }
    )

    class Meta:
        model = User
        fields = ['username', 'email', 'password1', 'password2']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        placeholders = {
            'username': 'Enter your name',
            'email': 'example@gmail.com',
            'password1': 'Password (minimum 8 characters)',
            'password2': 'Confirm password',
        }

        autocomplete = {
            'username': 'name',
            'email': 'email',
            'password1': 'new-password',
            'password2': 'new-password',
        }

        for name, field in self.fields.items():
            field.widget.attrs.update({
                'class': 'form-input',
                'placeholder': placeholders.get(name, ''),
            })

            if name in autocomplete:
                field.widget.attrs['autocomplete'] = autocomplete[name]

            field.help_text = ''

        # Password length validation in the browser
        self.fields['password1'].widget.attrs['minlength'] = '8'
        self.fields['password1'].widget.attrs['autocomplete'] = 'new-password'

    def clean_username(self):
        username = self.cleaned_data['username'].strip()

        # Allow only English letters and spaces
        if not re.fullmatch(r'[A-Za-z ]{2,50}', username):
            raise forms.ValidationError(
                'Name must contain only letters and spaces. '
                'Numbers and special characters are not allowed.'
            )

        return username

    def clean_email(self):
        email = self.cleaned_data['email'].strip()

        # Require a Gmail address with a valid basic structure
        gmail_pattern = (
            r'[A-Za-z0-9](?:[A-Za-z0-9._+-]*[A-Za-z0-9])?@gmail\.com'
        )

        if not re.fullmatch(gmail_pattern, email, re.IGNORECASE):
            raise forms.ValidationError(
                'Enter a valid Gmail address, such as example@gmail.com.'
            )

        # Reject consecutive dots in the local part
        local_part = email.rsplit('@', 1)[0]
        if '..' in local_part:
            raise forms.ValidationError(
                'Email address cannot contain consecutive dots.'
            )

        # Prevent duplicate email registration
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(
                'This email address is already registered.'
            )

        return email

    def clean_password1(self):
        password = self.cleaned_data.get('password1', '')

        if len(password) < 8:
            raise forms.ValidationError(
                'Password must contain at least 8 characters.'
            )

        return password


class LoginForm(AuthenticationForm):
    remember_me = forms.BooleanField(
        required=False,
        initial=True,
        label='Remember me'
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['username'].widget.attrs.update({
            'class': 'form-input',
            'placeholder': 'Username',
            'autocomplete': 'username',
        })

        self.fields['password'].widget.attrs.update({
            'class': 'form-input',
            'placeholder': 'Password',
            'autocomplete': 'current-password',
        })


class ClothForm(forms.Form):
    """Just the photo: the AI reads the category, colour, style and pattern itself."""

    FORMATS = {
        'JPEG': 'image/jpeg',
        'PNG': 'image/png',
        'WEBP': 'image/webp',
    }

    image = forms.ImageField(
        error_messages={
            'required': 'Please choose a photo of one clothing item.'
        }
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['image'].widget.attrs.update({
            'class': 'form-file',
            'accept': 'image/png,image/jpeg,image/webp',
        })

    def clean_image(self):
        image = self.cleaned_data['image']

        if image.size > MAX_CLOTH_PHOTO:
            raise forms.ValidationError(
                'This photo is larger than 5 MB. '
                'Please choose a smaller one.'
            )

        content_type = self.FORMATS.get(
            getattr(image.image, 'format', '')
        )

        if not content_type:
            raise forms.ValidationError(
                'Please upload a JPG, PNG or WEBP photo.'
            )

        image.content_type = content_type
        return image


class AdminLoginForm(AuthenticationForm):
    """Only staff accounts can use the admin sign-in."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('auto_id', 'admin_%s')
        super().__init__(*args, **kwargs)

        self.fields['username'].widget.attrs.update({
            'class': 'form-input',
            'placeholder': 'Admin username',
            'autocomplete': 'username',
        })

        self.fields['password'].widget.attrs.update({
            'class': 'form-input',
            'placeholder': 'Password',
            'autocomplete': 'current-password',
        })

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)

        if not user.is_staff:
            raise self.get_invalid_login_error()
