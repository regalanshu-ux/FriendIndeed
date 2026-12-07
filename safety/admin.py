from django.contrib import admin

from .models import (
    FriendConnection,
    LocationPoint,
    LocationShareSession,
    SafetyAlert,
    UserProfile,
)


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'display_name', 'phone_number', 'auto_share_on_open', 'invite_code')
    search_fields = ('user__username', 'display_name', 'phone_number', 'invite_code')


@admin.register(FriendConnection)
class FriendConnectionAdmin(admin.ModelAdmin):
    list_display = ('requester', 'recipient', 'status', 'relationship_label', 'updated_at')
    list_filter = ('status',)
    search_fields = ('requester__username', 'recipient__username', 'relationship_label')


@admin.register(LocationShareSession)
class LocationShareSessionAdmin(admin.ModelAdmin):
    list_display = ('user', 'trigger_mode', 'is_active', 'started_at', 'expires_at', 'ended_at')
    list_filter = ('is_active', 'trigger_mode')
    search_fields = ('user__username', 'status_message')


@admin.register(LocationPoint)
class LocationPointAdmin(admin.ModelAdmin):
    list_display = ('session', 'latitude', 'longitude', 'accuracy', 'battery_level', 'recorded_at')
    list_filter = ('recorded_at',)


@admin.register(SafetyAlert)
class SafetyAlertAdmin(admin.ModelAdmin):
    list_display = ('sender', 'recipient', 'is_read', 'created_at', 'message')
    list_filter = ('is_read', 'created_at')
