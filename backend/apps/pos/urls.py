from django.urls import path

from . import views

app_name = "pos"

urlpatterns = [
    path("terminals/",                    views.TerminalListView.as_view(),   name="terminals"),
    path("terminals/<uuid:terminal_id>/", views.TerminalDetailView.as_view(), name="terminal-detail"),
    path("shifts/current/",               views.CurrentShiftView.as_view(),  name="shift-current"),
    path("shifts/open/",                  views.OpenShiftView.as_view(),     name="shift-open"),
    path("shifts/<uuid:shift_id>/",       views.ShiftDetailView.as_view(),   name="shift-detail"),
    path("shifts/",                       views.ShiftHistoryView.as_view(),  name="shift-history"),
    path("shifts/<uuid:shift_id>/close/", views.CloseShiftView.as_view(),    name="shift-close"),
    path("shifts/<uuid:shift_id>/summary/", views.ShiftSummaryView.as_view(), name="shift-summary"),
    path("shifts/<uuid:shift_id>/cash-movement/", views.CashMovementView.as_view(), name="cash-movement"),
    path("shifts/<uuid:shift_id>/cash-tender/",   views.CashTenderView.as_view(),   name="cash-tender"),
    path("shifts/<uuid:shift_id>/upi-tender/",    views.UpiTenderView.as_view(),    name="upi-tender"),

    path("customers/lookup/",             views.CustomerLookupView.as_view(),    name="customer-lookup"),
    path("customers/<uuid:user_id>/occasions/",
                                          views.CustomerOccasionsView.as_view(), name="customer-occasions"),
    path("quick-items/",                  views.QuickItemListView.as_view(),     name="quick-items"),
    path("quick-items/manage/",           views.QuickItemManageView.as_view(),   name="quick-items-manage"),
    path("quick-items/cleanup/",          views.QuickItemCleanupView.as_view(),  name="quick-items-cleanup"),
    path("quick-items/<uuid:item_id>/",   views.QuickItemDetailView.as_view(),   name="quick-item-detail"),
    path("expenses/",                     views.ExpenseListView.as_view(),       name="expenses"),
    path("expenses/<uuid:expense_id>/void/", views.ExpenseVoidView.as_view(),    name="expense-void"),
    path("catalogue/",                    views.CatalogueSearchView.as_view(),   name="catalogue"),
    path("scan/",                         views.ScanLookupView.as_view(),        name="scan"),
    path("orders/<uuid:order_id>/book/",   views.BookOrderView.as_view(),       name="order-book"),
    path("bookings/",                       views.BookingListView.as_view(),     name="booking-list"),
    path("bookings/<uuid:booking_id>/cancel/", views.BookingCancelView.as_view(), name="booking-cancel"),
    path("catalogue/<uuid:variant_id>/",    views.CatalogueEditView.as_view(),   name="catalogue-edit"),
    path("quote/",                        views.POSQuoteView.as_view(),          name="quote"),
    path("orders/",                       views.POSOrderCreateView.as_view(),    name="order-create"),
    path("orders/part-paid/",             views.PartPaidOrderListView.as_view(), name="part-paid"),
    path("orders/<uuid:order_id>/discount/", views.ManualDiscountView.as_view(), name="manual-discount"),
    path("orders/<uuid:order_id>/void/",  views.VoidSaleView.as_view(),          name="void-sale"),
    path("orders/<uuid:order_id>/upi/",   views.UpiCollectionView.as_view(),     name="upi-collection"),
    path("orders/<uuid:order_id>/payment-state/", views.PaymentStateView.as_view(), name="payment-state"),
    path("sales/",                        views.SalesListView.as_view(),          name="sales"),
    path("orders/<uuid:order_id>/receipt/", views.OrderReceiptView.as_view(),   name="order-receipt"),
    path("photo-handoff/",                views.PhotoHandoffCreateView.as_view(), name="photo-handoff"),
    path("photo-handoff/<uuid:handoff_id>/", views.PhotoHandoffDetailView.as_view(), name="photo-handoff-detail"),
    path("photo-handoff/<uuid:handoff_id>/photos/<uuid:photo_id>/",
                                          views.PhotoHandoffFileView.as_view(),   name="photo-handoff-file"),
    path("snap/<str:token>/",             views.PhotoSnapView.as_view(),          name="photo-snap"),
]
