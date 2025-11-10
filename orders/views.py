from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework.pagination import PageNumberPagination
from django.db import transaction
from django.utils import timezone
from datetime import timedelta
from decimal import Decimal
import logging

from .models import Order, OrderItem, IdempotencyKey, OrderStatusHistory
from .serializers import (
    OrderSerializer, CreateOrderSerializer, CancelOrderSerializer,
    OrderListSerializer, OrderStatusHistorySerializer, OrderStatsSerializer
)
from .services import (
    fetch_customer_info, fetch_product_prices, reserve_inventory,
    release_inventory, process_payment, create_shipment
)
from .events import publish_order_event

logger = logging.getLogger(__name__)


class OrderPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 100


@api_view(['POST'])
def create_order(request):
    """
    POST /v1/orders
    Create a new order with inventory reservation and payment
    """
    serializer = CreateOrderSerializer(data=request.data)
    
    if not serializer.is_valid():
        return Response({
            'error': 'validation_error',
            'details': serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)
    
    data = serializer.validated_data
    idempotency_key = data['idempotency_key']
    
    try:
        # Check idempotency
        with transaction.atomic():
            idem_key, created = IdempotencyKey.objects.get_or_create(
                key=idempotency_key,
                defaults={
                    'request_data': request.data,
                    'expires_at': timezone.now() + timedelta(hours=24)
                }
            )
            
            if not created:
                # Idempotency key already exists
                if idem_key.status == 'COMPLETED' and idem_key.order:
                    order_serializer = OrderSerializer(idem_key.order)
                    return Response({
                        'message': 'Order already created (idempotent)',
                        'order': order_serializer.data
                    }, status=status.HTTP_200_OK)
                elif idem_key.status == 'PROCESSING':
                    return Response({
                        'error': 'duplicate_request',
                        'message': 'Order is being processed'
                    }, status=status.HTTP_409_CONFLICT)
            
            # Step 1: Fetch customer info (if not provided)
            customer_info = {
                'customer_id': data['customer_id'],
                'name': data.get('customer_name'),
                'email': data.get('customer_email'),
                'phone': data.get('customer_phone')
            }
            
            if not customer_info['name']:
                customer_info = fetch_customer_info(data['customer_id'])
            
            # Step 2: Fetch product prices from Catalog Service
            skus = [item['sku'] for item in data['items']]
            product_prices = fetch_product_prices(skus)
            
            if not product_prices:
                return Response({
                    'error': 'catalog_unavailable',
                    'message': 'Unable to fetch product prices'
                }, status=status.HTTP_503_SERVICE_UNAVAILABLE)
            
            # Step 3: Create order
            order = Order.objects.create(
                customer_id=customer_info['customer_id'],
                customer_name=customer_info['name'],
                customer_email=customer_info['email'],
                customer_phone=customer_info['phone'],
                order_status='CREATED',
                payment_status='PENDING',
                shipping_cost=data.get('shipping_cost', Decimal('0.00')),
                discount=data.get('discount', Decimal('0.00')),
                notes=data.get('notes', ''),
                order_total=Decimal('0.00')  # Will be calculated
            )
            
            # Update idempotency key
            idem_key.order = order
            idem_key.save()
            
            # Step 4: Create order items and reserve inventory
            reservation_ids = []
            failed_reservations = []
            
            for item_data in data['items']:
                sku = item_data['sku']
                product_id = item_data['product_id']
                quantity = item_data['quantity']
                
                # Get price from catalog
                price_info = product_prices.get(sku)
                if not price_info:
                    failed_reservations.append({
                        'sku': sku,
                        'reason': 'Product not found'
                    })
                    continue
                
                unit_price = Decimal(str(price_info['price']))
                
                # Reserve inventory
                reservation = reserve_inventory(
                    sku=sku,
                    product_id=product_id,
                    quantity=quantity,
                    order_id=order.order_id
                )
                
                if not reservation['success']:
                    failed_reservations.append({
                        'sku': sku,
                        'reason': reservation.get('error', 'Reservation failed')
                    })
                    continue
                
                # Create order item
                order_item = OrderItem.objects.create(
                    order=order,
                    product_id=product_id,
                    sku=sku,
                    product_name=price_info.get('name', ''),
                    category=price_info.get('category', ''),
                    unit_price=unit_price,
                    quantity=quantity,
                    warehouse=reservation.get('warehouse'),
                    reservation_id=reservation.get('reservation_id'),
                    is_reserved=True
                )
                
                reservation_ids.append(reservation.get('reservation_id'))
                
                logger.info(f"Reserved {quantity} of {sku} for order {order.order_id}")
            
            # Step 5: Check if all items were reserved
            if failed_reservations:
                # Rollback: Release all reservations
                for res_id in reservation_ids:
                    release_inventory(res_id)
                
                order.order_status = 'FAILED'
                order.notes = f"Failed to reserve: {failed_reservations}"
                order.save()
                
                idem_key.status = 'FAILED'
                idem_key.response_data = {
                    'error': 'reservation_failed',
                    'failed_items': failed_reservations
                }
                idem_key.save()
                
                return Response({
                    'error': 'reservation_failed',
                    'message': 'Unable to reserve inventory for all items',
                    'failed_items': failed_reservations
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Step 6: Calculate totals
            order.calculate_totals()
            order.signature = order.generate_signature()
            order.save()
            
            # Step 7: Process payment
            payment_result = process_payment(
                order_id=order.order_id,
                amount=order.order_total,
                customer_email=customer_info['email']
            )
            
            if payment_result['success']:
                # Payment successful
                order.payment_status = 'SUCCESS'
                order.payment_id = payment_result.get('payment_id')
                order.order_status = 'CONFIRMED'
                order.confirmed_at = timezone.now()
                order.save()
                
                # Record status change
                OrderStatusHistory.objects.create(
                    order=order,
                    previous_status='CREATED',
                    new_status='CONFIRMED',
                    reason='Payment successful',
                    metadata={'payment_id': payment_result.get('payment_id')}
                )
                
                # Update idempotency
                idem_key.status = 'COMPLETED'
                idem_key.response_data = OrderSerializer(order).data
                idem_key.save()
                
                # Publish order.confirmed event
                publish_order_event('order.confirmed', {
                    'order_id': order.order_id,
                    'customer_id': order.customer_id,
                    'customer_name': order.customer_name,
                    'customer_email': order.customer_email,
                    'customer_phone': order.customer_phone,
                    'order_total': float(order.order_total),
                    'item_count': order.items.count(),
                    'payment_id': order.payment_id
                })
                
                logger.info(f"Order {order.order_id} confirmed successfully")
                
                return Response({
                    'message': 'Order created and confirmed successfully',
                    'order': OrderSerializer(order).data
                }, status=status.HTTP_201_CREATED)
            else:
                # Payment failed - rollback
                order.payment_status = 'FAILED'
                order.order_status = 'FAILED'
                order.save()
                
                # Release all reservations
                for item in order.items.all():
                    if item.reservation_id:
                        release_inventory(item.reservation_id)
                        item.is_reserved = False
                        item.save()
                
                # Record status change
                OrderStatusHistory.objects.create(
                    order=order,
                    previous_status='CREATED',
                    new_status='FAILED',
                    reason='Payment failed',
                    metadata={'error': payment_result.get('error')}
                )
                
                idem_key.status = 'FAILED'
                idem_key.response_data = {
                    'error': 'payment_failed',
                    'message': payment_result.get('error')
                }
                idem_key.save()
                
                logger.error(f"Order {order.order_id} failed: {payment_result.get('error')}")
                
                return Response({
                    'error': 'payment_failed',
                    'message': payment_result.get('error', 'Payment processing failed'),
                    'order': OrderSerializer(order).data
                }, status=status.HTTP_402_PAYMENT_REQUIRED)
                
    except Exception as e:
        logger.error(f"Error creating order: {str(e)}")
        return Response({
            'error': 'processing_error',
            'message': 'Failed to process order'
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(['GET'])
def get_order(request, order_id):
    """
    GET /v1/orders/{order_id}
    Retrieve order details
    """
    try:
        order = Order.objects.prefetch_related('items').get(order_id=order_id)
        serializer = OrderSerializer(order)
        return Response(serializer.data, status=status.HTTP_200_OK)
    except Order.DoesNotExist:
        return Response({
            'error': 'not_found',
            'message': 'Order not found'
        }, status=status.HTTP_404_NOT_FOUND)


@api_view(['GET'])
def list_orders(request):
    """
    GET /v1/orders
    List all orders with pagination and filters
    """
    queryset = Order.objects.prefetch_related('items').all()
    
    # Apply filters
    customer_id = request.query_params.get('customer_id')
    order_status = request.query_params.get('status')
    payment_status = request.query_params.get('payment_status')
    
    if customer_id:
        queryset = queryset.filter(customer_id=customer_id)
    if order_status:
        queryset = queryset.filter(order_status=order_status)
    if payment_status:
        queryset = queryset.filter(payment_status=payment_status)
    
    # Pagination
    paginator = OrderPagination()
    page = paginator.paginate_queryset(queryset, request)
    
    if page is not None:
        serializer = OrderListSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)
    
    serializer = OrderListSerializer(queryset, many=True)
    return Response(serializer.data, status=status.HTTP_200_OK)


@api_view(['POST'])
def cancel_order(request, order_id):
    """
    POST /v1/orders/{order_id}/cancel
    Cancel an order
    """
    serializer = CancelOrderSerializer(data=request.data)
    
    if not serializer.is_valid():
        return Response({
            'error': 'validation_error',
            'details': serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)
    
    data = serializer.validated_data
    
    try:
        order = Order.objects.get(order_id=order_id)
    except Order.DoesNotExist:
        return Response({
            'error': 'not_found',
            'message': 'Order not found'
        }, status=status.HTTP_404_NOT_FOUND)
    
    # Check if order can be cancelled
    if order.order_status in ['CANCELLED', 'DELIVERED']:
        return Response({
            'error': 'invalid_status',
            'message': f'Cannot cancel order with status {order.order_status}'
        }, status=status.HTTP_400_BAD_REQUEST)
    
    try:
        with transaction.atomic():
            previous_status = order.order_status
            
            # Release inventory reservations
            for item in order.items.all():
                if item.is_reserved and item.reservation_id:
                    release_result = release_inventory(item.reservation_id)
                    if release_result['success']:
                        item.is_reserved = False
                        item.save()
            
            # Update order status
            order.order_status = 'CANCELLED'
            order.cancellation_reason = data['reason']
            order.cancelled_at = timezone.now()
            order.save()
            
            # Record status change
            OrderStatusHistory.objects.create(
                order=order,
                previous_status=previous_status,
                new_status='CANCELLED',
                reason=data['reason']
            )
            
            # Publish order.cancelled event (triggers refund in Payment Service)
            publish_order_event('order.cancelled', {
                'order_id': order.order_id,
                'customer_id': order.customer_id,
                'customer_name': order.customer_name,
                'customer_email': order.customer_email,
                'reason': data['reason'],
                'payment_id': order.payment_id,
                'order_total': float(order.order_total)
            })
            
            logger.info(f"Order {order.order_id} cancelled: {data['reason']}")
            
            return Response({
                'message': 'Order cancelled successfully',
                'order': OrderSerializer(order).data
            }, status=status.HTTP_200_OK)
            
    except Exception as e:
        logger.error(f"Error cancelling order: {str(e)}")
        return Response({
            'error': 'processing_error',
            'message': 'Failed to cancel order'
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(['GET'])
def order_status_history(request, order_id):
    """
    GET /v1/orders/{order_id}/history
    Get order status history
    """
    try:
        order = Order.objects.get(order_id=order_id)
        history = OrderStatusHistory.objects.filter(order=order)
        serializer = OrderStatusHistorySerializer(history, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)
    except Order.DoesNotExist:
        return Response({
            'error': 'not_found',
            'message': 'Order not found'
        }, status=status.HTTP_404_NOT_FOUND)


@api_view(['GET'])
def order_stats(request):
    """
    GET /v1/orders/stats
    Get order statistics
    """
    from django.db.models import Sum, Avg, Count
    
    total_orders = Order.objects.count()
    
    # By status
    by_status = {}
    for status_choice, _ in Order.ORDER_STATUS:
        count = Order.objects.filter(order_status=status_choice).count()
        by_status[status_choice] = count
    
    # Revenue
    total_revenue = Order.objects.filter(
        payment_status='SUCCESS'
    ).aggregate(Sum('order_total'))['order_total__sum'] or Decimal('0.00')
    
    # Average order value
    avg_order = Order.objects.filter(
        payment_status='SUCCESS'
    ).aggregate(Avg('order_total'))['order_total__avg'] or Decimal('0.00')
    
    return Response({
        'total_orders': total_orders,
        'by_status': by_status,
        'total_revenue': float(total_revenue),
        'average_order_value': float(avg_order)
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
def health_check(request):
    """Health check endpoint"""
    return Response({
        'status': 'healthy',
        'service': 'order-service',
        'version': 'v1.0.0'
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
def ready_check(request):
    """Readiness check endpoint"""
    from django.db import connection
    try:
        connection.ensure_connection()
        return Response({
            'status': 'ready',
            'database': 'connected'
        }, status=status.HTTP_200_OK)
    except Exception as e:
        return Response({
            'status': 'not_ready',
            'error': str(e)
        }, status=status.HTTP_503_SERVICE_UNAVAILABLE)