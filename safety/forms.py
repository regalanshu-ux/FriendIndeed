from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User

from .models import UserProfile


class RegisterForm(UserCreationForm):
    """Registration form with optional display name, phone, and invite code."""

    email = forms.EmailField(required=False)
    display_name = forms.CharField(
        max_length=80,
        required=False,
        label='Your Name',
        help_text='Shown to your connected friends and family.',
    )
    phone_number = forms.CharField(
        max_length=30,
        required=False,
        label='Phone Number (optional)',
    )
    invite_code = forms.CharField(
        max_length=16,
        required=False,
        label='Family / Friend Invite Code (optional)',
        help_text='If someone shared an invite code with you, enter it to connect immediately.',
    )

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ('username', 'email', 'display_name', 'phone_number', 'invite_code')

    def clean_invite_code(self) -> str:
        code = self.cleaned_data.get('invite_code', '').strip().upper()
        if code and not UserProfile.objects.filter(invite_code=code).exists():
            raise forms.ValidationError('No user found with that invite code.')
        return code


class ProfileForm(forms.ModelForm):
    """Form for editing safety profile and auto-share preferences."""

    class Meta:
        model = UserProfile
        fields = ('display_name', 'phone_number', 'emergency_note', 'auto_share_on_open')
        widgets = {
            'emergency_note': forms.Textarea(
                attrs={
                    'rows': 3,
                    'placeholder': 'Blood type, allergies, emergency contact, or instructions...',
                }
            ),
        }


class FriendRequestForm(forms.Form):
    """Send a connection request by username or email."""

    identifier = forms.CharField(
        max_length=150,
        label='Username or Email',
        widget=forms.TextInput(attrs={'placeholder': 'e.g. alex or alex@example.com'}),
    )
    relationship_label = forms.CharField(
        max_length=40,
        required=False,
        initial='Family & Friends',
        label='Label',
        widget=forms.TextInput(attrs={'placeholder': 'Mom, Sibling, Best Friend...'}),
    )


class InviteCodeConnectForm(forms.Form):
    """Connect instantly with someone using their personal invite code."""

    invite_code = forms.CharField(
        max_length=16,
        label='Invite Code',
        widget=forms.TextInput(attrs={'placeholder': 'Enter 8-character code'}),
    )
    relationship_label = forms.CharField(
        max_length=40,
        required=False,
        initial='Trusted Contact',
        label='Label',
    )

    def clean_invite_code(self) -> str:
        return self.cleaned_data['invite_code'].strip().upper()
