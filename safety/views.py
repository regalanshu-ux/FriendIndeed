import json

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .forms import (
    FriendRequestForm,
    InviteCodeConnectForm,
    ProfileForm,
    RegisterForm,
)
from .models import (
    FriendConnection,
    LocationPoint,
    LocationShareSession,
    SafetyAlert,
    UserProfile,
)


def _get_profile(user: User) -> UserProfile:
    profile, _ = UserProfile.objects.get_or_create(user=user)
    return profile


def _connect_via_invite_code(user: User, code: str, label: str = 'Trusted Contact'):
    """Connect `user` immediately with the owner of `code`. Returns (target_user, status_msg, ok)."""
    target_profile = UserProfile.objects.select_related('user').filter(invite_code=code).first()
    if not target_profile:
        return None, 'Invalid invite code.', False
    target = target_profile.user
    if target.id == user.id:
        return None, 'You cannot connect with your own invite code.', False

    existing = FriendConnection.connection_between(user, target)
    clean_label = (label or 'Trusted Contact').strip()[:40] or 'Trusted Contact'
    if existing:
        if existing.status == FriendConnection.STATUS_ACCEPTED:
            return target, f'You are already connected with {target_profile.friendly_name}.', True
        existing.status = FriendConnection.STATUS_ACCEPTED
        existing.relationship_label = clean_label
        existing.save(update_fields=['status', 'relationship_label', 'updated_at'])
        return target, f'Connected with {target_profile.friendly_name}!', True

    FriendConnection.objects.create(
        requester=user,
        recipient=target,
        status=FriendConnection.STATUS_ACCEPTED,
        relationship_label=clean_label,
    )
    return target, f'Connected with {target_profile.friendly_name}!', True


def _parse_payload(request) -> dict:
    if request.content_type and 'application/json' in request.content_type:
        try:
            data = json.loads(request.body.decode('utf-8') or '{}')
            return data if isinstance(data, dict) else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}
    return request.POST.dict()


def _parse_float(value):
    if value is None or value == '':
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _serialize_point(point: LocationPoint) -> dict:
    return {
        'latitude': point.latitude,
        'longitude': point.longitude,
        'accuracy': point.accuracy,
        'speed': point.speed,
        'heading': point.heading,
        'battery_level': point.battery_level,
        'recorded_at': point.recorded_at.isoformat(),
    }


def _serialize_session(session: LocationShareSession, trail_limit: int = 50) -> dict:
    now = timezone.now()
    profile = _get_profile(session.user)
    points_qs = session.points.order_by('-recorded_at')[:trail_limit]
    points = list(points_qs)
    latest = _serialize_point(points[0]) if points else None
    trail = [[p.latitude, p.longitude] for p in reversed(points)]
    return {
        'session_id': session.id,
        'user_id': session.user_id,
        'username': session.user.username,
        'display_name': profile.friendly_name,
        'phone_number': profile.phone_number,
        'emergency_note': profile.emergency_note,
        'trigger_mode': session.trigger_mode,
        'status_message': session.status_message,
        'started_at': session.started_at.isoformat(),
        'expires_at': session.expires_at.isoformat(),
        'remaining_seconds': session.remaining_seconds(now),
        'is_active': session.is_currently_active(now),
        'latest_point': latest,
        'trail': trail,
    }


def landing(request):
    if request.user.is_authenticated:
        return redirect('safety:dashboard')
    return render(request, 'safety/landing.html')


def register(request):
    if request.user.is_authenticated:
        return redirect('safety:dashboard')

    initial = {}
    invite = request.GET.get('invite', '').strip().upper()
    if invite:
        initial['invite_code'] = invite

    if request.method == 'POST':
        form = RegisterForm(request.POST)
        if form.is_valid():
            user = form.save(commit=False)
            user.email = form.cleaned_data.get('email', '').strip()
            user.save()

            profile = _get_profile(user)
            profile.display_name = form.cleaned_data.get('display_name', '').strip()
            profile.phone_number = form.cleaned_data.get('phone_number', '').strip()
            profile.save(update_fields=['display_name', 'phone_number'])

            code = form.cleaned_data.get('invite_code', '').strip().upper()
            if code:
                _, msg, ok = _connect_via_invite_code(user, code)
                if ok:
                    messages.success(request, msg)

            login(request, user)
            messages.success(
                request,
                'Welcome to FriendIndeed! Auto-share on open is enabled so your circle can reach you in an emergency.',
            )
            return redirect('safety:dashboard')
    else:
        form = RegisterForm(initial=initial)

    return render(request, 'safety/register.html', {'form': form})


