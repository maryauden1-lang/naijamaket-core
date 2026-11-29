from django.urls import path
from . import views

app_name = "premium"

urlpatterns = [
    path("", views.pro_studio_view, name="studio"),
    path("subscribe/<uuid:plan_id>/", views.subscribe_with_wallet_view, name="subscribe_wallet"),
    path("api/ad-writer/", views.api_ai_advert_writer, name="api_ad_writer"),
    path("api/shopping-assistant/", views.api_ai_shopping_assistant, name="api_shopping_assistant"),
]