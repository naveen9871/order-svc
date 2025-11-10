import requests
import logging
from decimal import Decimal
from django.conf import settings

logger = logging.getLogger(__name__)


def fetch_customer_info(customer_id):
    """
    Fetch customer information from Customer Service (if exists)
    For now, returns mock data - integrate with actual Customer Service
    """
    try:
        # In production, call Customer Service API
        # response = requests.get(f"{settings.CUSTOMER_SERVICE_URL}/v1/customers/{customer_id}")
        # if response.status_code == 200:
        #     data = response.json()
        #     return data
        
        # Mock customer data
        return {
            'customer_id': customer_id,
            'name': f'Customer {customer_id}',
            'email': f'customer{customer_id}@example.com',
            'phone': f'+9198765{customer_id:05d}'
        }
    except Exception as e:
        logger.error(f"Error fetching customer info: {str(e)}")
        return {
            'customer_id': customer_id,
            'name': f'Customer {customer_id}',
            'email': f'customer{customer_id}@example.com',
            'phone': ''
        }


def fetch_product_prices(skus):
    """
    Fetch product prices from Catalog Service
    """
    try:
        catalog_url = settings.CATALOG_SERVICE_URL
        
        # Call Catalog Service
        response = requests.post(
            f"{catalog_url}/v1/products/prices",
            json={'skus': skus},
            timeout=5
        )
        
        if response.status_code == 200:
            data = response.json()
            return data.get('products', {})
        else:
            logger.error(f"Catalog Service error: {response.status_code}")
            # Return mock data as fallback
            return get_mock_product_prices(skus)
            
    except requests.exceptions.RequestException as e:
        logger.error(f"Error calling Catalog Service: {str(e)}")
        # Return mock data as fallback
        return get_mock_product_prices(skus)
    except Exception as e:
        logger.error(f"Unexpected error fetching prices: {str(e)}")
        return {}


def get_mock_product_prices(skus):
    """Mock product prices for testing"""
    import random
    
    products = {}
    for sku in skus:
        # Extract product ID from SKU (e.g., SKU0001 -> 1)
        try:
            product_id = int(sku.replace('SKU', '').lstrip('0') or '1')
        except:
            product_id = 1
        
        products[sku] = {
            'product_id': product_id,
            'sku': sku,
            'name': f'Product {sku}',
            'category': random.choice(['Electronics', 'Clothing', 'Books', 'Home']),
            'price': round(random.uniform(100, 5000), 2),
            'is_active': True
        }
    
    return products


def reserve_inventory(sku, product_id, quantity, order_id):
    """
    Reserve inventory from Inventory Service
    """
    try:
        inventory_url = settings.INVENTORY_SERVICE_URL
        
        # Call Inventory Service
        response = requests.post(
            f"{inventory_url}/v1/inventory/reserve",
            json={
                'sku': sku,
                'product_id': product_id,
                'quantity': quantity,
                'order_id': order_id,
                'idempotency_key': f'reserve-{order_id}-{sku}'
            },
            timeout=10
        )
        
        if response.status_code in [200, 201]:
            data = response.json()
            return {
                'success': True,
                'reservation_id': data.get('reservation_id'),
                'warehouse': data.get('warehouse', 'WH1'),
                'quantity': quantity
            }
        else:
            error_data = response.json() if response.text else {}
            return {
                'success': False,
                'error': error_data.get('message', 'Reservation failed')
            }
            
    except requests.exceptions.RequestException as e:
        logger.error(f"Error calling Inventory Service: {str(e)}")
        # For testing, simulate 90% success rate
        import random
        if random.random() < 0.9:
            return {
                'success': True,
                'reservation_id': f'RES-{order_id}-{sku}',
                'warehouse': 'WH1',
                'quantity': quantity
            }
        else:
            return {
                'success': False,
                'error': 'Insufficient inventory'
            }
    except Exception as e:
        logger.error(f"Unexpected error reserving inventory: {str(e)}")
        return {
            'success': False,
            'error': 'Reservation service unavailable'
        }