@login_required
def dashboard(request):
    profile = _get_profile(request.user)
    now = timezone.now()
    LocationShareSession.expire_stale_sessions(now=now)

    view_only = request.GET.get('view_only') == '1'
    just_started = False
    active_session = LocationShareSession.active_for_user(request.user, now=now)

    if active_session is None and profile.auto_share_on_open and not view_only:
        active_session, just_started = LocationShareSession.start_or_get_active(
            request.user,
            trigger_mode=LocationShareSession.TRIGGER_AUTO_OPEN,
            now=now,
        )

    return _render_dashboard(
        request,
        profile=profile,
        active_session=active_session,
        just_started=just_started,
        sos_mode=False,
    )


@login_required
def sos_instant(request):
    """Quick-open SOS URL that immediately starts or resumes a 24-hour live share."""
    profile = _get_profile(request.user)
    now = timezone.now()
    LocationShareSession.expire_stale_sessions(now=now)

    active_session, just_started = LocationShareSession.start_or_get_active(
        request.user,
        trigger_mode=LocationShareSession.TRIGGER_MANUAL_SOS,
        now=now,
    )
    return _render_dashboard(
        request,
        profile=profile,
        active_session=active_session,
        just_started=just_started,
        sos_mode=True,
    )


def _render_dashboard(
    request,
    *,
    profile: UserProfile,
    active_session: LocationShareSession | None,
    just_started: bool,
    sos_mode: bool,
):
    friend_ids = FriendConnection.connected_user_ids(request.user)
    pending_incoming = FriendConnection.objects.filter(
        recipient=request.user,
        status=FriendConnection.STATUS_PENDING,
    ).count()
    unread_alerts = list(
        SafetyAlert.objects.filter(recipient=request.user, is_read=False)
        .select_related('sender', 'sender__profile', 'session')[:10]
    )
    invite_path = f'/invite/{profile.invite_code}/'
    invite_url = request.build_absolute_uri(invite_path)

    context = {
        'profile': profile,
        'active_session': active_session,
        'active_session_json': json.dumps(_serialize_session(active_session)) if active_session else 'null',
        'just_started': just_started,
        'sos_mode': sos_mode,
        'connected_count': len(friend_ids),
        'pending_incoming': pending_incoming,
        'unread_alerts': unread_alerts,
        'invite_url': invite_url,
    }
    return render(request, 'safety/dashboard.html', context)


