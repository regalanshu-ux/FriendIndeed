from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

app_name = 'safety'

urlpatterns = [
    path('', views.landing, name='landing'),
    path('register/', views.register, name='register'),
    path(
        'login/',
        auth_views.LoginView.as_view(
            template_name='safety/login.html',
            redirect_authenticated_user=True,
        ),
        name='login',
    ),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('sos/', views.sos_instant, name='sos'),
    path('friends/', views.friends_view, name='friends'),
    path('invite/<str:code>/', views.accept_invite_link, name='accept_invite'),
    path('profile/', views.profile_view, name='profile'),
    path('history/', views.history_view, name='history'),
    # Live sharing & polling APIs
    path('api/session/start/', views.api_session_start, name='api_session_start'),
    path('api/session/stop/', views.api_session_stop, name='api_session_stop'),
    path('api/session/extend/', views.api_session_extend, name='api_session_extend'),
    path('api/session/note/', views.api_session_note, name='api_session_note'),
    path('api/location/update/', views.api_location_update, name='api_location_update'),
    path('api/friends/live/', views.api_friends_live, name='api_friends_live'),
    path('api/alerts/ack/', views.api_alerts_ack, name='api_alerts_ack'),
]
