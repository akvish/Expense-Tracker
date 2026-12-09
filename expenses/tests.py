import io
import json
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from .models import Category, CreditCard, Expense, TrackerSettings


class ExpenseTrackerTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.food = Category.objects.get(name='Food & Dining')
        self.transport = Category.objects.get(name='Transport')

    def test_seeded_defaults_exist_without_budgets(self):
        self.assertGreaterEqual(Category.objects.count(), 9)
        settings_obj = TrackerSettings.get_solo()
        self.assertEqual(settings_obj.currency_code, 'USD')
        self.assertFalse(hasattr(settings_obj, 'overall_monthly_budget'))
        self.assertFalse(hasattr(self.food, 'monthly_budget'))

    def test_dashboard_renders(self):
        resp = self.client.get(reverse('expenses:dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'LedgerFlow')
        self.assertContains(resp, 'Credit Cards')
        self.assertNotContains(resp, 'Monthly Budget Remaining')

    def test_expense_crud_and_filtering(self):
        create_resp = self.client.post(
            reverse('expenses:api_expenses'),
            data=json.dumps({
                'title': 'Weekly Groceries',
                'amount': '84.50',
                'category_id': self.food.id,
                'date': '2026-12-05',
                'payment_method': 'card',
                'notes': 'Fresh market',
                'is_recurring': False,
            }),
            content_type='application/json',
        )
        self.assertEqual(create_resp.status_code, 201)
        exp_id = create_resp.json()['expense']['id']

        self.client.post(
            reverse('expenses:api_expenses'),
            data=json.dumps({
                'title': 'Metro Pass',
                'amount': '45.00',
                'category_id': self.transport.id,
                'date': '2026-12-06',
                'payment_method': 'upi',
                'is_recurring': True,
            }),
            content_type='application/json',
        )

        # Previous month expense
        self.client.post(
            reverse('expenses:api_expenses'),
            data=json.dumps({
                'title': 'November Dinner',
                'amount': '100.00',
                'category_id': self.food.id,
                'date': '2026-11-15',
                'payment_method': 'cash',
            }),
            content_type='application/json',
        )

        list_resp = self.client.get(
            reverse('expenses:api_expenses'),
            {'month': '2026-12'},
        )
        self.assertEqual(list_resp.status_code, 200)
        payload = list_resp.json()
        self.assertEqual(len(payload['expenses']), 2)
        self.assertAlmostEqual(payload['summary']['total_spent'], 129.50)
        self.assertAlmostEqual(payload['summary']['prev_month_total'], 100.00)
        self.assertAlmostEqual(payload['summary']['month_change_pct'], 29.5)

        # Search + recurring filter
        filtered = self.client.get(
            reverse('expenses:api_expenses'),
            {'month': '2026-12', 'q': 'market'},
        )
        self.assertEqual(len(filtered.json()['expenses']), 1)

        rec_filtered = self.client.get(
            reverse('expenses:api_expenses'),
            {'month': '2026-12', 'recurring': 'true'},
        )
        self.assertEqual(len(rec_filtered.json()['expenses']), 1)
        self.assertEqual(rec_filtered.json()['expenses'][0]['title'], 'Metro Pass')

        # All-time aggregation
        all_resp = self.client.get(reverse('expenses:api_expenses'), {'month': 'all'})
        self.assertEqual(all_resp.status_code, 200)
        self.assertAlmostEqual(all_resp.json()['summary']['total_spent'], 229.50)

        # Update & Delete expense
        upd_resp = self.client.put(
            reverse('expenses:api_expense_detail', args=[exp_id]),
            data=json.dumps({
                'title': 'Weekly Groceries Updated',
                'amount': '90.00',
                'category_id': self.food.id,
                'date': '2026-12-05',
                'payment_method': 'cash',
                'notes': 'Updated note',
                'is_recurring': True,
            }),
            content_type='application/json',
        )
        self.assertEqual(upd_resp.status_code, 200)
        self.assertEqual(upd_resp.json()['expense']['title'], 'Weekly Groceries Updated')

        del_resp = self.client.delete(reverse('expenses:api_expense_detail', args=[exp_id]))
        self.assertEqual(del_resp.status_code, 200)
        self.assertFalse(Expense.objects.filter(pk=exp_id).exists())

    def test_credit_card_billing_cycle_calculation(self):
        card_resp = self.client.post(
            reverse('expenses:api_credit_cards') + '?month=2026-12',
            data=json.dumps({
                'name': 'HDFC Millennia',
                'last_four': '4242',
                'billing_cycle_start_day': 15,
                'payment_due_day': 5,
                'color': '#0ea5e9',
            }),
            content_type='application/json',
        )
        self.assertEqual(card_resp.status_code, 201)
        card_data = card_resp.json()['credit_card']
        card_id = card_data['id']
        self.assertEqual(card_data['cycle_start'], '2026-11-15')
        self.assertEqual(card_data['cycle_end'], '2026-12-14')
        self.assertEqual(card_data['payment_due_date'], '2027-01-05')

        # Within Dec cycle (Nov 15 - Dec 14)
        Expense.objects.create(
            title='Flight Ticket',
            amount=Decimal('200.00'),
            category=self.transport,
            credit_card_id=card_id,
            date='2026-11-20',
            payment_method='card',
        )
        Expense.objects.create(
            title='Dinner',
            amount=Decimal('50.00'),
            category=self.food,
            credit_card_id=card_id,
            date='2026-12-05',
            payment_method='card',
        )
        # Next cycle (Dec 15 - Jan 14)
        Expense.objects.create(
            title='Late Dec Shopping',
            amount=Decimal('100.00'),
            category=self.food,
            credit_card_id=card_id,
            date='2026-12-16',
            payment_method='card',
        )
        # Non-card cash expense in Dec
        Expense.objects.create(
            title='Cash Tea',
            amount=Decimal('10.00'),
            category=self.food,
            date='2026-12-07',
            payment_method='cash',
        )

        # Billing cycle mode for 2026-12: 200 + 50 + 10 = 260
        cycle_resp = self.client.get(
            reverse('expenses:api_expenses'),
            {'month': '2026-12', 'basis': 'cycle'},
        )
        self.assertEqual(cycle_resp.status_code, 200)
        summary = cycle_resp.json()['summary']
        self.assertAlmostEqual(summary['total_spent'], 260.0)
        self.assertAlmostEqual(summary['card_cycle_total'], 250.0)

        # Card-filtered cycle mode for 2026-12: 200 + 50 = 250
        card_only = self.client.get(
            reverse('expenses:api_expenses'),
            {'month': '2026-12', 'basis': 'cycle', 'credit_card': card_id},
        )
        self.assertAlmostEqual(card_only.json()['summary']['total_spent'], 250.0)
        self.assertEqual(card_only.json()['summary']['active_cycle_info']['card_name'], 'HDFC Millennia')

        # Calendar mode for 2026-12: 50 + 100 + 10 = 160
        cal_resp = self.client.get(
            reverse('expenses:api_expenses'),
            {'month': '2026-12', 'basis': 'calendar'},
        )
        self.assertAlmostEqual(cal_resp.json()['summary']['total_spent'], 160.0)

        # Update & delete card (expense remains)
        upd = self.client.put(
            reverse('expenses:api_credit_card_detail', args=[card_id]),
            data=json.dumps({
                'name': 'HDFC Regalia',
                'last_four': '9999',
                'billing_cycle_start_day': 10,
                'payment_due_day': 25,
                'color': '#4f46e5',
            }),
            content_type='application/json',
        )
        self.assertEqual(upd.status_code, 200)
        self.assertEqual(upd.json()['credit_card']['payment_due_date'], '2026-12-25')

        del_card = self.client.delete(reverse('expenses:api_credit_card_detail', args=[card_id]))
        self.assertEqual(del_card.status_code, 200)
        self.assertFalse(CreditCard.objects.filter(pk=card_id).exists())
        self.assertEqual(Expense.objects.count(), 4)

    def test_expense_validation_errors(self):
        resp = self.client.post(
            reverse('expenses:api_expenses'),
            data=json.dumps({'title': '', 'amount': '0', 'category_id': 99999}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 400)
        errors = resp.json()['errors']
        self.assertIn('title', errors)
        self.assertIn('amount', errors)
        self.assertIn('category_id', errors)

    def test_category_crud_and_protect(self):
        resp = self.client.post(
            reverse('expenses:api_categories'),
            data=json.dumps({'name': 'Pets', 'color': '#22c55e'}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 201)
        cat_id = resp.json()['category']['id']

        Expense.objects.create(
            title='Pet food',
            amount=Decimal('35.00'),
            category_id=cat_id,
            date='2026-12-04',
        )

        del_blocked = self.client.delete(reverse('expenses:api_category_detail', args=[cat_id]))
        self.assertEqual(del_blocked.status_code, 409)

        upd = self.client.put(
            reverse('expenses:api_category_detail', args=[cat_id]),
            data=json.dumps({'name': 'Pet Care', 'color': '#16a34a'}),
            content_type='application/json',
        )
        self.assertEqual(upd.status_code, 200)
        self.assertEqual(upd.json()['category']['name'], 'Pet Care')

    def test_settings_update_and_csv_export(self):
        resp = self.client.put(
            reverse('expenses:api_settings'),
            data=json.dumps({
                'currency_code': 'INR',
                'currency_symbol': '₹',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['settings']['currency_code'], 'INR')

        Expense.objects.create(
            title='Train Ticket',
            amount=Decimal('450.00'),
            category=self.transport,
            date='2026-12-07',
            notes='Express',
        )
        csv_resp = self.client.get(reverse('expenses:export_csv'), {'month': '2026-12'})
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn('text/csv', csv_resp['Content-Type'])
        content = csv_resp.content.decode('utf-8')
        self.assertIn('Train Ticket', content)
        self.assertIn('450.00', content)

    def _build_encrypted_statement_pdf(self, lines, password):
        writer = PdfWriter()
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({
            NameObject('/Type'): NameObject('/Font'),
            NameObject('/Subtype'): NameObject('/Type1'),
            NameObject('/BaseFont'): NameObject('/Helvetica'),
        })
        font_ref = writer._add_object(font)
        page[NameObject('/Resources')] = DictionaryObject({
            NameObject('/Font'): DictionaryObject({NameObject('/F1'): font_ref}),
        })
        stream_ops = ['BT', '/F1 11 Tf', '50 740 Td']
        for idx, line in enumerate(lines):
            safe = line.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
            if idx > 0:
                stream_ops.append('0 -18 Td')
            stream_ops.append(f'({safe}) Tj')
        stream_ops.append('ET')
        content_stream = DecodedStreamObject()
        content_stream.set_data('\n'.join(stream_ops).encode('latin-1'))
        page[NameObject('/Contents')] = writer._add_object(content_stream)
        if password:
            writer.encrypt(password, algorithm='AES-256')
        buf = io.BytesIO()
        writer.write(buf)
        return buf.getvalue()

    def test_pdf_statement_import_with_card_password(self):
        card_resp = self.client.post(
            reverse('expenses:api_credit_cards'),
            data=json.dumps({
                'name': 'Protected Card',
                'last_four': '8888',
                'billing_cycle_start_day': 15,
                'payment_due_day': 5,
                'statement_password': 'secret123',
                'color': '#4f46e5',
            }),
            content_type='application/json',
        )
        self.assertEqual(card_resp.status_code, 201)
        card_json = card_resp.json()['credit_card']
        self.assertTrue(card_json['has_statement_password'])
        self.assertNotIn('statement_password', card_json)
        card_id = card_json['id']

        pdf_bytes = self._build_encrypted_statement_pdf([
            '20/11/2026 Swiggy Order 1,450.00',
            '05/12/2026 Uber Ride 250.00',
            '06/12/2026 PAYMENT RECEIVED 1,700.00 CR',
        ], password='secret123')

        # Without card (no password) -> fails with needs_password
        no_pw = self.client.post(
            reverse('expenses:api_import_pdf_statement'),
            {'pdf_file': SimpleUploadedFile('stmt.pdf', pdf_bytes, content_type='application/pdf')},
        )
        self.assertEqual(no_pw.status_code, 400)
        self.assertTrue(no_pw.json().get('needs_password'))

        # With saved card password -> succeeds and auto-categorizes
        parsed = self.client.post(
            reverse('expenses:api_import_pdf_statement'),
            {
                'pdf_file': SimpleUploadedFile('stmt.pdf', pdf_bytes, content_type='application/pdf'),
                'credit_card_id': str(card_id),
            },
        )
        self.assertEqual(parsed.status_code, 200)
        txs = parsed.json()['transactions']
        self.assertEqual(len(txs), 3)
        self.assertEqual(txs[0]['title'], 'Swiggy Order')
        self.assertEqual(txs[0]['category_id'], self.food.id)
        self.assertTrue(txs[0]['selected'])
        self.assertEqual(txs[1]['title'], 'Uber Ride')
        self.assertEqual(txs[1]['category_id'], self.transport.id)
        self.assertTrue(txs[1]['selected'])
        self.assertTrue(txs[2]['is_credit'])
        self.assertFalse(txs[2]['selected'])

        # Confirm selected debits -> creates 2 expenses and updates 2026-12 cycle spend
        confirm = self.client.post(
            reverse('expenses:api_import_pdf_confirm'),
            data=json.dumps({
                'credit_card_id': card_id,
                'items': [t for t in txs if t['selected']],
            }),
            content_type='application/json',
        )
        self.assertEqual(confirm.status_code, 201)
        self.assertEqual(confirm.json()['imported_count'], 2)

        cycle_resp = self.client.get(
            reverse('expenses:api_expenses'),
            {'month': '2026-12', 'basis': 'cycle', 'credit_card': card_id},
        )
        self.assertAlmostEqual(cycle_resp.json()['summary']['total_spent'], 1700.0)

        # Clear saved password
        clr = self.client.put(
            reverse('expenses:api_credit_card_detail', args=[card_id]),
            data=json.dumps({
                'name': 'Protected Card',
                'last_four': '8888',
                'billing_cycle_start_day': 15,
                'payment_due_day': 5,
                'clear_statement_password': True,
                'color': '#4f46e5',
            }),
            content_type='application/json',
        )
        self.assertEqual(clr.status_code, 200)
        self.assertFalse(clr.json()['credit_card']['has_statement_password'])

    def test_hdfc_statement_layouts_parsing(self):
        from .pdf_parser import parse_statement_transactions
        from .services import serialize_category

        categories = [serialize_category(c) for c in Category.objects.all()]
        sample_text = '\n'.join([
            '20/11/2026|14:25 SWIGGY BANGALORE C 1,450.00 l',
            '21/11/2026 09:10:00 UBER INDIA + 250.00 12',
            '22/11/2026',
            'AMAZON PAY INDIA',
            '999.00',
            '23/11/2026 null NETBANKING TRANSFER - 2,699.00 Cr',
        ])
        txs = parse_statement_transactions(sample_text, '', categories, self.food.id)
        self.assertEqual(len(txs), 4)
        self.assertEqual(txs[0]['title'], 'SWIGGY BANGALORE')
        self.assertAlmostEqual(txs[0]['amount'], 1450.0)
        self.assertTrue(txs[0]['selected'])

        self.assertEqual(txs[1]['title'], 'UBER INDIA')
        self.assertAlmostEqual(txs[1]['amount'], 250.0)
        self.assertTrue(txs[1]['selected'])

        self.assertEqual(txs[2]['title'], 'AMAZON PAY INDIA')
        self.assertAlmostEqual(txs[2]['amount'], 999.0)
        self.assertTrue(txs[2]['selected'])

        self.assertTrue(txs[3]['is_credit'])
        self.assertFalse(txs[3]['is_refund'])
        self.assertAlmostEqual(txs[3]['amount'], -2699.0)
        self.assertFalse(txs[3]['selected'])

    def test_refund_transactions_have_negative_amounts_and_reduce_spend(self):
        card = CreditCard.objects.create(
            name='Refund Test Card',
            last_four='7777',
            billing_cycle_start_day=15,
            payment_due_day=5,
        )
        pdf_bytes = self._build_encrypted_statement_pdf([
            '20/11/2026 SWIGGY ORDER 1,000.00',
            '22/11/2026 SWIGGY REFUND 250.00 CR',
            '23/11/2026 AMAZON CASHBACK 50.00',
            '24/11/2026 BBPS PAYMENT RECEIVED 700.00 CR',
        ], password='')

        parsed = self.client.post(
            reverse('expenses:api_import_pdf_statement'),
            {
                'pdf_file': SimpleUploadedFile('refunds.pdf', pdf_bytes, content_type='application/pdf'),
                'credit_card_id': str(card.id),
            },
        )
        self.assertEqual(parsed.status_code, 200)
        txs = parsed.json()['transactions']
        self.assertEqual(len(txs), 4)

        self.assertAlmostEqual(txs[0]['amount'], 1000.0)
        self.assertTrue(txs[0]['selected'])

        self.assertTrue(txs[1]['is_refund'])
        self.assertAlmostEqual(txs[1]['amount'], -250.0)
        self.assertTrue(txs[1]['selected'])

        self.assertTrue(txs[2]['is_refund'])
        self.assertAlmostEqual(txs[2]['amount'], -50.0)
        self.assertTrue(txs[2]['selected'])

        self.assertFalse(txs[3]['is_refund'])
        self.assertAlmostEqual(txs[3]['amount'], -700.0)
        self.assertFalse(txs[3]['selected'])

        confirm = self.client.post(
            reverse('expenses:api_import_pdf_confirm'),
            data=json.dumps({
                'credit_card_id': card.id,
                'items': [t for t in txs if t['selected']],
            }),
            content_type='application/json',
        )
        self.assertEqual(confirm.status_code, 201)
        self.assertEqual(confirm.json()['imported_count'], 3)

        cycle_resp = self.client.get(
            reverse('expenses:api_expenses'),
            {'month': '2026-12', 'basis': 'cycle', 'credit_card': card.id},
        )
        self.assertEqual(cycle_resp.status_code, 200)
        # 1000 - 250 - 50 = 700 net monthly spend
        self.assertAlmostEqual(cycle_resp.json()['summary']['total_spent'], 700.0)

    def test_icici_spaced_commas_dash_placeholders_and_default_preference(self):
        from .pdf_parser import parse_statement_transactions
        from .services import serialize_category

        categories = [serialize_category(c) for c in Category.objects.all()]
        default_text = '\n'.join([
            '20/11/2026 98765432101 SWIGGY BANGALORE - 450.00',
            '21/11/2026 98765432102 AMAZON INDIA - - 1,23,456.78',
            '22/11/2026 98765432103 OPENAI USD 20.00',
            '1,720.00',
            '23/11/2026 98765432104 ZOMATO REFUND -250.00',
        ])
        layout_text = '\n'.join([
            '20/11/2026 98765432101 SWIGGY BANGALORE - 450.00',
            '21/11/2026 98765432102 AMAZON INDIA - - 1, 23, 456.78',
            '22/11/2026 98765432103 OPENAI USD 20.00 1, 720.00',
            '23/11/2026 98765432104 ZOMATO REFUND -250.00',
        ])
        txs = parse_statement_transactions(default_text, layout_text, categories, self.food.id)
        self.assertEqual(len(txs), 4)
        self.assertAlmostEqual(txs[0]['amount'], 450.0)
        self.assertFalse(txs[0]['is_refund'])
        self.assertAlmostEqual(txs[1]['amount'], 123456.78)
        self.assertAlmostEqual(txs[2]['amount'], 1720.0)
        self.assertAlmostEqual(txs[3]['amount'], -250.0)
        self.assertTrue(txs[3]['is_refund'])

        # Also ensure layout_text alone with spaced commas still parses full amount
        txs_layout = parse_statement_transactions('', layout_text, categories, self.food.id)
        self.assertAlmostEqual(txs_layout[1]['amount'], 123456.78)
        self.assertAlmostEqual(txs_layout[2]['amount'], 1720.0)

    def test_icici_combined_multi_card_statement_parsing(self):
        c1 = CreditCard.objects.create(
            name='ICICI Coral',
            last_four='1234',
            billing_cycle_start_day=15,
            payment_due_day=5,
        )
        c2 = CreditCard.objects.create(
            name='ICICI Amazon Pay',
            last_four='5678',
            billing_cycle_start_day=15,
            payment_due_day=5,
        )

        pdf_bytes = self._build_encrypted_statement_pdf([
            'Card Number : 4375 XXXX XXXX 1234',
            '20/11/2026 98765432101 SWIGGY BANGALORE IN 12 450.00',
            '98765432102 21/11/2026 UBER INDIA 250.00 -',
            'Card ending 5678',
            '4375XXXXXXXX5678 22/11/2026 AMAZON.IN MUMBAI 1,999.00 NA',
            '23/11/2026 98765432104 BBPS PAYMENT RECEIVED 2,699.00 CR',
        ], password='')

        parsed = self.client.post(
            reverse('expenses:api_import_pdf_statement'),
            {'pdf_file': SimpleUploadedFile('icici_combined.pdf', pdf_bytes, content_type='application/pdf')},
        )
        self.assertEqual(parsed.status_code, 200)
        txs = parsed.json()['transactions']
        self.assertEqual(len(txs), 4)
        self.assertEqual(txs[0]['credit_card_id'], c1.id)
        self.assertEqual(txs[0]['title'], 'SWIGGY BANGALORE IN')
        self.assertAlmostEqual(txs[0]['amount'], 450.0)

        self.assertEqual(txs[1]['credit_card_id'], c1.id)
        self.assertEqual(txs[1]['title'], 'UBER INDIA')
        self.assertAlmostEqual(txs[1]['amount'], 250.0)

        self.assertEqual(txs[2]['credit_card_id'], c2.id)
        self.assertEqual(txs[2]['title'], 'AMAZON.IN MUMBAI')
        self.assertAlmostEqual(txs[2]['amount'], 1999.0)

        self.assertEqual(txs[3]['credit_card_id'], c2.id)
        self.assertTrue(txs[3]['is_credit'])
        self.assertFalse(txs[3]['is_refund'])
        self.assertAlmostEqual(txs[3]['amount'], -2699.0)
        self.assertFalse(txs[3]['selected'])

        confirm = self.client.post(
            reverse('expenses:api_import_pdf_confirm'),
            data=json.dumps({'items': [t for t in txs if t['selected']]}),
            content_type='application/json',
        )
        self.assertEqual(confirm.status_code, 201)
        self.assertEqual(confirm.json()['imported_count'], 3)
        self.assertEqual(Expense.objects.filter(credit_card=c1).count(), 2)
        self.assertEqual(Expense.objects.filter(credit_card=c2).count(), 1)

    def test_icici_vartaset2_and_invisible_decoy_layer_parsing(self):
        c1 = CreditCard.objects.create(
            name='Sapphiro Amex',
            last_four='6007',
            billing_cycle_start_day=24,
            payment_due_day=11,
        )
        c2 = CreditCard.objects.create(
            name='Sapphiro RuPay',
            last_four='4000',
            billing_cycle_start_day=24,
            payment_due_day=11,
        )

        writer = PdfWriter()
        page = writer.add_blank_page(width=612, height=792)
        f_normal = DictionaryObject({
            NameObject('/Type'): NameObject('/Font'),
            NameObject('/Subtype'): NameObject('/Type1'),
            NameObject('/BaseFont'): NameObject('/Mulish-SemiBold'),
        })
        f_varta = DictionaryObject({
            NameObject('/Type'): NameObject('/Font'),
            NameObject('/Subtype'): NameObject('/Type1'),
            NameObject('/BaseFont'): NameObject('/VartaSet2'),
        })
        page[NameObject('/Resources')] = DictionaryObject({
            NameObject('/Font'): DictionaryObject({
                NameObject('/F'): writer._add_object(f_normal),
                NameObject('/F1'): writer._add_object(f_varta),
            }),
        })
        stream_ops = [
            # Invisible 3 Tr decoy layer with scaled-down (÷ 1.2) amounts
            'q',
            '3 Tr',
            'BT',
            '/F 6 Tf',
            '50 740 Td',
            '(3747XXXXXXXX6007) Tj',
            '0 -14 Td (21/11/2026 14619946148 Razorpay*ZOMATO Gurugram IN 9 404.69) Tj',
            '0 -14 Td (6528XXXXXXXX4000) Tj',
            '0 -14 Td (22/11/2026 14622318077 UPI-162814391818-Thalasse ry cafe IN 0 33.33) Tj',
            'ET',
            'Q',
            # Visible layer using VartaSet2 substitution font for amounts
            'BT',
            '/F 6 Tf',
            '50 740 Td',
            '(3747XXXXXXXX6007) Tj',
            '0 -14 Td (21/11/2026 14619946148 Razorpay*ZOMATO Gurugram IN 9 ) Tj',
            '/F1 6 Tf (KOL.MJ) Tj',
            '/F 6 Tf',
            '0 -14 Td (6528XXXXXXXX4000) Tj',
            '0 -14 Td (22/11/2026 14622318077 UPI-162814391818-Thalasse ry cafe IN 0 ) Tj',
            '/F1 6 Tf (KQ.QQ) Tj',
            '/F 6 Tf',
            '0 -14 Td (22/11/2026 14622236570 UPI-160312487631-HOUSE OF KONKAN IN 24 ) Tj',
            '/F1 6 Tf [(H,IHO.QQ)] TJ',
            'ET',
        ]
        content_stream = DecodedStreamObject()
        content_stream.set_data('\n'.join(stream_ops).encode('latin-1'))
        page[NameObject('/Contents')] = writer._add_object(content_stream)
        buf = io.BytesIO()
        writer.write(buf)

        parsed = self.client.post(
            reverse('expenses:api_import_pdf_statement'),
            {'pdf_file': SimpleUploadedFile('sapphiro.pdf', buf.getvalue(), content_type='application/pdf')},
        )
        self.assertEqual(parsed.status_code, 200)
        txs = parsed.json()['transactions']
        self.assertEqual(len(txs), 3)
        self.assertEqual(txs[0]['credit_card_id'], c1.id)
        self.assertAlmostEqual(txs[0]['amount'], 485.63)
        self.assertEqual(txs[1]['credit_card_id'], c2.id)
        self.assertEqual(txs[1]['title'], 'UPI-162814391818-Thalasse ry cafe IN')
        self.assertAlmostEqual(txs[1]['amount'], 40.00)
        self.assertEqual(txs[2]['credit_card_id'], c2.id)
        self.assertAlmostEqual(txs[2]['amount'], 1218.00)

    def test_ocr_only_invisible_text_layer_is_preserved(self):
        writer = PdfWriter()
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({
            NameObject('/Type'): NameObject('/Font'),
            NameObject('/Subtype'): NameObject('/Type1'),
            NameObject('/BaseFont'): NameObject('/Helvetica'),
        })
        page[NameObject('/Resources')] = DictionaryObject({
            NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)}),
        })
        content_stream = DecodedStreamObject()
        content_stream.set_data(
            b'q\n3 Tr\nBT\n/F1 11 Tf\n50 740 Td\n(22/11/2026 CAFE COFFEE DAY 120.00) Tj\nET\nQ'
        )
        page[NameObject('/Contents')] = writer._add_object(content_stream)
        buf = io.BytesIO()
        writer.write(buf)

        parsed = self.client.post(
            reverse('expenses:api_import_pdf_statement'),
            {'pdf_file': SimpleUploadedFile('ocr_only.pdf', buf.getvalue(), content_type='application/pdf')},
        )
        self.assertEqual(parsed.status_code, 200)
        txs = parsed.json()['transactions']
        self.assertEqual(len(txs), 1)
        self.assertAlmostEqual(txs[0]['amount'], 120.00)
