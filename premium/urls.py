from django.urls import path
from . import views

app_name = "premium"

urlpatterns = [
    path("", views.pro_studio_view, name="studio"),
    path("subscribe/<uuid:plan_id>/", views.subscribe_with_wallet_view, name="subscribe_wallet"),
    path("api/ad-writer/", views.api_ai_advert_writer, name="api_ad_writer"),
    path("api/shopping-assistant/", views.api_ai_shopping_assistant, name="api_shopping_assistant"),
    path("requests/create/", views.create_buyer_request_view, name="create_buyer_request"),
    path("requests/<uuid:request_id>/offer/", views.submit_request_offer_view, name="submit_request_offer"),
    path("requests/<uuid:request_id>/fulfill/", views.mark_request_fulfilled_view, name="mark_request_fulfilled"),
]