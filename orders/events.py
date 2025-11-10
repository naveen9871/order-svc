import pika
import json
import logging
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)


def get_rabbitmq_connection():
    """Create RabbitMQ connection"""
    try:
        credentials = pika.PlainCredentials(
            settings.RABBITMQ_USER,
            settings.RABBITMQ_PASSWORD
        )
        parameters = pika.ConnectionParameters(
            host=settings.RABBITMQ_HOST,
            port=settings.RABBITMQ_PORT,
            credentials=credentials,
            heartbeat=600,
            blocked_connection_timeout=300
        )
        return pika.BlockingConnection(parameters)
    except Exception as e:
        logger.error(f"Failed to connect to RabbitMQ: {str(e)}")
        return None


def publish_order_event(event_type, data):
    """
    Publish order events to RabbitMQ
    
    Events:
    - order.confirmed
    - order.cancelled
    - order.delivered
    """
    connection = None
    try:
        connection = get_rabbitmq_connection()
        if not connection:
            logger.error("Cannot publish event - RabbitMQ connection failed")
            return False
        
        channel = connection.channel()
        
        # Declare exchange
        channel.exchange_declare(
            exchange='order_events',
            exchange_type='topic',
            durable=True
        )
        
        # Prepare message
        message = {
            'event_type': event_type,
            'timestamp': timezone.now().isoformat(),
            'data': data
        }
        
        # Publish message
        channel.basic_publish(
            exchange='order_events',
            routing_key=event_type,
            body=json.dumps(message),
            properties=pika.BasicProperties(
                delivery_mode=2,  # Persistent message
                content_type='application/json'
            )
        )
        
        logger.info(f"Published event: {event_type} for order {data.get('order_id')}")
        return True
        
    except Exception as e:
        logger.error(f"Error publishing order event: {str(e)}")
        return False
    finally:
        if connection and not connection.is_closed:
            connection.close()


def consume_payment_events():
    """
    Consume payment events from Payment Service
    - payment.succeeded -> Update order payment status
    - payment.failed -> Update order and release inventory
    """
    connection = None
    try:
        connection = get_rabbitmq_connection()
        if not connection:
            logger.error("Cannot start consumer - RabbitMQ connection failed")
            return
        
        channel = connection.channel()
        
        # Declare exchange
        channel.exchange_declare(
            exchange='payment_events',
            exchange_type='topic',
            durable=True
        )
        
        # Declare queue
        queue_name = 'order_service_payment_events'
        channel.queue_declare(queue=queue_name, durable=True)
        
        # Bind to payment events
        channel.queue_bind(
            exchange='payment_events',
            queue=queue_name,
            routing_key='payment.*'
        )
        
        def callback(ch, method, properties, body):
            try:
                message = json.loads(body)
                event_type = message.get('event_type')
                data = message.get('data', {})
                
                logger.info(f"Received payment event: {event_type}")
                
                if event_type == 'payment.succeeded':
                    handle_payment_success(data)
                elif event_type == 'payment.failed':
                    handle_payment_failure(data)
                
                ch.basic_ack(delivery_tag=method.delivery_tag)
                
            except Exception as e:
                logger.error(f"Error processing payment event: {str(e)}")
                ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        
        channel.basic_qos(prefetch_count=1)
        channel.basic_consume(queue=queue_name, on_message_callback=callback)
        
        logger.info("Started consuming payment events...")
        channel.start_consuming()
        
    except Exception as e:
        logger.error(f"Error consuming payment events: {str(e)}")
    finally:
        if connection and not connection.is_closed:
            connection.close()


def consume_shipment_events():
    """
    Consume shipment events from Shipping Service
    - shipment.delivered -> Update order status to DELIVERED
    """
    connection = None
    try:
        connection = get_rabbitmq_connection()
        if not connection:
            logger.error("Cannot start consumer - RabbitMQ connection failed")
            return
        
        channel = connection.channel()
        
        # Declare exchange
        channel.exchange_declare(
            exchange='shipping_events',
            exchange_type='topic',
            durable=True
        )
        
        # Declare queue
        queue_name = 'order_service_shipment_events'
        channel.queue_declare(queue=queue_name, durable=True)
        
        # Bind to shipment events
        channel.queue_bind(
            exchange='shipping_events',
            queue=queue_name,
            routing_key='shipment.*'
        )
        
        def callback(ch, method, properties, body):
            try:
                message = json.loads(body)
                event_type = message.get('event_type')
                data = message.get('data', {})
                
                logger.info(f"Received shipment event: {event_type}")
                
                if event_type == 'shipment.shipped':
                    handle_shipment_shipped(data)
                elif event_type == 'shipment.delivered':
                    handle_shipment_delivered(data)
                
                ch.basic_ack(delivery_tag=method.delivery_tag)
                
            except Exception as e:
                logger.error(f"Error processing shipment event: {str(e)}")
                ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        
        channel.basic_qos(prefetch_count=1)
        channel.basic_consume(queue=queue_name, on_message_callback=callback)
        
        logger.info("Started consuming shipment events...")
        channel.start_consuming()
        
    except Exception as e:
        logger.error(f"Error consuming shipment events: {str(e)}")
    finally:
        if connection and not connection.is_closed:
            connection.close()


