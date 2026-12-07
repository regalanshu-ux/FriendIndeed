from datetime import timedelta
import json

from django.contrib.auth.models import AnonymousUser, User
from django.contrib.messages.middleware import MessageMiddleware
from django.contrib.sessions.middleware import SessionMiddleware
from django.test import RequestFactory, TestCase
from django.urls import resolve, reverse
from django.utils import timezone

from .models import (
    FriendConnection,
    LocationPoint,
    LocationShareSession,
    SafetyAlert,
)


class SafetyAppTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.alice = User.objects.create_user(username='alice', password='Password123!')
        self.bob = User.objects.create_user(username='bob', password='Password123!')
        self.charlie = User.objects.create_user(username='charlie', password='Password123!')

    def _run_view(self, method: str, path: str, user=None, data=None):
        """Resolve URL and execute view with session & message middleware."""
        if method.upper() == 'POST':
            request = self.factory.post(path, data=data or {}, HTTP_HOST='localhost')
        else:
            request = self.factory.get(path, HTTP_HOST='localhost')
        request.user = user if user is not None else AnonymousUser()
        SessionMiddleware(lambda r: None).process_request(request)
        request.session.save()
        MessageMiddleware(lambda r: None).process_request(request)
        match = resolve(path.split('?', 1)[0])
        return match.func(request, *match.args, **match.kwargs)

    def test_profile_created_automatically_with_invite_code(self):
        self.assertTrue(hasattr(self.alice, 'profile'))
        self.assertTrue(len(self.alice.profile.invite_code) >= 8)
        self.assertTrue(self.alice.profile.auto_share_on_open)

    def test_registration_with_invite_code_connects_users(self):
        bob_code = self.bob.profile.invite_code
        resp = self.client.post(
            reverse('safety:register'),
            {
                'username': 'diana',
                'email': 'diana@example.com',
                'display_name': 'Diana Prince',
                'phone_number': '+15550100',
                'invite_code': bob_code,
                'password1': 'StrongPass123!',
                'password2': 'StrongPass123!',
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse('safety:dashboard'))
        diana = User.objects.get(username='diana')
        self.assertTrue(FriendConnection.are_connected(diana, self.bob))
        self.assertFalse(FriendConnection.are_connected(diana, self.charlie))

    def test_friend_request_accept_and_decline_workflow(self):
        resp = self._run_view(
            'POST',
            reverse('safety:friends'),
            user=self.alice,
            data={
                'action': 'send_request',
                'identifier': 'bob',
                'relationship_label': 'Brother',
            },
        )
        self.assertEqual(resp.status_code, 302)
        conn = FriendConnection.connection_between(self.alice, self.bob)
        self.assertIsNotNone(conn)
        self.assertEqual(conn.status, FriendConnection.STATUS_PENDING)
        self.assertFalse(FriendConnection.are_connected(self.alice, self.bob))

        # Pending friends cannot see each other's live location
        session, _ = LocationShareSession.start_or_get_active(self.alice)
        LocationPoint.objects.create(session=session, latitude=28.6139, longitude=77.2090)

        self.client.force_login(self.bob)
        live_before = self.client.get(reverse('safety:api_friends_live')).json()
        self.assertEqual(live_before['active_friends'], [])

        # Bob accepts the request
        self._run_view(
            'POST',
            reverse('safety:friends'),
            user=self.bob,
            data={'action': 'accept', 'connection_id': conn.id},
        )
        self.assertTrue(FriendConnection.are_connected(self.alice, self.bob))

        live_after = self.client.get(reverse('safety:api_friends_live')).json()
        self.assertEqual(len(live_after['active_friends']), 1)
        self.assertEqual(live_after['active_friends'][0]['username'], 'alice')
        self.assertAlmostEqual(
            live_after['active_friends'][0]['latest_point']['latitude'],
            28.6139,
        )

    def test_auto_share_on_open_creates_24h_session_and_alerts_friends(self):
        FriendConnection.objects.create(
            requester=self.alice,
            recipient=self.bob,
            status=FriendConnection.STATUS_ACCEPTED,
        )
        resp = self._run_view('GET', reverse('safety:dashboard'), user=self.alice)
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'Your Live Safety Share', resp.content)

        session = LocationShareSession.active_for_user(self.alice)
        self.assertIsNotNone(session)
        self.assertEqual(session.trigger_mode, LocationShareSession.TRIGGER_AUTO_OPEN)
        delta = session.expires_at - session.started_at
        self.assertEqual(delta, timedelta(hours=24))

        # Bob receives an unread alert, Charlie (not connected) does not
        self.assertEqual(SafetyAlert.objects.filter(recipient=self.bob, is_read=False).count(), 1)
        self.assertEqual(SafetyAlert.objects.filter(recipient=self.charlie).count(), 0)

    def test_view_only_dashboard_does_not_auto_start_session(self):
        resp = self._run_view('GET', reverse('safety:dashboard') + '?view_only=1', user=self.alice)
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(LocationShareSession.active_for_user(self.alice))

    def test_sos_route_starts_session_even_when_auto_share_disabled(self):
        self.alice.profile.auto_share_on_open = False
        self.alice.profile.save(update_fields=['auto_share_on_open'])

        self._run_view('GET', reverse('safety:dashboard'), user=self.alice)
        self.assertIsNone(LocationShareSession.active_for_user(self.alice))

        resp = self._run_view('GET', reverse('safety:sos'), user=self.alice)
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'SOS Activated', resp.content)
        session = LocationShareSession.active_for_user(self.alice)
        self.assertIsNotNone(session)
        self.assertEqual(session.trigger_mode, LocationShareSession.TRIGGER_MANUAL_SOS)

    def test_24_hour_expiry_hides_location_from_friends(self):
        FriendConnection.objects.create(
            requester=self.alice,
            recipient=self.bob,
            status=FriendConnection.STATUS_ACCEPTED,
        )
        past_start = timezone.now() - timedelta(hours=24, minutes=1)
        session = LocationShareSession.objects.create(
            user=self.alice,
            started_at=past_start,
            expires_at=past_start + timedelta(hours=24),
            is_active=True,
        )
        LocationPoint.objects.create(session=session, latitude=12.9716, longitude=77.5946)

        self.client.force_login(self.bob)
        data = self.client.get(reverse('safety:api_friends_live')).json()
        self.assertEqual(data['active_friends'], [])

        session.refresh_from_db()
        self.assertFalse(session.is_active)
        self.assertIsNotNone(session.ended_at)

    def test_location_update_validation_and_persistence(self):
        self.client.force_login(self.alice)
        self.client.post(reverse('safety:api_session_start'), content_type='application/json', data='{}')

        bad_resp = self.client.post(
            reverse('safety:api_location_update'),
            data=json.dumps({'latitude': 120.0, 'longitude': 50.0}),
            content_type='application/json',
        )
        self.assertEqual(bad_resp.status_code, 400)

        good_resp = self.client.post(
            reverse('safety:api_location_update'),
            data=json.dumps({
                'latitude': 37.7749,
                'longitude': -122.4194,
                'accuracy': 12.5,
                'battery_level': 84,
            }),
            content_type='application/json',
        )
        self.assertEqual(good_resp.status_code, 200)
        payload = good_resp.json()
        self.assertTrue(payload['ok'])
        self.assertEqual(payload['point']['battery_level'], 84)
        self.assertAlmostEqual(payload['point']['latitude'], 37.7749)

    def test_stop_and_extend_session_apis(self):
        self.client.force_login(self.alice)
        start_data = self.client.post(
            reverse('safety:api_session_start'),
            data=json.dumps({'status_message': 'Taking late cab'}),
            content_type='application/json',
        ).json()
        self.assertTrue(start_data['ok'])
        self.assertEqual(start_data['session']['status_message'], 'Taking late cab')

        extend_data = self.client.post(
            reverse('safety:api_session_extend'),
            data='{}',
            content_type='application/json',
        ).json()
        self.assertTrue(extend_data['ok'])
        self.assertGreater(extend_data['session']['remaining_seconds'], 86300)

        stop_data = self.client.post(
            reverse('safety:api_session_stop'),
            data='{}',
            content_type='application/json',
        ).json()
        self.assertTrue(stop_data['ok'])
        self.assertIsNone(stop_data['session'])
        self.assertIsNone(LocationShareSession.active_for_user(self.alice))

    def test_stranger_cannot_see_friends_location(self):
        FriendConnection.objects.create(
            requester=self.alice,
            recipient=self.bob,
            status=FriendConnection.STATUS_ACCEPTED,
        )
        session, _ = LocationShareSession.start_or_get_active(self.alice)
        LocationPoint.objects.create(session=session, latitude=51.5074, longitude=-0.1278)

        self.client.force_login(self.charlie)
        data = self.client.get(reverse('safety:api_friends_live')).json()
        self.assertEqual(data['active_friends'], [])

    def test_invite_link_and_auxiliary_pages(self):
        resp = self._run_view(
            'GET',
            reverse('safety:accept_invite', kwargs={'code': self.bob.profile.invite_code}),
            user=self.alice,
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse('safety:friends'))
        self.assertTrue(FriendConnection.are_connected(self.alice, self.bob))

        self.assertEqual(self._run_view('GET', reverse('safety:landing')).status_code, 200)
        self.assertEqual(self._run_view('GET', reverse('safety:friends'), user=self.alice).status_code, 200)
        self.assertEqual(self._run_view('GET', reverse('safety:profile'), user=self.alice).status_code, 200)
        self.assertEqual(self._run_view('GET', reverse('safety:history'), user=self.alice).status_code, 200)

    def test_unauthenticated_access_redirects(self):
        resp = self.client.get(reverse('safety:dashboard'))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse('safety:login'), resp.url)
