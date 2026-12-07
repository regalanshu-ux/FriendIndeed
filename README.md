# FriendIndeed — 24-Hour Emergency Location Sharing

A Python Django web application for friends and family safety. When someone is in need, opening the app (or its `/sos/` shortcut) immediately starts a **24-hour live GPS sharing session** visible only to their accepted friends and family, then automatically expires after 24 hours.

## Features

- **Auto-Share on Open (24 Hours)**: Enabled by default (`UserProfile.auto_share_on_open`), so opening `/dashboard/` automatically activates a 24-hour live share and streams GPS coordinates to connected contacts.
- **Dedicated Quick SOS Shortcut (`/sos/`)**: Unconditionally triggers or resumes a 24-hour SOS session even if auto-share is disabled in profile settings.
- **Trusted Circle Access Control**: Only explicitly connected friends & family (via friend request or personal 8-character invite code / `/invite/<CODE>/` link) can see active locations.
- **Automatic 24-Hour Expiration**: Sessions automatically expire 24 hours after activation (`expires_at`), or immediately when the user clicks **I'm Safe · Stop Sharing**.
- **Interactive Live Map & Breadcrumb Trail**: Uses Leaflet + OpenStreetMap to display live friend markers, movement trails, accuracy circles, battery percentage, emergency medical notes, and one-tap Google Maps / phone call links.
- **Real-Time Alerts & History**: Connected friends receive in-app SOS alerts when a session starts, and users have a private audit log at `/history/`.

## Running Locally

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

Then open `http://127.0.0.1:8000/` in your browser.

> **Note on Browser GPS**: Modern browsers allow `navigator.geolocation` on `localhost` / `127.0.0.1` and over `HTTPS`. When testing on a desktop without GPS hardware, expand **Desktop / Manual GPS Test** on the dashboard to send test coordinates.

## Running Tests

```bash
python manage.py test
```
