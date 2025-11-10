from rest_framework import serializers
from .models import Order, OrderItem, OrderStatusHistory
from decimal import Decimal

class OrderItemSerializer(serializers.ModelSerializer):
    """Serializer for OrderItem"""
    
    class Meta:
        model = OrderItem
        fields = [
            'order_item_id', 'product_id', 'sku', 'product_name', 
            'category', 'unit_price', 'quantity', 'line_total',
            'warehouse', 'is_reserved'
        ]
        read_only_fields = ['order_item_id', 'line_total', 'warehouse', 'is_reserved']


class OrderItemCreateSerializer(serializers.Serializer):
    """Serializer for creating order items"""
    
    product_id = serializers.IntegerField(min_value=1)
    sku = serializers.CharField(max_length=50)
    quantity = serializers.IntegerField(min_value=1)
    
    def validate_quantity(self, value):
        if value < 1:
            raise serializers.ValidationError("Quantity must be at least 1")
        if value > 1000:
            raise serializers.ValidationError("Quantity cannot exceed 1000")
        return value


class OrderSerializer(serializers.ModelSerializer):
    """Serializer for Order with nested items"""
    
    items = OrderItemSerializer(many=True, read_only=True)
    
    class Meta:
        model = Order
        fields = [
            'order_id', 'customer_id', 'customer_name', 'customer_email',
            'customer_phone', 'order_status', 'payment_status', 'subtotal',
            'tax', 'shipping_cost', 'discount', 'order_total', 'items',
            'payment_id', 'shipment_id', 'notes', 'cancellation_reason',
            'created_at', 'updated_at', 'confirmed_at', 'cancelled_at'
        ]
        read_only_fields = [
            'order_id', 'subtotal', 'tax', 'order_total', 'payment_id',
            'shipment_id', 'created_at', 'updated_at', 'confirmed_at', 'cancelled_at'
        ]


class CreateOrderSerializer(serializers.Serializer):
    """Serializer for creating orders"""
    
    customer_id = serializers.IntegerField(min_value=1)
    items = OrderItemCreateSerializer(many=True)
    shipping_cost = serializers.DecimalField(
        max_digits=10, 
        decimal_places=2,
        default=Decimal('0.00'),
        min_value=Decimal('0.00')
    )
    discount = serializers.DecimalField(
        max_digits=10, 
        decimal_places=2,
        default=Decimal('0.00'),
        min_value=Decimal('0.00')
    )
    notes = serializers.CharField(required=False, allow_blank=True)
    idempotency_key = serializers.CharField(max_length=255, required=True)
    
    # Customer info (optional, will be fetched if not provided)
    customer_name = serializers.CharField(max_length=255, required=False)
    customer_email = serializers.EmailField(required=False)
    customer_phone = serializers.CharField(max_length=15, required=False)
    
    def validate_items(self, value):
        """Validate order items"""
        if not value:
            raise serializers.ValidationError("Order must have at least one item")
        if len(value) > 50:
            raise serializers.ValidationError("Order cannot have more than 50 items")
        
        # Check for duplicate SKUs
        skus = [item['sku'] for item in value]
        if len(skus) != len(set(skus)):
            raise serializers.ValidationError("Duplicate SKUs in order items")
        
        return value
    
    def validate_idempotency_key(self, value):
        """Validate idempotency key format"""
        if not value or len(value) < 10:
            raise serializers.ValidationError(
                "Idempotency key must be at least 10 characters"
            )
        return value


class CancelOrderSerializer(serializers.Serializer):
    """Serializer for cancelling orders"""
    
    reason = serializers.CharField(required=False, allow_blank=True, max_length=500)
    idempotency_key = serializers.CharField(max_length=255, required=True)
    
    def validate_reason(self, value):
        if not value:
            return "Customer request"
        return value


class OrderListSerializer(serializers.ModelSerializer):
    """Serializer for listing orders"""
    
    item_count = serializers.SerializerMethodField()
    
    class Meta:
        model = Order
        fields = [
            'order_id', 'customer_id', 'customer_name', 'order_status',
            'payment_status', 'order_total', 'item_count', 'created_at'
        ]
    
    def get_item_count(self, obj):
        return obj.items.count()


class OrderStatusHistorySerializer(serializers.ModelSerializer):
    """Serializer for order status history"""
    
    class Meta:
        model = OrderStatusHistory
        fields = [
            'history_id', 'order_id', 'previous_status', 'new_status',
            'changed_by', 'reason', 'metadata', 'created_at'
        ]
        read_only_fields = ['history_id', 'created_at']


class OrderSummarySerializer(serializers.Serializer):
    """Serializer for order summary response"""
    
    order_id = serializers.IntegerField()
    customer_id = serializers.IntegerField()
    order_status = serializers.CharField()
    payment_status = serializers.CharField()
    order_total = serializers.DecimalField(max_digits=10, decimal_places=2)
    item_count = serializers.IntegerField()
    created_at = serializers.DateTimeField()


class OrderStatsSerializer(serializers.Serializer):
    """Serializer for order statistics"""
    
    total_orders = serializers.IntegerField()
    by_status = serializers.DictField()
    total_revenue = serializers.DecimalField(max_digits=15, decimal_places=2)
    average_order_value = serializers.DecimalField(max_digits=10, decimal_places=2)