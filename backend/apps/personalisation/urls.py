from django.urls import path

from . import views

app_name = "personalisation"

urlpatterns = [
    # Staff
    path("admin/templates/", views.TemplateListView.as_view()),
    path("admin/templates/<uuid:pk>/", views.TemplateDetailView.as_view()),
    path("admin/designs/", views.DesignListView.as_view()),
    path("admin/designs/<uuid:pk>/", views.DesignDetailView.as_view()),
    path("admin/designs/<uuid:pk>/pages/<uuid:page_id>/preview/", views.DesignPagePreviewView.as_view()),
    path("admin/products/<uuid:product_id>/", views.ProductTemplateView.as_view()),
    path("admin/requests/", views.RequestListView.as_view()),
    path("admin/requests/<uuid:pk>/", views.RequestDetailView.as_view()),
    path("admin/requests/<uuid:pk>/zip/", views.RequestZipView.as_view()),
    path("admin/requests/<uuid:pk>/photos/", views.StaffPhotoUploadView.as_view()),
    path("admin/requests/<uuid:pk>/photos/<uuid:photo_id>/", views.StaffPhotoView.as_view(), {"kind": None}),
    path("admin/requests/<uuid:pk>/photos/<uuid:photo_id>/<str:kind>/", views.StaffPhotoView.as_view()),
    path("admin/requests/<uuid:pk>/<str:action>/", views.RequestActionView.as_view()),
    path("admin/orders/<uuid:order_id>/", views.OrderRequestView.as_view()),
    # Public
    path("product/<uuid:product_id>/", views.ProductPhotoSummaryView.as_view()),
    path("<str:token>/", views.PublicRequestView.as_view()),
    path("<str:token>/submit/", views.PublicSubmitView.as_view()),
    path("<str:token>/items/<uuid:item_id>/design/", views.PublicChooseDesignView.as_view()),
    path("<str:token>/items/<uuid:item_id>/photos/", views.PublicPhotoUploadView.as_view()),
    path("<str:token>/photos/<uuid:photo_id>/", views.PublicPhotoView.as_view()),
    path("<str:token>/photos/<uuid:photo_id>/preview/", views.PublicPhotoPreviewView.as_view()),
]
