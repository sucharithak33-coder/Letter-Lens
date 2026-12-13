from django.urls import path

from . import views

app_name = "documents"

urlpatterns = [
    path("", views.workspace, name="workspace"),
    path("settings/", views.automation_settings, name="settings"),
    path("upload/", views.upload, name="upload"),
    path("poll/", views.poll, name="poll"),
    path("<int:pk>/view.pdf", views.view_file, name="view_file"),
    path("<int:pk>/original/", views.original_file, name="original"),
    path("<int:pk>/marked.pdf", views.flattened_file, name="flattened"),
    path("api/list/", views.api_list, name="api_list"),
    path("api/patients/", views.api_patients, name="api_patients"),
    path("api/snomed/", views.api_snomed, name="api_snomed"),
    path("api/<int:pk>/", views.api_detail, name="api_detail"),
    path("api/<int:pk>/entry/", views.api_entry, name="api_entry"),
    path("api/<int:pk>/text/", views.api_text_in_box, name="api_text_in_box"),
    path("api/<int:pk>/streams/<str:stream>/<str:action>/", views.api_stream, name="api_stream"),
    path("api/<int:pk>/<str:action>/", views.api_action, name="api_action"),
    path("api/annotations/<int:pk>/delete/", views.api_delete_annotation, name="api_delete_annotation"),
    path("api/codes/<int:pk>/delete/", views.api_remove_code, name="api_remove_code"),
    path("api/comments/<int:pk>/delete/", views.api_delete_comment, name="api_delete_comment"),
]
