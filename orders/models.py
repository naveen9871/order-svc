from django.db import models
from django.core.validators import MinValueValidator
from decimal import Decimal
import uuid

class Order(models.Model):
    """Order model for managing customer orders"""
    
    ORDER_STATUS = [
        ('CREATED', 'Created'),
        ('PENDING_PAYMENT', 'Pending Payment'),
        ('CONFIRMED', 'Confirmed'),
        ('PROCESSING', 'Processing'),
        ('SHIPPED', 'Shipped'),
        ('DELIVERED', 'Delivered'),
        ('CANCELLED', 'Cancelled'),
        ('FAILED', 'Failed'),
    ]
    
    PAYMENT_STATUS = [
        ('PENDING', 'Pending'),
        ('SUCCESS', 'Success'),
        ('FAILED', 'Failed'),
        ('REFUNDED', 'Refunded'),
    ]
    
    order_id = models.AutoField(primary_key=True)
    customer_id = models.IntegerField(db_index=True)
    
    # Customer info (denormalized for read performance)
    customer_name = models.CharField(max_length=255, null=True, blank=True)
    customer_email = models.EmailField(null=True, blank=True)
    customer_phone = models.CharField(max_length=15, null=True, blank=True)
    
    # Order status
    order_status = models.CharField(max_length=20, choices=ORDER_STATUS, default='CREATED')
    payment_status = models.CharField(max_length=20, choices=PAYMENT_STATUS, default='PENDING')
    
    # Financial info
    subtotal = models.DecimalField(
        max_digits=10, 
        decimal_places=2,
        default=Decimal('0.00')
    )
    tax = models.DecimalField(
        max_digits=10, 
        decimal_places=2,
        default=Decimal('0.00')
    )
    shipping_cost = models.DecimalField(
        max_digits=10, 
        decimal_places=2,
        default=Decimal('0.00')
    )
    discount = models.DecimalField(
        max_digits=10, 
        decimal_places=2,
        default=Decimal('0.00')
    )
    order_total = models.DecimalField(
        max_digits=10, 
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))]
    )
    
    # Metadata
    notes = models.TextField(null=True, blank=True)
    cancellation_reason = models.TextField(null=True, blank=True)
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    
    # External references
    payment_id = models.IntegerField(null=True, blank=True)
    shipment_id = models.IntegerField(null=True, blank=True)
    
    # Signature for tamper detection
    signature = models.CharField(max_length=64, null=True, blank=True)
    
    class Meta:
        db_table = 'orders'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['customer_id', 'order_status']),
            models.Index(fields=['order_status', 'payment_status']),
            models.Index(fields=['created_at']),
        ]
    
    def __str__(self):
        return f"Order {self.order_id} - {self.customer_name} - {self.order_status}"
    
    def calculate_totals(self):
        """Calculate order totals from order items"""
        items = self.items.all()
        self.subtotal = sum(item.line_total for item in items)
        self.tax = self.subtotal * Decimal('0.05')  # 5% tax
        self.order_total = self.subtotal + self.tax + self.shipping_cost - self.discount
        
    def generate_signature(self):
        """Generate signature for order integrity"""
        import hashlib
        data = f"{self.order_id}{self.subtotal}{self.tax}{self.shipping_cost}{self.discount}{self.order_total}"
        return hashlib.sha256(data.encode()).hexdigest()


class OrderItem(models.Model):
    """Order items - individual products in an order"""
    
    order_item_id = models.AutoField(primary_key=True)
    order = models.ForeignKey(
        Order, 
        on_delete=models.CASCADE, 
        related_name='items'
    )
    
    # Product info (denormalized from Catalog Service)
    product_id = models.IntegerField(db_index=True)
    sku = models.CharField(max_length=50)
    product_name = models.CharField(max_length=255, null=True, blank=True)
    category = models.CharField(max_length=100, null=True, blank=True)
    
    # Pricing
    unit_price = models.DecimalField(
        max_digits=10, 
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))]
    )
    quantity = models.IntegerField(
        validators=[MinValueValidator(1)]
    )
    line_total = models.DecimalField(
        max_digits=10, 
        decimal_places=2,
        default=Decimal('0.00')
    )
    
    # Inventory tracking
    warehouse = models.CharField(max_length=20, null=True, blank=True)
    reservation_id = models.CharField(max_length=100, null=True, blank=True)
    is_reserved = models.BooleanField(default=False)
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'order_items'
        indexes = [
            models.Index(fields=['order', 'product_id']),
            models.Index(fields=['sku']),
        ]
    
    def __str__(self):
        return f"OrderItem {self.order_item_id} - {self.sku} x {self.quantity}"
    
    def calculate_line_total(self):
        """Calculate line total"""
        self.line_total = self.unit_price * self.quantity
        return self.line_total
    
    def save(self, *args, **kwargs):
        if not self.line_total or self.line_total == 0:
            self.calculate_line_total()
        super().save(*args, **kwargs)


class IdempotencyKey(models.Model):
    """Track idempotency keys for order creation"""
    
    key = models.CharField(max_length=255, unique=True, primary_key=True)
    order = models.ForeignKey(
        Order, 
        on_delete=models.CASCADE, 
        related_name='idempotency_keys',
        null=True,
        blank=True
    )
    request_data = models.JSONField()
    response_data = models.JSONField(null=True, blank=True)
    status = models.CharField(max_length=20, default='PROCESSING')
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    
    class Meta:
        db_table = 'order_idempotency_keys'
        indexes = [
            models.Index(fields=['expires_at']),
        ]
    
    def __str__(self):
        return f"IdempotencyKey: {self.key}"


class OrderStatusHistory(models.Model):
    """Track order status changes for audit trail"""
    
    history_id = models.AutoField(primary_key=True)
    order = models.ForeignKey(
        Order, 
        on_delete=models.CASCADE, 
        related_name='status_history'
    )
    previous_status = models.CharField(max_length=20)
    new_status = models.CharField(max_length=20)
    changed_by = models.CharField(max_length=100, default='system')
    reason = models.TextField(null=True, blank=True)
    metadata = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        db_table = 'order_status_history'
        ordering = ['-created_at']
    
    def __str__(self):
        return f"Order {self.order_id}: {self.previous_status} -> {self.new_status}"