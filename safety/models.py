from datetime import timedelta
import secrets

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone


INVITE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'


def generate_invite_code(length: int = 8) -> str:
    """Generate a readable uppercase invite code for connecting family and friends."""
    return ''.join(secrets.choice(INVITE_ALPHABET) for _ in range(length))


def share_duration() -> timedelta:
    """Return the configured live-sharing window (default 24 hours)."""
    hours = getattr(settings, 'LIVE_SHARE_DURATION_HOURS', 24)
    return timedelta(hours=hours)


class UserProfile(models.Model):
    """Safety settings and contact details for a user."""

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    display_name = models.CharField(max_length=80, blank=True)
    phone_number = models.CharField(max_length=30, blank=True)
    emergency_note = models.TextField(
        blank=True,
        help_text='Medical notes, allergies, or emergency instructions shown to connected friends.',
    )
    auto_share_on_open = models.BooleanField(
        default=True,
        help_text='Automatically start a 24-hour live location share when opening the app.',
    )
    invite_code = models.CharField(max_length=16, unique=True, default=generate_invite_code)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f'Profile({self.friendly_name})'

    @property
    def friendly_name(self) -> str:
        if self.display_name.strip():
            return self.display_name.strip()
        full_name = self.user.get_full_name().strip()
        return full_name or self.user.username

    def regenerate_invite_code(self) -> str:
        code = generate_invite_code()
        while UserProfile.objects.filter(invite_code=code).exists():
            code = generate_invite_code()
        self.invite_code = code
        self.save(update_fields=['invite_code'])
        return code


@receiver(post_save, sender=User)
def ensure_user_profile(sender, instance: User, created: bool, **kwargs) -> None:
    """Create a UserProfile automatically whenever a new User is created."""
    if created:
        UserProfile.objects.create(user=instance)


class FriendConnection(models.Model):
    """Trusted connection between two users who can view each other's 24h emergency shares."""

    STATUS_PENDING = 'pending'
    STATUS_ACCEPTED = 'accepted'
    STATUS_DECLINED = 'declined'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_ACCEPTED, 'Accepted'),
        (STATUS_DECLINED, 'Declined'),
    ]

    requester = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='sent_connections',
    )
    recipient = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='received_connections',
    )
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING)
    relationship_label = models.CharField(max_length=40, blank=True, default='Trusted Contact')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['requester', 'recipient'],
                name='unique_friend_request',
            ),
        ]
        ordering = ['-updated_at']

    def clean(self) -> None:
        if self.requester_id and self.requester_id == self.recipient_id:
            raise ValidationError('You cannot add yourself as a connected friend.')

    def __str__(self) -> str:
        return f'{self.requester.username} -> {self.recipient.username} ({self.status})'

    def other_user(self, current_user: User) -> User:
        return self.recipient if self.requester_id == current_user.id else self.requester

    @classmethod
    def connection_between(cls, user_a: User, user_b: User):
        return cls.objects.filter(
            Q(requester=user_a, recipient=user_b) | Q(requester=user_b, recipient=user_a)
        ).first()

    @classmethod
    def are_connected(cls, user_a: User, user_b: User) -> bool:
        if not user_a or not user_b or not user_a.is_authenticated or not user_b.is_authenticated:
            return False
        if user_a.id == user_b.id:
            return True
        return cls.objects.filter(
            status=cls.STATUS_ACCEPTED,
        ).filter(
            Q(requester=user_a, recipient=user_b) | Q(requester=user_b, recipient=user_a)
        ).exists()

    @classmethod
    def connected_user_ids(cls, user: User) -> list[int]:
        if not user or not user.is_authenticated:
            return []
        pairs = cls.objects.filter(
            status=cls.STATUS_ACCEPTED,
        ).filter(
            Q(requester=user) | Q(recipient=user)
        ).values_list('requester_id', 'recipient_id')
        ids = []
        for req_id, rec_id in pairs:
            ids.append(rec_id if req_id == user.id else req_id)
        return ids

    @classmethod
    def connected_users(cls, user: User):
        return User.objects.filter(id__in=cls.connected_user_ids(user)).select_related('profile')