@login_required
def friends_view(request):
    profile = _get_profile(request.user)
    request_form = FriendRequestForm()
    invite_form = InviteCodeConnectForm()

    if request.method == 'POST':
        action = request.POST.get('action', '')

        if action == 'send_request':
            request_form = FriendRequestForm(request.POST)
            if request_form.is_valid():
                identifier = request_form.cleaned_data['identifier'].strip()
                label = request_form.cleaned_data['relationship_label'].strip() or 'Family & Friends'
                target = User.objects.filter(
                    Q(username__iexact=identifier) | Q(email__iexact=identifier)
                ).first()
                if not target:
                    messages.error(request, f'No user found matching "{identifier}".')
                elif target.id == request.user.id:
                    messages.error(request, 'You cannot send a connection request to yourself.')
                else:
                    existing = FriendConnection.connection_between(request.user, target)
                    if existing:
                        if existing.status == FriendConnection.STATUS_ACCEPTED:
                            messages.info(request, f'You are already connected with {target.username}.')
                        elif existing.status == FriendConnection.STATUS_PENDING:
                            if existing.recipient_id == request.user.id:
                                existing.status = FriendConnection.STATUS_ACCEPTED
                                existing.save(update_fields=['status', 'updated_at'])
                                messages.success(request, f'Accepted connection with {target.username}!')
                            else:
                                messages.info(request, f'Connection request to {target.username} is already pending.')
                        else:
                            existing.requester = request.user
                            existing.recipient = target
                            existing.status = FriendConnection.STATUS_PENDING
                            existing.relationship_label = label[:40]
                            existing.save()
                            messages.success(request, f'Connection request sent to {target.username}.')
                    else:
                        FriendConnection.objects.create(
                            requester=request.user,
                            recipient=target,
                            status=FriendConnection.STATUS_PENDING,
                            relationship_label=label[:40],
                        )
                        messages.success(request, f'Connection request sent to {target.username}.')
                    return redirect('safety:friends')

        elif action == 'connect_code':
            invite_form = InviteCodeConnectForm(request.POST)
            if invite_form.is_valid():
                code = invite_form.cleaned_data['invite_code']
                label = invite_form.cleaned_data['relationship_label']
                _, msg, ok = _connect_via_invite_code(request.user, code, label)
                if ok:
                    messages.success(request, msg)
                    return redirect('safety:friends')
                messages.error(request, msg)

        elif action in ('accept', 'decline', 'remove'):
            conn_id = request.POST.get('connection_id')
            conn = get_object_or_404(
                FriendConnection,
                Q(requester=request.user) | Q(recipient=request.user),
                id=conn_id,
            )
            if action == 'accept' and conn.recipient_id == request.user.id:
                conn.status = FriendConnection.STATUS_ACCEPTED
                conn.save(update_fields=['status', 'updated_at'])
                messages.success(request, f'You are now connected with {conn.requester.username}.')
            elif action == 'decline' and conn.recipient_id == request.user.id:
                conn.status = FriendConnection.STATUS_DECLINED
                conn.save(update_fields=['status', 'updated_at'])
                messages.info(request, 'Connection request declined.')
            elif action == 'remove':
                other = conn.other_user(request.user)
                conn.delete()
                messages.info(request, f'Removed {other.username} from your trusted circle.')
            return redirect('safety:friends')

    accepted_connections = FriendConnection.objects.filter(
        status=FriendConnection.STATUS_ACCEPTED,
    ).filter(
        Q(requester=request.user) | Q(recipient=request.user)
    ).select_related('requester__profile', 'recipient__profile')

    connected_items = []
    now = timezone.now()
    active_friend_ids = set(
        LocationShareSession.active_for_users(
            FriendConnection.connected_user_ids(request.user),
            now=now,
        ).values_list('user_id', flat=True)
    )
    for conn in accepted_connections:
        other = conn.other_user(request.user)
        other_profile = _get_profile(other)
        connected_items.append(
            {
                'connection': conn,
                'user': other,
                'profile': other_profile,
                'is_sharing': other.id in active_friend_ids,
            }
        )

    incoming_requests = FriendConnection.objects.filter(
        recipient=request.user,
        status=FriendConnection.STATUS_PENDING,
    ).select_related('requester__profile')

    outgoing_requests = FriendConnection.objects.filter(
        requester=request.user,
        status=FriendConnection.STATUS_PENDING,
    ).select_related('recipient__profile')

    invite_url = request.build_absolute_uri(f'/invite/{profile.invite_code}/')
    return render(
        request,
        'safety/friends.html',
        {
            'profile': profile,
            'invite_url': invite_url,
            'request_form': request_form,
            'invite_form': invite_form,
            'connected_items': connected_items,
            'incoming_requests': incoming_requests,
            'outgoing_requests': outgoing_requests,
        },
    )


@login_required
def accept_invite_link(request, code: str):
    clean_code = code.strip().upper()
    _, msg, ok = _connect_via_invite_code(request.user, clean_code)
    if ok:
        messages.success(request, msg)
    else:
        messages.error(request, msg)
    return redirect('safety:friends')


@login_required
def profile_view(request):
    profile = _get_profile(request.user)
    if request.method == 'POST':
        if request.POST.get('action') == 'regenerate_code':
            new_code = profile.regenerate_invite_code()
            messages.success(request, f'Generated new invite code: {new_code}')
            return redirect('safety:profile')
        form = ProfileForm(request.POST, instance=profile)
        if form.is_valid():
            form.save()
            messages.success(request, 'Safety profile updated.')
            return redirect('safety:profile')
    else:
        form = ProfileForm(instance=profile)

    invite_url = request.build_absolute_uri(f'/invite/{profile.invite_code}/')
    return render(
        request,
        'safety/profile.html',
        {
            'form': form,
            'profile': profile,
            'invite_url': invite_url,
        },
    )


@login_required
def history_view(request):
    LocationShareSession.expire_stale_sessions(user=request.user)
    sessions = (
        LocationShareSession.objects.filter(user=request.user)
        .annotate(point_count=Count('points'))
        .order_by('-started_at')[:30]
    )
    return render(request, 'safety/history.html', {'sessions': sessions})


# ---------------------------------------------------------------------------
# JSON APIs for live GPS tracking & connected friends feed
# ---------------------------------------------------------------------------


@login_required
@require_POST
def api_session_start(request):
    payload = _parse_payload(request)
    status_message = str(payload.get('status_message', '')).strip()[:240]
    trigger_mode = payload.get('trigger_mode', LocationShareSession.TRIGGER_MANUAL_SOS)
    if trigger_mode not in (
        LocationShareSession.TRIGGER_AUTO_OPEN,
        LocationShareSession.TRIGGER_MANUAL_SOS,
    ):
        trigger_mode = LocationShareSession.TRIGGER_MANUAL_SOS

    session, created = LocationShareSession.start_or_get_active(
        request.user,
        trigger_mode=trigger_mode,
        status_message=status_message,
    )
    return JsonResponse(
        {
            'ok': True,
            'created': created,
            'session': _serialize_session(session),
        }
    )


