from django.contrib import admin

from apps.pos.models import (
    POSAdvance, POSCashMovement, POSExpense, POSHeldBill, POSQuickItem, POSQuickSaleLine, POSShift, POSTerminal,
)


@admin.register(POSTerminal)
class POSTerminalAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "location", "is_active")
    search_fields = ("code", "name")


@admin.register(POSShift)
class POSShiftAdmin(admin.ModelAdmin):
    list_display = ("terminal", "status", "opened_by", "opened_at", "closed_at",
                    "opening_float", "expected_cash", "counted_cash", "variance")
    list_filter = ("status", "terminal")
    readonly_fields = ("opened_at", "closed_at", "expected_cash", "variance")


@admin.register(POSCashMovement)
class POSCashMovementAdmin(admin.ModelAdmin):
    list_display = ("shift", "movement_type", "amount", "reason", "created_by", "created_at")
    list_filter = ("movement_type",)


@admin.register(POSQuickItem)
class POSQuickItemAdmin(admin.ModelAdmin):
    list_display = ("name", "price", "quantity", "is_active", "created_by", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name",)


@admin.register(POSQuickSaleLine)
class POSQuickSaleLineAdmin(admin.ModelAdmin):
    list_display = ("quick_item", "order", "quantity", "restocked_at", "created_at")
    readonly_fields = ("order", "order_item", "quick_item", "quantity", "restocked_at", "created_at")


@admin.register(POSExpense)
class POSExpenseAdmin(admin.ModelAdmin):
    list_display = ("created_at", "payment_mode", "amount", "remarks", "shift", "created_by", "voided_at")
    list_filter = ("payment_mode",)
    search_fields = ("remarks", "upi_reference")
    readonly_fields = ("cash_movement", "void_movement", "created_at", "voided_at", "voided_by")


@admin.register(POSHeldBill)
class POSHeldBillAdmin(admin.ModelAdmin):
    list_display = ("label", "item_count", "subtotal", "terminal", "created_by", "created_at", "closed_at", "was_discarded")
    list_filter = ("was_discarded", "terminal")
    readonly_fields = [f.name for f in POSHeldBill._meta.fields]

    def has_add_permission(self, request):
        return False


@admin.register(POSAdvance)
class POSAdvanceAdmin(admin.ModelAdmin):
    list_display = ("number", "contact_name", "contact_phone", "amount", "method", "expected_date", "shift", "created_at", "cancelled_at")
    list_filter = ("method",)
    search_fields = ("contact_name", "contact_phone", "upi_reference")
    readonly_fields = [f.name for f in POSAdvance._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
