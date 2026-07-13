from django.urls import path

from catalog import views

app_name = "catalog"

urlpatterns = [
    path("", views.CatalogBatchListView.as_view(), name="batch_list"),
    path("batches/<int:pk>/", views.CatalogBatchDetailView.as_view(), name="batch_detail"),
    path("batches/<int:pk>/enrich/", views.BatchEnrichView.as_view(), name="batch_enrich"),
    path(
        "batches/<int:pk>/items/<int:item_pk>/raw-data/",
        views.CatalogItemRawDataView.as_view(),
        name="item_raw_data",
    ),
]