@login_required
@require_POST
def api_session_stop(request):
    now = timezone.now()
    session = LocationShareSession.active_for_user(request.user, now=now)
    if session:
        session.stop(now=now)
    return JsonResponse({'ok': True, 'session': None})


@login_required
@require_POST
def api_session_extend(request):
    now = timezone.now()
    session = LocationShareSession.active_for_user(request.user, now=now)
    if session:
        session.extend_24_hours(now=now)
        created = False
    else:
        session, created = LocationShareSession.start_or_get_active(
            request.user,
            trigger_mode=LocationShareSession.TRIGGER_MANUAL_SOS,
            now=now,
        )
    return JsonResponse(
        {
            'ok': True,
            'created': created,
            'session': _serialize_session(session),
        }
    )


@login_required
@require_POST
def api_session_note(request):
    payload = _parse_payload(request)
    note = str(payload.get('status_message', '')).strip()[:240]
    session = LocationShareSession.active_for_user(request.user)
    if not session:
        return JsonResponse({'ok': False, 'error': 'No active sharing session.'}, status=404)
    session.status_message = note
    session.save(update_fields=['status_message'])
    return JsonResponse({'ok': True, 'session': _serialize_session(session)})


@login_required
@require_POST
def api_location_update(request):
    payload = _parse_payload(request)
    lat = _parse_float(payload.get('latitude'))
    lng = _parse_float(payload.get('longitude'))
    if lat is None or lng is None or not (-90.0 <= lat <= 90.0) or not (-180.0 <= lng <= 180.0):
        return JsonResponse(
            {'ok': False, 'error': 'Valid latitude (-90..90) and longitude (-180..180) are required.'},
            status=400,
        )

    now = timezone.now()
    session = LocationShareSession.active_for_user(request.user, now=now)
    if session is None:
        auto_create = bool(payload.get('auto_create'))
        profile = _get_profile(request.user)
        if auto_create and profile.auto_share_on_open:
            session, _ = LocationShareSession.start_or_get_active(
                request.user,
                trigger_mode=LocationShareSession.TRIGGER_AUTO_OPEN,
                now=now,
            )
        else:
            return JsonResponse(
                {'ok': False, 'error': 'No active 24-hour sharing session.'},
                status=409,
            )

    battery_raw = payload.get('battery_level')
    battery = None
    if battery_raw is not None and battery_raw != '':
        try:
            battery_int = int(battery_raw)
            if 0 <= battery_int <= 100:
                battery = battery_int
        except (TypeError, ValueError):
            battery = None

    point = LocationPoint.objects.create(
        session=session,
        latitude=lat,
        longitude=lng,
        accuracy=_parse_float(payload.get('accuracy')),
        speed=_parse_float(payload.get('speed')),
        heading=_parse_float(payload.get('heading')),
        battery_level=battery,
        recorded_at=now,
    )
    return JsonResponse(
        {
            'ok': True,
            'point': _serialize_point(point),
            'session': _serialize_session(session),
        }
    )


@login_required
@require_GET
def api_friends_live(request):
    now = timezone.now()
    LocationShareSession.expire_stale_sessions(now=now)

    friend_ids = FriendConnection.connected_user_ids(request.user)
    active_sessions = LocationShareSession.active_for_users(friend_ids, now=now)
    friends_data = [_serialize_session(s) for s in active_sessions]

    alerts = list(
        SafetyAlert.objects.filter(
            recipient=request.user,
            is_read=False,
            session__is_active=True,
            session__ended_at__isnull=True,
            session__expires_at__gt=now,
        )
        .select_related('sender', 'sender__profile')
        .order_by('-created_at')[:10]
    )
    alerts_data = [
        {
            'id': a.id,
            'sender_id': a.sender_id,
            'sender_name': _get_profile(a.sender).friendly_name,
            'session_id': a.session_id,
            'message': a.message,
            'created_at': a.created_at.isoformat(),
        }
        for a in alerts
    ]

    my_session = LocationShareSession.active_for_user(request.user, now=now)
    return JsonResponse(
        {
            'ok': True,
            'server_time': now.isoformat(),
            'my_session': _serialize_session(my_session) if my_session else None,
            'active_friends': friends_data,
            'unread_alerts': alerts_data,
        }
    )


@login_required
@require_POST
def api_alerts_ack(request):
    SafetyAlert.objects.filter(recipient=request.user, is_read=False).update(is_read=True)
    return JsonResponse({'ok': True})
