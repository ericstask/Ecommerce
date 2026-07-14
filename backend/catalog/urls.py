from django.urls import path

from catalog import views

app_name = "catalog"

urlpatterns = [
    path("", views.CatalogBatchListView.as_view(), name="batch_list"),
    path("preferences/", views.LotFilterPreferenceView.as_view(), name="preferences"),
    path("batches/<int:pk>/", views.CatalogBatchDetailView.as_view(), name="batch_detail"),
    path(
        "batches/<int:pk>/items/<int:item_pk>/",
        views.CatalogItemDetailView.as_view(),
        name="item_detail",
    ),
    path("batches/<int:pk>/enrich/", views.BatchEnrichView.as_view(), name="batch_enrich"),
    path("batches/<int:pk>/score/", views.BatchScoreView.as_view(), name="batch_score"),
    path(
        "batches/<int:pk>/fetch-snapshots/",
        views.BatchFetchSnapshotsView.as_view(),
        name="batch_fetch_snapshots",
    ),
    path(
        "batches/<int:pk>/items/<int:item_pk>/raw-data/",
        views.CatalogItemRawDataView.as_view(),
        name="item_raw_data",
    ),
]
