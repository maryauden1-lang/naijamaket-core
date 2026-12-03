from django.urls import path
from . import views

app_name = "swap"

urlpatterns = [
    path("", views.swap_community_view, name="community"),
    path("<uuid:trade_id>/", views.swap_detail_view, name="detail"),
    path("post/", views.post_swap_deal_view, name="post_deal"),
    path("<uuid:trade_id>/edit/", views.edit_swap_deal_view, name="edit_deal"),
    path("<uuid:trade_id>/boost/", views.boost_swap_with_wallet_view, name="boost_deal"),
    path("<uuid:trade_id>/delete/", views.delete_swap_deal_view, name="delete_deal"),
    path("<uuid:trade_id>/message/", views.send_direct_swap_message_view, name="direct_message"),
    path("<uuid:trade_id>/propose/", views.propose_swap_view, name="propose_swap"),
    path("<uuid:trade_id>/mark-swapped/", views.mark_swap_completed_view, name="mark_swapped"),
]