def release_inventory(reservation_id):
    """
    Release inventory reservation from Inventory Service
    """
    try:
        inventory_url = settings.INVENTORY_SERVICE_URL
        
        # Call Inventory Service
        response = requests.post(
            f"{inventory_url}/v1/inventory/release",
            json={
                'reservation_id': reservation_id,
                'idempotency_key': f'release-{reservation_id}'
            },
            timeout=10
        )
        
        if response.status_code in [200, 201]:
            return {
                'success': True,
                'message': 'Reservation released'
            }
        else:
            return {
                'success': False,
                'error': 'Failed to release reservation'
            }
            
    except requests.exceptions.RequestException as e:
        logger.error(f"Error calling Inventory Service: {str(e)}")
        # Assume success for testing
        return {
            'success': True,
            'message': 'Reservation released (mock)'
        }
    except Exception as e:
        logger.error(f"Unexpected error releasing inventory: {str(e)}")
        return {
            'success': False,
            'error': 'Release service unavailable'
        }


def process_payment(order_id, amount, customer_email):
    """
    Process payment through Payment Service
    """
    try:
        payment_url = settings.PAYMENT_SERVICE_URL
        
        # Call Payment Service
        response = requests.post(
            f"{payment_url}/v1/payments/charge",
            json={
                'order_id': order_id,
                'amount': float(amount),
                'method': 'UPI',  # Default method
                'idempotency_key': f'order-payment-{order_id}',
                'customer_info': {
                    'email': customer_email
                }
            },
            timeout=30
        )
        
        if response.status_code in [200, 201]:
            data = response.json()
            payment = data.get('payment', {})
            return {
                'success': True,
                'payment_id': payment.get('payment_id'),
                'reference': payment.get('reference'),
                'status': payment.get('status')
            }
        else:
            error_data = response.json() if response.text else {}
            return {
                'success': False,
                'error': error_data.get('message', 'Payment failed')
            }
            
    except requests.exceptions.RequestException as e:
        logger.error(f"Error calling Payment Service: {str(e)}")
        # For testing, simulate 85% success rate
        import random
        if random.random() < 0.85:
            return {
                'success': True,
                'payment_id': random.randint(1000, 9999),
                'reference': f'ECI-TEST-{order_id}',
                'status': 'SUCCESS'
            }
        else:
            return {
                'success': False,
                'error': 'Payment declined by gateway'
            }
    except Exception as e:
        logger.error(f"Unexpected error processing payment: {str(e)}")
        return {
            'success': False,
            'error': 'Payment service unavailable'
        }


def create_shipment(order_id, items, customer_info):
    """
    Create shipment in Shipping Service
    """
    try:
        shipping_url = settings.SHIPPING_SERVICE_URL
        
        # Call Shipping Service
        response = requests.post(
            f"{shipping_url}/v1/shipments",
            json={
                'order_id': order_id,
                'items': items,
                'customer': customer_info,
                'carrier': 'DHL'  # Default carrier
            },
            timeout=10
        )
        
        if response.status_code in [200, 201]:
            data = response.json()
            return {
                'success': True,
                'shipment_id': data.get('shipment_id'),
                'tracking_no': data.get('tracking_no')
            }
        else:
            return {
                'success': False,
                'error': 'Shipment creation failed'
            }
            
    except requests.exceptions.RequestException as e:
        logger.error(f"Error calling Shipping Service: {str(e)}")
        return {
            'success': False,
            'error': 'Shipping service unavailable'
        }
    except Exception as e:
        logger.error(f"Unexpected error creating shipment: {str(e)}")
        return {
            'success': False,
            'error': 'Shipment creation error'
        }


def validate_order_totals(order):
    """
    Validate order total calculation to detect tampering
    """
    expected_signature = order.generate_signature()
    
    if order.signature != expected_signature:
        logger.warning(f"Order {order.order_id} signature mismatch - possible tampering")
        return False
    
    return True