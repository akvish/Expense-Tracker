from django.urls import path
from . import views

app_name = 'expenses'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('export/csv/', views.export_csv, name='export_csv'),
    path('api/expenses/', views.api_expenses, name='api_expenses'),
    path('api/expenses/<int:expense_id>/', views.api_expense_detail, name='api_expense_detail'),
    path('api/categories/', views.api_categories, name='api_categories'),
    path('api/categories/<int:category_id>/', views.api_category_detail, name='api_category_detail'),
    path('api/cards/', views.api_credit_cards, name='api_credit_cards'),
    path('api/cards/<int:card_id>/', views.api_credit_card_detail, name='api_credit_card_detail'),
    path('api/cards/import-pdf/', views.api_import_pdf_statement, name='api_import_pdf_statement'),
    path('api/cards/import-pdf/confirm/', views.api_import_pdf_confirm, name='api_import_pdf_confirm'),
    path('api/settings/', views.api_settings, name='api_settings'),
]
