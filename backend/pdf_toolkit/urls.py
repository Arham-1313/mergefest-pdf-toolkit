from django.urls import path

from . import views

app_name = "pdf_toolkit"

urlpatterns = [
    path("documents/", views.document_list, name="document-list"),
    path("documents/<int:pk>/", views.document_detail, name="document-detail"),
    path("documents/<int:pk>/file/", views.document_file, name="document-file"),
    path("documents/<int:pk>/tables/", views.document_tables, name="document-tables"),
    path("documents/<int:pk>/thumbnail/", views.document_thumbnail, name="document-thumbnail"),
    path("search/", views.search, name="search"),
]
