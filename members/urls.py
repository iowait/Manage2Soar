from django.conf import settings
from django.conf.urls import handler403
from django.conf.urls.static import static
from django.shortcuts import redirect
from django.urls import include, path

from . import (
    role_preview,
    views,
    views_applications,
    views_groups,
    views_kiosk,
    views_my_qualifications,
    views_roles,
    views_safety_reports,
)
from .views import tinymce_image_upload

app_name = "members"

urlpatterns = [
    path("role-preview/", role_preview.role_preview, name="role_preview"),
    path(
        "role-preview/start/",
        role_preview.start_role_preview,
        name="role_preview_start",
    ),
    path(
        "role-preview/stop/",
        role_preview.stop_role_preview,
        name="role_preview_stop",
    ),
    path("", views.member_list, name="member_list"),
    path("badges/", views.badge_board, name="badge_board"),
    path("groups/", views_groups.group_list, name="group_list"),
    path("groups/<int:group_id>/", views_groups.group_detail, name="group_detail"),
    path("groups/<int:group_id>/join/", views_groups.group_join, name="group_join"),
    path("groups/<int:group_id>/leave/", views_groups.group_leave, name="group_leave"),
    path(
        "groups/<int:group_id>/request/",
        views_groups.group_request,
        name="group_request",
    ),
    path(
        "groups/<int:group_id>/requests/<int:request_id>/cancel/",
        views_groups.group_request_cancel,
        name="group_request_cancel",
    ),
    path(
        "groups/<int:group_id>/requests/<int:request_id>/decide/",
        views_groups.group_request_decide,
        name="group_request_decide",
    ),
    path(
        "groups/<int:group_id>/members/add/",
        views_groups.group_member_add,
        name="group_member_add",
    ),
    path(
        "groups/<int:group_id>/members/<int:member_id>/remove/",
        views_groups.group_member_remove,
        name="group_member_remove",
    ),
    path("roles/<int:role_id>/take/", views_roles.role_take, name="role_take"),
    path(
        "roles/<int:role_id>/give-up/",
        views_roles.role_give_up,
        name="role_give_up",
    ),
    path(
        "roles/<int:role_id>/request/",
        views_roles.role_request,
        name="role_request",
    ),
    path(
        "qualifications/add/",
        views_my_qualifications.my_qualification_add,
        name="my_qualification_add",
    ),
    path(
        "qualifications/<int:pk>/edit/",
        views_my_qualifications.my_qualification_edit,
        name="my_qualification_edit",
    ),
    path(
        "qualifications/<int:pk>/delete/",
        views_my_qualifications.my_qualification_delete,
        name="my_qualification_delete",
    ),
    path("roles/requests/", views_roles.role_request_list, name="role_requests"),
    path(
        "roles/requests/<int:request_id>/cancel/",
        views_roles.role_request_cancel,
        name="role_request_cancel",
    ),
    path(
        "roles/requests/<int:request_id>/decide/",
        views_roles.role_request_decide,
        name="role_request_decide",
    ),
    path("<int:member_id>/biography/", views.biography_view, name="biography_view"),
    path("public-notes/", views.edit_public_notes, name="edit_public_notes"),
    path("tinymce/", include("tinymce.urls")),
    path("<int:member_id>/view/", views.member_view, name="member_view"),
    path("email/change/", views.request_email_change, name="request_email_change"),
    path(
        "email/change/requested/",
        views.email_change_requested,
        name="email_change_requested",
    ),
    path(
        "email/confirm/<str:token>/",
        views.confirm_email_change,
        name="confirm_email_change",
    ),
    path("<int:member_id>/vcard/", views.member_vcard, name="member_vcard"),
    path(
        "<int:member_id>/contact-visibility/",
        views.update_contact_visibility,
        name="update_contact_visibility",
    ),
    path(
        "<int:member_id>/emergency-contacts/add/",
        views.emergency_contact_edit,
        name="emergency_contact_add",
    ),
    path(
        "<int:member_id>/emergency-contacts/<int:contact_id>/edit/",
        views.emergency_contact_edit,
        name="emergency_contact_edit",
    ),
    path(
        "<int:member_id>/emergency-contacts/<int:contact_id>/delete/",
        views.emergency_contact_delete,
        name="emergency_contact_delete",
    ),
    path("set-password/", views.set_password, name="set_password"),
    path("tinymce-upload/", tinymce_image_upload, name="tinymce_image_upload"),
    path(
        "training-progress/",
        lambda req: redirect("instructors:member_training_grid", req.user.pk),
        name="training_progress",
    ),
    path(
        "<int:member_id>/toggle-redaction/",
        views.toggle_redaction,
        name="toggle_redaction",
    ),
    # Kiosk authentication URLs (Issue #364)
    path(
        "kiosk/<str:token>/",
        views_kiosk.kiosk_login,
        name="kiosk_login",
    ),
    path(
        "kiosk/<str:token>/bind/",
        views_kiosk.kiosk_bind_device,
        name="kiosk_bind_device",
    ),
    path(
        "kiosk/<str:token>/verify/",
        views_kiosk.kiosk_verify_device,
        name="kiosk_verify_device",
    ),
    # Visiting pilot URLs
    # Literal paths (signup/, returning/, qr/, qr-display/) must be listed
    # before the generic <str:token> landing route below, otherwise Django
    # would match e.g. "qr/" as a token value for the landing view.
    path(
        "visiting-pilot/signup/<str:token>/",
        views.visiting_pilot_signup,
        name="visiting_pilot_signup",
    ),
    path(
        "visiting-pilot/returning/<str:token>/confirm/",
        views.visiting_pilot_returning_confirm,
        name="visiting_pilot_returning_confirm",
    ),
    path(
        "visiting-pilot/returning/<str:token>/",
        views.visiting_pilot_returning_lookup,
        name="visiting_pilot_returning_lookup",
    ),
    path(
        "visiting-pilot/qr/",
        views.visiting_pilot_qr_code,
        name="visiting_pilot_qr_code",
    ),
    path(
        "visiting-pilot/qr-display/",
        views.visiting_pilot_qr_display,
        name="visiting_pilot_qr_display",
    ),
    path(
        "visiting-pilot/<str:token>/",
        views.visiting_pilot_landing,
        name="visiting_pilot_landing",
    ),
    # Membership Application URLs
    path(
        "apply/",
        views_applications.membership_application,
        name="membership_application",
    ),
    path(
        "applications/",
        views_applications.membership_applications_list,
        name="membership_applications_list",
    ),
    path(
        "applications/<uuid:application_id>/",
        views_applications.membership_application_detail,
        name="membership_application_detail",
    ),
    path(
        "applications/waitlist/",
        views_applications.membership_waitlist,
        name="membership_waitlist",
    ),
    path(
        "application-status/<uuid:application_id>/",
        views_applications.membership_application_status,
        name="membership_application_status",
    ),
    # Safety Reports
    path(
        "safety-report/submit/",
        views.safety_report_submit,
        name="safety_report_submit",
    ),
    # Safety Officer Interface (Issue #585)
    path(
        "safety-reports/",
        views_safety_reports.safety_report_list,
        name="safety_report_list",
    ),
    path(
        "safety-reports/<int:report_id>/",
        views_safety_reports.safety_report_detail,
        name="safety_report_detail",
    ),
    # Safety Officer Dashboard (Issue #622)
    path(
        "safety-dashboard/",
        views_safety_reports.safety_officer_dashboard,
        name="safety_officer_dashboard",
    ),
]


handler403 = "django.views.defaults.permission_denied"


if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