class LocationShareSession(models.Model):
    """A 24-hour live location sharing window triggered when a user needs help."""

    TRIGGER_AUTO_OPEN = 'auto_open'
    TRIGGER_MANUAL_SOS = 'manual_sos'
    TRIGGER_CHOICES = [
        (TRIGGER_AUTO_OPEN, 'Auto-shared on App Open'),
        (TRIGGER_MANUAL_SOS, 'Manual SOS Trigger'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='share_sessions')
    started_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    trigger_mode = models.CharField(
        max_length=20,
        choices=TRIGGER_CHOICES,
        default=TRIGGER_AUTO_OPEN,
    )
    status_message = models.CharField(max_length=240, blank=True)

    class Meta:
        ordering = ['-started_at']
        indexes = [
            models.Index(fields=['user', 'is_active', 'expires_at']),
        ]

    def save(self, *args, **kwargs) -> None:
        if not self.started_at:
            self.started_at = timezone.now()
        if not self.expires_at:
            self.expires_at = self.started_at + share_duration()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        state = 'Active' if self.is_currently_active() else 'Ended'
        return f'{self.user.username} share ({state})'

    def is_currently_active(self, now=None) -> bool:
        now = now or timezone.now()
        return self.is_active and self.ended_at is None and self.expires_at > now

    def remaining_seconds(self, now=None) -> int:
        now = now or timezone.now()
        if not self.is_currently_active(now):
            return 0
        return max(0, int((self.expires_at - now).total_seconds()))

    def extend_24_hours(self, now=None) -> None:
        now = now or timezone.now()
        self.expires_at = now + share_duration()
        self.ended_at = None
        self.is_active = True
        self.save(update_fields=['expires_at', 'ended_at', 'is_active'])

    def stop(self, now=None) -> None:
        now = now or timezone.now()
        if self.is_active or self.ended_at is None:
            self.is_active = False
            self.ended_at = now
            self.save(update_fields=['is_active', 'ended_at'])

    @classmethod
    def expire_stale_sessions(cls, user: User | None = None, now=None) -> int:
        now = now or timezone.now()
        qs = cls.objects.filter(is_active=True, expires_at__lte=now)
        if user is not None:
            qs = qs.filter(user=user)
        return qs.update(is_active=False, ended_at=now)

    @classmethod
    def active_for_user(cls, user: User, now=None):
        now = now or timezone.now()
        cls.expire_stale_sessions(user=user, now=now)
        return (
            cls.objects.filter(
                user=user,
                is_active=True,
                ended_at__isnull=True,
                expires_at__gt=now,
            )
            .order_by('-started_at')
            .first()
        )

    @classmethod
    def active_for_users(cls, user_ids: list[int], now=None):
        now = now or timezone.now()
        if not user_ids:
            return cls.objects.none()
        return (
            cls.objects.filter(
                user_id__in=user_ids,
                is_active=True,
                ended_at__isnull=True,
                expires_at__gt=now,
            )
            .select_related('user', 'user__profile')
            .order_by('-started_at')
        )

    @classmethod
    def start_or_get_active(
        cls,
        user: User,
        trigger_mode: str = TRIGGER_AUTO_OPEN,
        status_message: str = '',
        now=None,
    ):
        """Return active 24h session or create one and notify connected friends."""
        now = now or timezone.now()
        existing = cls.active_for_user(user, now=now)
        if existing is not None:
            if status_message and status_message != existing.status_message:
                existing.status_message = status_message[:240]
                existing.save(update_fields=['status_message'])
            return existing, False

        session = cls.objects.create(
            user=user,
            started_at=now,
            expires_at=now + share_duration(),
            is_active=True,
            trigger_mode=trigger_mode,
            status_message=status_message[:240],
        )
        SafetyAlert.notify_connected_friends(session)
        return session, True


class LocationPoint(models.Model):
    """Single GPS coordinate update within a 24-hour sharing session."""

    session = models.ForeignKey(
        LocationShareSession,
        on_delete=models.CASCADE,
        related_name='points',
    )
    latitude = models.FloatField()
    longitude = models.FloatField()
    accuracy = models.FloatField(null=True, blank=True)
    speed = models.FloatField(null=True, blank=True)
    heading = models.FloatField(null=True, blank=True)
    battery_level = models.PositiveSmallIntegerField(null=True, blank=True)
    recorded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-recorded_at']
        indexes = [
            models.Index(fields=['session', '-recorded_at']),
        ]

    def __str__(self) -> str:
        return f'({self.latitude:.5f}, {self.longitude:.5f}) @ {self.recorded_at:%H:%M:%S}'


class SafetyAlert(models.Model):
    """In-app emergency alert delivered to connected friends when a share begins."""

    recipient = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='received_alerts',
    )
    sender = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='sent_alerts',
    )
    session = models.ForeignKey(
        LocationShareSession,
        on_delete=models.CASCADE,
        related_name='alerts',
    )
    message = models.CharField(max_length=255)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self) -> str:
        return f'Alert to {self.recipient.username} from {self.sender.username}'

    @classmethod
    def notify_connected_friends(cls, session: LocationShareSession) -> list['SafetyAlert']:
        friend_ids = FriendConnection.connected_user_ids(session.user)
        if not friend_ids:
            return []
        profile = getattr(session.user, 'profile', None)
        sender_name = profile.friendly_name if profile else session.user.username
        msg = f'{sender_name} started sharing their live location for 24 hours.'
        if session.status_message:
            msg = f'{sender_name}: "{session.status_message}" (Live for 24h)'
        alerts = [
            cls(
                recipient_id=fid,
                sender=session.user,
                session=session,
                message=msg[:255],
            )
            for fid in friend_ids
        ]
        return cls.objects.bulk_create(alerts)