def handle_payment_success(data):
    """Handle successful payment event"""
    from .models import Order, OrderStatusHistory
    from django.db import transaction
    
    order_id = data.get('order_id')
    payment_id = data.get('payment_id')
    
    if not order_id:
        logger.error("Order ID not found in payment success event")
        return
    
    try:
        with transaction.atomic():
            order = Order.objects.get(order_id=order_id)
            
            if order.payment_status != 'SUCCESS':
                previous_status = order.order_status
                
                order.payment_status = 'SUCCESS'
                order.payment_id = payment_id
                order.order_status = 'CONFIRMED'
                order.confirmed_at = timezone.now()
                order.save()
                
                # Record status change
                OrderStatusHistory.objects.create(
                    order=order,
                    previous_status=previous_status,
                    new_status='CONFIRMED',
                    reason='Payment successful',
                    metadata={'payment_id': payment_id}
                )
                
                logger.info(f"Order {order_id} confirmed after payment success")
                
    except Order.DoesNotExist:
        logger.error(f"Order {order_id} not found for payment success event")
    except Exception as e:
        logger.error(f"Error handling payment success: {str(e)}")


def handle_payment_failure(data):
    """Handle failed payment event"""
    from .models import Order, OrderStatusHistory
    from .services import release_inventory
    from django.db import transaction
    
    order_id = data.get('order_id')
    
    if not order_id:
        logger.error("Order ID not found in payment failure event")
        return
    
    try:
        with transaction.atomic():
            order = Order.objects.get(order_id=order_id)
            
            if order.payment_status != 'FAILED':
                previous_status = order.order_status
                
                order.payment_status = 'FAILED'
                order.order_status = 'FAILED'
                order.save()
                
                # Release inventory reservations
                for item in order.items.all():
                    if item.is_reserved and item.reservation_id:
                        release_inventory(item.reservation_id)
                        item.is_reserved = False
                        item.save()
                
                # Record status change
                OrderStatusHistory.objects.create(
                    order=order,
                    previous_status=previous_status,
                    new_status='FAILED',
                    reason='Payment failed',
                    metadata={'error': data.get('reason')}
                )
                
                logger.info(f"Order {order_id} marked as failed after payment failure")
                
    except Order.DoesNotExist:
        logger.error(f"Order {order_id} not found for payment failure event")
    except Exception as e:
        logger.error(f"Error handling payment failure: {str(e)}")


def handle_shipment_shipped(data):
    """Handle shipment shipped event"""
    from .models import Order, OrderStatusHistory
    from django.db import transaction
    
    order_id = data.get('order_id')
    shipment_id = data.get('shipment_id')
    
    if not order_id:
        logger.error("Order ID not found in shipment shipped event")
        return
    
    try:
        with transaction.atomic():
            order = Order.objects.get(order_id=order_id)
            
            if order.order_status not in ['SHIPPED', 'DELIVERED']:
                previous_status = order.order_status
                
                order.order_status = 'SHIPPED'
                order.shipment_id = shipment_id
                order.save()
                
                # Record status change
                OrderStatusHistory.objects.create(
                    order=order,
                    previous_status=previous_status,
                    new_status='SHIPPED',
                    reason='Shipment created',
                    metadata={'shipment_id': shipment_id}
                )
                
                logger.info(f"Order {order_id} marked as shipped")
                
    except Order.DoesNotExist:
        logger.error(f"Order {order_id} not found for shipment shipped event")
    except Exception as e:
        logger.error(f"Error handling shipment shipped: {str(e)}")


def handle_shipment_delivered(data):
    """Handle shipment delivered event"""
    from .models import Order, OrderStatusHistory
    from django.db import transaction
    
    order_id = data.get('order_id')
    
    if not order_id:
        logger.error("Order ID not found in shipment delivered event")
        return
    
    try:
        with transaction.atomic():
            order = Order.objects.get(order_id=order_id)
            
            if order.order_status != 'DELIVERED':
                previous_status = order.order_status
                
                order.order_status = 'DELIVERED'
                order.save()
                
                # Record status change
                OrderStatusHistory.objects.create(
                    order=order,
                    previous_status=previous_status,
                    new_status='DELIVERED',
                    reason='Shipment delivered'
                )
                
                # Publish order.delivered event
                publish_order_event('order.delivered', {
                    'order_id': order.order_id,
                    'customer_id': order.customer_id,
                    'customer_name': order.customer_name,
                    'customer_email': order.customer_email,
                    'customer_phone': order.customer_phone,
                    'delivered_at': timezone.now().isoformat()
                })
                
                logger.info(f"Order {order_id} marked as delivered")
                
    except Order.DoesNotExist:
        logger.error(f"Order {order_id} not found for shipment delivered event")
    except Exception as e:
        logger.error(f"Error handling shipment delivered: {str(e)}")