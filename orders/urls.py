from django.urls import path
from . import views

urlpatterns = [
    # Order endpoints
    path('v1/orders', views.create_order, name='create_order'),
    path('v1/orders', views.list_orders, name='list_orders'),
    path('v1/orders/<int:order_id>', views.get_order, name='get_order'),
    path('v1/orders/<int:order_id>/cancel', views.cancel_order, name='cancel_order'),
    path('v1/orders/<int:order_id>/history', views.order_status_history, name='order_history'),
    path('v1/orders/stats', views.order_stats, name='order_stats'),
    
    # Health checks
    path('health', views.health_check, name='health_check'),
    path('health/ready', views.ready_check, name='ready_check'),
]