from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from common.models import Category, Order, OrderBlockedDate, Product
from account.models import Profile
from common.models import System
from rentalution.context_processors import get_transaction_notification_payload
from transaction.forms import RentalEnquiryForm
from transaction.models import PaymentAttempt, Transaction, TransactionFeedback, TransactionMessage, WorkflowEvent
from transaction.tasks import (
	async_resolve_deposit_hold,
    auto_cancel_overdue_first_day_bookings,
    auto_close_feedback_windows,
    escalate_overdue_disputes,
    process_uncontested_overdue_returns,
    send_pending_action_reminders,
    send_transaction_message_email,
)


class ProductSearchTests(TestCase):

	def setUp(self):
		self.user = User.objects.create_user(username='product-searcher', password='x')
		self.client.force_login(self.user)
		self.root_category = Category.objects.create(title='Top')
		self.top_category = Category.objects.create(title='Tools', parent_category=self.root_category)
		self.second_level_category = Category.objects.create(
			title='Power tools', parent_category=self.top_category,
		)
		self.leaf_category = Category.objects.create(
			title='Cordless drills', parent_category=self.second_level_category,
		)
		self.product = Product.objects.create(category_id=self.leaf_category, name='Cordless drill')

	def test_category_search_includes_all_descendants(self):
		response = self.client.get(
			reverse('transaction:product_search_ajax'),
			{'category': self.top_category.id},
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual([row['id'] for row in response.json()['results']], [self.product.id])

	def test_list_item_uses_the_top_taxonomy_root(self):
		other_root = Category.objects.create(title='Camping')

		response = self.client.get(reverse('transaction:list_item'))

		self.assertEqual(response.status_code, 200)
		self.assertEqual(
			list(response.context['categories'].values_list('id', flat=True)),
			[self.top_category.id],
		)


@override_settings(MOBILE_VERIFICATION_ENABLED=False)
class TransactionDepositPolicyTests(TestCase):
	def setUp(self):
		self.category = Category.objects.create(title='Deposit policy')
		self.product = Product.objects.create(category_id=self.category, name='Policy Product')
		self.lender = User.objects.create_user(username='policy-lender', email='policy-lender@example.com', password='x')
		self.renter = User.objects.create_user(username='policy-renter', email='policy-renter@example.com', password='x')
		self.order = Order.objects.create(
			product=self.product,
			user=self.lender,
			direction=Order.TO_LET,
			expiry_date=timezone.now() + timedelta(days=90),
			status=Order.ACTIVE,
			price=20,
			deposit=50,
			postcode='SW1A1AA',
			max_rental_days=90,
		)

	def _create_txn(self, start_offset, end_offset):
		start = timezone.localdate() + timedelta(days=start_offset)
		end = timezone.localdate() + timedelta(days=end_offset)
		return Transaction.objects.create(
			user_passive=self.lender,
			user_aggressive=self.renter,
			order_passive=self.order,
			product=self.product,
			transaction_status=Transaction.RENTAL_AGREED,
			prev_transaction_status=Transaction.RENTAL_ENQUIRY,
			rental_start_date=start,
			rental_end_date=end,
			price=20,
			deposit=50,
			current_spot_value=100,
			price_as_pct_spot_value=20,
		)

	def test_deposit_handling_uses_three_duration_tiers(self):
		short_txn = self._create_txn(1, 6)
		standard_txn = self._create_txn(1, 7)
		long_txn = self._create_txn(1, 31)

		self.assertEqual(short_txn.calculate_deposit_handling(), Transaction.DEPOSIT_HELD)
		self.assertEqual(standard_txn.calculate_deposit_handling(), Transaction.DEPOSIT_HELD_AND_RETURNED)
		self.assertEqual(long_txn.calculate_deposit_handling(), Transaction.DEPOSIT_TAKEN_AND_HELD)

	@override_settings(LONG_TERM_RENTALS_ENABLED=True)
	def test_rental_enquiry_caps_duration_at_89_inclusive_days(self):
		start = timezone.localdate() + timedelta(days=1)
		allowed = RentalEnquiryForm(data={
			'rental_start_date': start.isoformat(),
			'rental_end_date': (start + timedelta(days=88)).isoformat(),
		}, max_rental_days=90)
		too_long = RentalEnquiryForm(data={
			'rental_start_date': start.isoformat(),
			'rental_end_date': (start + timedelta(days=89)).isoformat(),
		}, max_rental_days=90)

		self.assertTrue(allowed.is_valid(), allowed.errors)
		self.assertFalse(too_long.is_valid())
		self.assertIn('89 days', str(too_long.errors))

	def test_disabled_long_term_rentals_caps_enquiry_at_30_days(self):
		start = timezone.localdate() + timedelta(days=1)
		allowed = RentalEnquiryForm(data={
			'rental_start_date': start.isoformat(),
			'rental_end_date': (start + timedelta(days=29)).isoformat(),
		}, max_rental_days=90)
		too_long = RentalEnquiryForm(data={
			'rental_start_date': start.isoformat(),
			'rental_end_date': (start + timedelta(days=30)).isoformat(),
		}, max_rental_days=90)

		self.assertTrue(allowed.is_valid(), allowed.errors)
		self.assertFalse(too_long.is_valid())
		self.assertIn('30 days', str(too_long.errors))

		self.assertEqual(self._create_txn(1, 30).validate_rental_length(), [])
		self.assertIn(
			'Rentals cannot exceed 30 days.',
			self._create_txn(1, 31).validate_rental_length(),
		)

	@override_settings(LONG_TERM_RENTALS_ENABLED=True)
	def test_transaction_validation_caps_duration_at_89_inclusive_days(self):
		allowed = self._create_txn(1, 89)
		too_long = self._create_txn(1, 90)

		self.assertEqual(allowed.validate_rental_length(), [])
		self.assertIn('Rentals cannot exceed 89 days.', too_long.validate_rental_length())

	def test_disabled_long_term_rentals_caps_duration_at_30_days(self):
		start = timezone.localdate() + timedelta(days=1)
		allowed = RentalEnquiryForm(data={
			'rental_start_date': start.isoformat(),
			'rental_end_date': (start + timedelta(days=29)).isoformat(),
		}, max_rental_days=90)
		too_long = RentalEnquiryForm(data={
			'rental_start_date': start.isoformat(),
			'rental_end_date': (start + timedelta(days=30)).isoformat(),
		}, max_rental_days=90)

		self.assertTrue(allowed.is_valid(), allowed.errors)
		self.assertFalse(too_long.is_valid())
		self.assertIn('30 days', str(too_long.errors))
		self.assertEqual(self._create_txn(1, 30).validate_rental_length(), [])
		self.assertIn(
			'Rentals cannot exceed 30 days.',
			self._create_txn(1, 31).validate_rental_length(),
		)

	@patch('transaction.tasks.stripe_connect_service.transfer_deposit_award')
	@patch('transaction.tasks.stripe_connect_service.resolve_deposit_hold')
	def test_pending_refund_defers_lender_transfer(
		self, mock_resolve, mock_transfer,
	):
		transaction = self._create_txn(1, 31)
		mock_resolve.return_value = {
			'ok': True,
			'refund_pending': True,
			'resolution_action': 'refund_pending',
			'resolution_reference': 're_pending',
			'refund_status': 'pending',
			'charged_amount': 25,
			'returned_amount': 50,
		}

		async_resolve_deposit_hold.run(transaction.id, 50)

		mock_transfer.assert_not_called()
		transaction.refresh_from_db()
		self.assertIn('[STRIPE_REFUND_PENDING]', transaction.deposit_resolution_notes)

	def test_restricted_deposit_card_allows_only_visa_credit_or_mastercard_credit(self):
		self.assertTrue(Transaction.is_restricted_deposit_card('visa', 'credit'))
		self.assertTrue(Transaction.is_restricted_deposit_card('mastercard', 'credit'))
		self.assertFalse(Transaction.is_restricted_deposit_card('visa', 'debit'))
		self.assertFalse(Transaction.is_restricted_deposit_card('mastercard', 'debit'))
		self.assertFalse(Transaction.is_restricted_deposit_card('amex', 'credit'))

	@override_settings(LONG_TERM_RENTALS_ENABLED=True)
	def test_rental_enquiry_form_accepts_over_30_day_bookings(self):
		start = timezone.localdate() + timedelta(days=1)
		end = start + timedelta(days=30)
		form = RentalEnquiryForm(
			data={
				'rental_start_date': start.isoformat(),
				'rental_end_date': end.isoformat(),
				'enquiry_message': 'Please confirm availability.',
			},
			max_rental_days=90,
			expiry_date=timezone.localdate() + timedelta(days=120),
		)

		self.assertTrue(form.is_valid(), form.errors)


@override_settings(MOBILE_VERIFICATION_ENABLED=False)
class WebTransactionDateHoldTests(TestCase):
	def setUp(self):
		self.category = Category.objects.create(title='Instruments')
		self.product = Product.objects.create(
			category_id=self.category,
			name='Synthesizer',
		)
		self.lender = User.objects.create_user(
			username='site-lender',
			email='site-lender@example.com',
			password='x',
		)
		self.renter_one = User.objects.create_user(
			username='site-renter-one',
			email='site-renter-one@example.com',
			password='x',
		)
		self.renter_two = User.objects.create_user(
			username='site-renter-two',
			email='site-renter-two@example.com',
			password='x',
		)
		self.order = Order.objects.create(
			product=self.product,
			user=self.lender,
			direction=Order.TO_LET,
			expiry_date=timezone.now() + timedelta(days=30),
			status=Order.ACTIVE,
			price=20,
			postcode='SW1A1AA',
			max_rental_days=14,
		)

	def _date_range(self, start_offset, end_offset):
		start = timezone.now().date() + timedelta(days=start_offset)
		end = timezone.now().date() + timedelta(days=end_offset)
		return start, end

	@patch('transaction.views.verify_turnstile_token', return_value=True)
	def test_enquiry_blocks_dates_and_reject_releases_for_site_flow(self, _mock_turnstile):
		start, end = self._date_range(5, 7)

		self.client.force_login(self.renter_one)
		create_one = self.client.post(
			reverse('transaction:hit_order', kwargs={'order_id': self.order.id}),
			{
				'rental_start_date': start.isoformat(),
				'rental_end_date': end.isoformat(),
				'enquiry_message': 'Can I rent this next week?',
				'cf-turnstile-response': 'ok',
			},
		)
		self.assertEqual(create_one.status_code, 302)

		txn = Transaction.objects.get(order_passive=self.order, user_aggressive=self.renter_one)
		self.assertEqual(txn.transaction_status, Transaction.RENTAL_ENQUIRY)
		enquiry_message = TransactionMessage.objects.get(transaction=txn, user_to=self.lender)
		self.assertTrue(enquiry_message.email_to_recepient)
		notifications = get_transaction_notification_payload(self.lender)
		self.assertEqual(notifications['txn_notice_count'], 1)
		self.assertEqual(
			notifications['txn_notice_items'][0]['action_label'],
			'Review new rental enquiry',
		)
		with patch('transaction.tasks.send_branded_email') as send_email:
			result = send_transaction_message_email.run(enquiry_message.id)
		self.assertEqual(result, {'ok': True, 'sent': True})
		send_email.assert_called_once()
		self.assertEqual(send_email.call_args.kwargs['recipient'], self.lender.email)

		blocked_count = OrderBlockedDate.objects.filter(
			order=self.order,
			reason=OrderBlockedDate.BOOKED,
			date__gte=start,
			date__lte=end,
		).count()
		self.assertEqual(blocked_count, 3)

		self.client.force_login(self.renter_two)
		overlapping_attempt = self.client.post(
			reverse('transaction:hit_order', kwargs={'order_id': self.order.id}),
			{
				'rental_start_date': start.isoformat(),
				'rental_end_date': end.isoformat(),
				'enquiry_message': 'Trying the same dates.',
				'cf-turnstile-response': 'ok',
			},
		)
		self.assertEqual(overlapping_attempt.status_code, 200)
		self.assertEqual(Transaction.objects.filter(order_passive=self.order).count(), 1)

		self.client.force_login(self.lender)
		reject = self.client.post(
			reverse('transaction:view_transaction', kwargs={'transaction_reference': txn.transaction_reference}),
			{'action': 'reject_enquiry'},
		)
		self.assertEqual(reject.status_code, 302)

		txn.refresh_from_db()
		self.assertEqual(txn.transaction_status, Transaction.CANCEL_ACCEPTED)

		released_count = OrderBlockedDate.objects.filter(
			order=self.order,
			reason=OrderBlockedDate.BOOKED,
			date__gte=start,
			date__lte=end,
		).count()
		self.assertEqual(released_count, 0)

	@patch('transaction.views.verify_turnstile_token', return_value=True)
	def test_verified_users_only_listing_allows_enquiry_but_blocks_rental_start(self, _mock_turnstile):
		Profile.objects.create(
			user=self.lender,
			email_confirmed=True,
			mobile_verified=True,
			address_verified=True,
			date_of_birth=timezone.now().date() - timedelta(days=365 * 20),
			mobile_number='07123456789',
			address_line_1='1 Main St',
			town='London',
			postcode='SW1A1AA',
		)
		Profile.objects.create(
			user=self.renter_one,
			email_confirmed=False,
			mobile_verified=False,
			address_verified=False,
			date_of_birth=timezone.now().date() - timedelta(days=365 * 20),
			mobile_number='07123456780',
			address_line_1='2 Main St',
			town='London',
			postcode='SW1A1AA',
		)
		self.order.verified_users_only = True
		self.order.save(update_fields=['verified_users_only'])

		start, end = self._date_range(5, 7)
		self.client.force_login(self.renter_one)
		response = self.client.post(
			reverse('transaction:hit_order', kwargs={'order_id': self.order.id}),
			{
				'rental_start_date': start.isoformat(),
				'rental_end_date': end.isoformat(),
				'enquiry_message': 'Let me rent this.',
				'cf-turnstile-response': 'ok',
			},
		)

		self.assertEqual(response.status_code, 302)
		txn = Transaction.objects.get(order_passive=self.order, user_aggressive=self.renter_one)
		self.assertEqual(txn.transaction_status, Transaction.RENTAL_ENQUIRY)

		txn.prev_transaction_status = Transaction.RENTAL_ENQUIRY
		txn.transaction_status = Transaction.RENTAL_AGREED
		txn.deposit_card_setup_status = Transaction.CARD_READY
		txn.deposit_test_hold_status = Transaction.TEST_HOLD_SUCCESS
		txn.lender_agreed_at = timezone.now()
		txn.save(update_fields=[
			'prev_transaction_status',
			'transaction_status',
			'deposit_card_setup_status',
			'deposit_test_hold_status',
			'lender_agreed_at',
			'amended',
		])

		self.client.force_login(self.lender)
		rental_start = self.client.post(
			reverse('transaction:view_transaction', kwargs={'transaction_reference': txn.transaction_reference}),
			{'action': 'initiate_rental'},
		)

		self.assertEqual(rental_start.status_code, 302)
		txn.refresh_from_db()
		self.assertEqual(txn.transaction_status, Transaction.RENTAL_AGREED)


@override_settings(MOBILE_VERIFICATION_ENABLED=False, ENVIRONMENT_NAME='dev server')
class PaymentSummaryTests(TestCase):
	def setUp(self):
		self.category = Category.objects.create(title='Payments')
		self.product = Product.objects.create(category_id=self.category, name='Pay Drill')
		self.lender = User.objects.create_user(username='pay-lender', email='pay-lender@example.com', password='x')
		self.renter = User.objects.create_user(username='pay-renter', email='pay-renter@example.com', password='x')
		self.staff = User.objects.create_user(username='pay-admin', email='pay-admin@example.com', password='x', is_staff=True)
		self.order = Order.objects.create(
			product=self.product,
			user=self.lender,
			direction=Order.TO_LET,
			expiry_date=timezone.now() + timedelta(days=30),
			status=Order.ACTIVE,
			price=25,
			deposit=60,
			postcode='SW1A1AA',
		)
		self.txn = Transaction.objects.create(
			user_passive=self.lender,
			user_aggressive=self.renter,
			order_passive=self.order,
			product=self.product,
			transaction_status=Transaction.RENTAL_DAY_AWAITING_VERIFICATION,
			prev_transaction_status=Transaction.RENTAL_AGREED,
			rental_start_date=timezone.localdate(),
			rental_end_date=timezone.localdate() + timedelta(days=2),
			quantity=1,
			price=25,
			deposit=60,
			current_spot_value=100,
			price_as_pct_spot_value=25,
		)

	def test_payment_attempt_ledger_counts_success_and_failure(self):
		PaymentAttempt.objects.create(
			transaction=self.txn,
			status=PaymentAttempt.STATUS_SUCCESS,
			failure_point=PaymentAttempt.POINT_RENTAL_CAPTURE,
			amount=25,
			card_brand='visa',
			card_funding='credit',
		)
		PaymentAttempt.objects.create(
			transaction=self.txn,
			status=PaymentAttempt.STATUS_FAILURE,
			failure_point=PaymentAttempt.POINT_DEPOSIT_AUTH,
			amount=60,
			card_brand='mastercard',
			card_funding='debit',
			error_message='insufficient_funds',
		)

		self.client.force_login(self.staff)
		response = self.client.get(reverse('transaction:payment_summary'))
		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'Success')
		self.assertContains(response, 'Failure')
		self.assertContains(response, 'rental_capture')
		self.assertContains(response, 'deposit_auth')

	def test_payment_summary_is_hidden_in_production(self):
		with override_settings(ENVIRONMENT_NAME='Production'):
			self.client.force_login(self.staff)
			response = self.client.get(reverse('transaction:payment_summary'))
			self.assertEqual(response.status_code, 404)

	def test_admin_transaction_payment_summary_reconciles_deposit_release(self):
		PaymentAttempt.objects.create(
			transaction=self.txn, status=PaymentAttempt.STATUS_SUCCESS,
			failure_point=PaymentAttempt.POINT_DEPOSIT_SETTLEMENT, amount=0,
			context={'resolution_action': 'release_hold'},
		)
		self.client.force_login(self.staff)
		response = self.client.get(reverse(
			'transaction:admin_transaction_payment_summary', args=[self.txn.transaction_reference],
		))
		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'authorisation was cancelled')
		self.assertContains(response, 'Transaction payment summary')

	def test_rentalution_payments_summary_lists_captured_service_fee(self):
		self.txn.payment_status = Transaction.PAYMENT_CAPTURED_PLACEHOLDER
		self.txn.rentalution_fee = 4
		self.txn.save(update_fields=['payment_status', 'rentalution_fee'])
		PaymentAttempt.objects.create(
			transaction=self.txn, status=PaymentAttempt.STATUS_SUCCESS,
			failure_point=PaymentAttempt.POINT_RENTAL_CAPTURE, amount=29,
			stripe_object_id='pi_rental_fee', context={'stripe_processing_fee': 1.25},
		)
		self.client.force_login(self.staff)
		response = self.client.get(reverse('transaction:rentalution_payments_summary'))
		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'Rentalution payments')
		self.assertContains(response, '£4.00')

	@patch('transaction.views.stripe_connect_service.collect_rental_payment')
	def test_rental_payment_failure_blocks_handover_pin(self, mock_collect):
		mock_collect.return_value = {'ok': False, 'error': 'card_declined', 'provider': 'stripe'}
		self.txn.deposit_card_setup_status = Transaction.CARD_READY
		self.txn.deposit_test_hold_status = Transaction.TEST_HOLD_SUCCESS
		self.txn.save(update_fields=['deposit_card_setup_status', 'deposit_test_hold_status'])
		self.client.force_login(self.lender)
		response = self.client.post(
			reverse('transaction:view_transaction', kwargs={'transaction_reference': self.txn.transaction_reference}),
			{'action': 'initiate_rental', 'checkout_video_url': 'https://example.test/checkout.mp4'},
		)
		self.assertEqual(response.status_code, 302)
		mock_collect.assert_called_once_with(transaction=self.txn)
		self.txn.refresh_from_db()
		self.assertFalse(self.txn.checkout_handover_pin)



@override_settings(MOBILE_VERIFICATION_ENABLED=False)
class WebTransactionWorkflowExtensionTests(TestCase):
	def setUp(self):
		self.category = Category.objects.create(title='Garden')
		self.product = Product.objects.create(
			category_id=self.category,
			name='Hedge Trimmer',
		)
		self.lender = User.objects.create_user(
			username='workflow-lender',
			email='workflow-lender@example.com',
			password='x',
		)
		self.renter = User.objects.create_user(
			username='workflow-renter',
			email='workflow-renter@example.com',
			password='x',
		)
		self.order = Order.objects.create(
			product=self.product,
			user=self.lender,
			direction=Order.TO_LET,
			expiry_date=timezone.now() + timedelta(days=30),
			status=Order.ACTIVE,
			price=20,
			deposit=100,
			postcode='SW1A1AA',
		)

	def _create_txn(self, *, status, start_offset_days, end_offset_days):
		start = timezone.now().date() + timedelta(days=start_offset_days)
		end = timezone.now().date() + timedelta(days=end_offset_days)
		return Transaction.objects.create(
			user_passive=self.lender,
			user_aggressive=self.renter,
			order_passive=self.order,
			product=self.product,
			transaction_status=status,
			prev_transaction_status=Transaction.RENTAL_ENQUIRY,
			rental_start_date=start,
			rental_end_date=end,
			price=20,
			deposit=100,
			current_spot_value=100,
			price_as_pct_spot_value=20,
		)

	def _make_lender_payout_ready(self):
		return Profile.objects.create(
			user=self.lender,
			date_of_birth=timezone.now().date() - timedelta(days=365 * 30),
			mobile_number='07700900123',
			address_line_1='1 Test Street',
			town='London',
			postcode='SW1A1AA',
			stripe_connect_transfers_enabled=True,
			stripe_connect_payouts_enabled=True,
		)

	def test_paid_enquiry_redirects_to_payout_setup_when_lender_is_not_ready(self):
		txn = self._create_txn(
			status=Transaction.RENTAL_ENQUIRY,
			start_offset_days=2,
			end_offset_days=5,
		)

		self.client.force_login(self.lender)
		response = self.client.post(
			reverse('transaction:view_transaction', kwargs={'transaction_reference': txn.transaction_reference}),
			{'action': 'agree_rental'},
		)

		self.assertRedirects(response, '/my_rentalution/my_details/?tab=payouts', fetch_redirect_response=False)
		txn.refresh_from_db()
		self.assertEqual(txn.transaction_status, Transaction.RENTAL_ENQUIRY)

	def test_paid_enquiry_can_be_accepted_when_lender_payouts_are_ready(self):
		txn = self._create_txn(
			status=Transaction.RENTAL_ENQUIRY,
			start_offset_days=2,
			end_offset_days=5,
		)
		self._make_lender_payout_ready()

		self.client.force_login(self.lender)
		response = self.client.post(
			reverse('transaction:view_transaction', kwargs={'transaction_reference': txn.transaction_reference}),
			{'action': 'agree_rental'},
		)

		self.assertEqual(response.status_code, 302)
		txn.refresh_from_db()
		self.assertEqual(txn.transaction_status, Transaction.RENTAL_AGREED)

	def test_workflow_payload_exposes_user_specific_allowed_actions(self):
		txn = self._create_txn(
			status=Transaction.RENTAL_AGREED,
			start_offset_days=2,
			end_offset_days=5,
		)

		lender_actions = txn.get_allowed_actions_for_user(self.lender)
		renter_actions = txn.get_allowed_actions_for_user(self.renter)

		self.assertIn('confirm_lender_contract', lender_actions)
		self.assertNotIn('collect_deposit', lender_actions)
		self.assertNotIn('confirm_renter_contract', lender_actions)

		self.assertNotIn('confirm_renter_contract', renter_actions)
		self.assertIn('add_deposit_card', renter_actions)
		self.assertNotIn('confirm_lender_contract', renter_actions)

	def test_report_missing_rental_voids_and_allows_borrower_feedback(self):
		txn = self._create_txn(
			status=Transaction.RENTAL_AGREED,
			start_offset_days=-2,
			end_offset_days=1,
		)

		self.client.force_login(self.renter)
		response = self.client.post(
			reverse('transaction:view_transaction', kwargs={'transaction_reference': txn.transaction_reference}),
			{
				'action': 'report_missing_rental',
				'missing_rental_reason': 'No handover happened.',
			},
		)
		self.assertEqual(response.status_code, 302)

		txn.refresh_from_db()
		self.assertEqual(txn.transaction_status, Transaction.CANCEL_ACCEPTED)
		self.assertEqual(txn.deposit_status, Transaction.DEPOSIT_MEDIATION)
		self.assertIn('[MISSING_RENTAL_VOIDED]', txn.deposit_resolution_notes)

		feedback_response = self.client.post(
			reverse('transaction:view_transaction', kwargs={'transaction_reference': txn.transaction_reference}),
			{
				'action': 'submit_feedback',
				'communication_rating': '4',
				'delivery_return_rating': '1',
				'overall_rating': '2',
				'feedback_comment': 'Rental never started.',
			},
		)
		self.assertEqual(feedback_response.status_code, 302)
		self.assertTrue(
			TransactionFeedback.objects.filter(
				transaction=txn,
				left_by=self.renter,
				left_for=self.lender,
			).exists()
		)

	def test_report_missing_return_escalates_to_dispute(self):
		txn = self._create_txn(
			status=Transaction.RENTAL_ONGOING,
			start_offset_days=-6,
			end_offset_days=-1,
		)

		self.client.force_login(self.lender)
		response = self.client.post(
			reverse('transaction:view_transaction', kwargs={'transaction_reference': txn.transaction_reference}),
			{
				'action': 'report_missing_return',
				'missing_return_reason': 'Item not returned.',
			},
		)
		self.assertEqual(response.status_code, 302)

		txn.refresh_from_db()
		self.assertEqual(txn.transaction_status, Transaction.DISPUTE_REQUESTED)
		self.assertEqual(txn.deposit_status, Transaction.DEPOSIT_MEDIATION)
		event = WorkflowEvent.objects.get(transaction=txn)
		self.assertEqual(event.event_type, 'return.reported_missing')
		self.assertEqual(event.payload, {'reported_by_user_id': self.lender.pk})
		self.assertIsNone(event.delivered_at)

	def test_lender_can_report_missing_return_on_return_day(self):
		txn = self._create_txn(status=Transaction.RENTAL_ONGOING, start_offset_days=-1, end_offset_days=0)
		self.client.force_login(self.lender)
		self.client.post(
			reverse('transaction:view_transaction', kwargs={'transaction_reference': txn.transaction_reference}),
			{'action': 'report_missing_return'},
		)
		txn.refresh_from_db()
		self.assertEqual(txn.transaction_status, Transaction.DISPUTE_REQUESTED)
		self.assertEqual(WorkflowEvent.objects.filter(transaction=txn).count(), 1)

	def test_deposit_proposal_cycle_cap_blocks_sixth_proposal_and_auto_escalates_contest(self):
		txn = self._create_txn(
			status=Transaction.RENTAL_RETURNED_DEPOSIT_PENDING,
			start_offset_days=-10,
			end_offset_days=-5,
		)

		txn.deposit_proposal_iteration_count = 5
		txn.deposit_proposed_by_lender_at = timezone.now()
		txn.save(update_fields=['deposit_proposal_iteration_count', 'deposit_proposed_by_lender_at'])

		self.client.force_login(self.lender)
		blocked_response = self.client.post(
			reverse('transaction:view_transaction', kwargs={'transaction_reference': txn.transaction_reference}),
			{
				'action': 'propose_deposit_return',
				'deposit_proposed_return_amount': '50.00',
				'deposit_resolution_notes': 'Sixth proposal',
			},
			follow=True,
		)
		self.assertEqual(blocked_response.status_code, 200)
		self.assertContains(blocked_response, 'Maximum deposit proposal iterations reached')

		self.client.force_login(self.renter)
		escalate_response = self.client.post(
			reverse('transaction:view_transaction', kwargs={'transaction_reference': txn.transaction_reference}),
			{
				'action': 'contest_deposit_return',
				'deposit_resolution_notes': 'Still disagree after max cycles.',
			},
		)
		self.assertEqual(escalate_response.status_code, 302)

		txn.refresh_from_db()
		self.assertEqual(txn.transaction_status, Transaction.DISPUTE_REQUESTED)

	def test_missing_rental_feedback_enters_one_sided_state(self):
		txn = self._create_txn(
			status=Transaction.RENTAL_AGREED,
			start_offset_days=-2,
			end_offset_days=1,
		)

		self.client.force_login(self.renter)
		self.client.post(
			reverse('transaction:view_transaction', kwargs={'transaction_reference': txn.transaction_reference}),
			{
				'action': 'report_missing_rental',
				'missing_rental_reason': 'No handover happened.',
			},
		)
		feedback_response = self.client.post(
			reverse('transaction:view_transaction', kwargs={'transaction_reference': txn.transaction_reference}),
			{
				'action': 'submit_feedback',
				'communication_rating': '4',
				'delivery_return_rating': '1',
				'overall_rating': '2',
				'feedback_comment': 'Rental never started.',
			},
		)
		self.assertEqual(feedback_response.status_code, 302)
		txn.refresh_from_db()
		self.assertEqual(txn.transaction_status, Transaction.FEEDBACK_ONE_SIDED)
		self.assertIsNotNone(txn.feedback_window_expires_at)

	def test_feedback_window_auto_closes_without_feedback(self):
		txn = self._create_txn(
			status=Transaction.AWAITING_FEEDBACK,
			start_offset_days=-10,
			end_offset_days=-5,
		)
		txn.feedback_window_expires_at = timezone.now() - timedelta(days=1)
		txn.save(update_fields=['feedback_window_expires_at', 'amended'])

		result = auto_close_feedback_windows()
		self.assertGreaterEqual(result.get('updated', 0), 1)

		txn.refresh_from_db()
		self.assertEqual(txn.transaction_status, Transaction.RENTAL_PROCESS_COMPLETED_NO_FEEDBACK)
		self.assertIsNone(txn.feedback_window_expires_at)

	def test_feedback_window_auto_closes_as_one_sided_when_single_feedback_exists(self):
		txn = self._create_txn(
			status=Transaction.FEEDBACK_ONE_SIDED,
			start_offset_days=-10,
			end_offset_days=-5,
		)
		txn.feedback_window_expires_at = timezone.now() - timedelta(days=1)
		txn.save(update_fields=['feedback_window_expires_at', 'amended'])
		TransactionFeedback.objects.create(
			transaction=txn,
			left_by=self.renter,
			left_for=self.lender,
			rating=4,
			communication_rating=4,
			delivery_return_rating=3,
			overall_rating=4,
		)

		auto_close_feedback_windows()
		txn.refresh_from_db()
		self.assertEqual(txn.transaction_status, Transaction.RENTAL_PROCESS_COMPLETED_ONE_SIDED)
		self.assertIsNone(txn.feedback_window_expires_at)

	def test_workflow_payload_is_consistent_for_web_context(self):
		txn = self._create_txn(
			status=Transaction.RENTAL_AGREED,
			start_offset_days=1,
			end_offset_days=4,
		)

		payload = txn.get_workflow_payload()
		self.assertEqual(payload['current_stage'], 2)
		self.assertEqual(payload['current_label'], Transaction.WORKFLOW_STAGE_LABELS[2])
		self.assertEqual(len(payload['timeline']), 7)
		self.assertEqual(payload['timeline'][0]['label'], 'Discussion')
		self.assertTrue(payload['timeline'][1]['current'])


@override_settings(ENVIRONMENT_NAME='dev server')
class ScenarioDashboardTests(TestCase):
	def setUp(self):
		self.category = Category.objects.create(title='Dashboard Tools')
		self.product = Product.objects.create(category_id=self.category, name='Dashboard Drill')
		self.staff = User.objects.create_user(
			username='dashboard-staff',
			email='dashboard-staff@example.com',
			password='x',
			is_staff=True,
		)
		self.lender = User.objects.create_user(
			username='dashboard-lender',
			email='dashboard-lender@example.com',
			password='x',
		)
		self.renter = User.objects.create_user(
			username='dashboard-renter',
			email='dashboard-renter@example.com',
			password='x',
		)
		self.order = Order.objects.create(
			product=self.product,
			user=self.lender,
			direction=Order.TO_LET,
			expiry_date=timezone.now() + timedelta(days=30),
			status=Order.ACTIVE,
			price=35,
			deposit=100,
			postcode='SW1A1AA',
			verified_users_only=True,
			max_rental_days=14,
		)
		self.txn = Transaction.objects.create(
			user_passive=self.lender,
			user_aggressive=self.renter,
			order_passive=self.order,
			product=self.product,
			transaction_status=Transaction.RENTAL_AGREED,
			prev_transaction_status=Transaction.RENTAL_ENQUIRY,
			rental_start_date=timezone.now().date() + timedelta(days=5),
			rental_end_date=timezone.now().date() + timedelta(days=8),
			price=35,
			deposit=100,
			current_spot_value=100,
			price_as_pct_spot_value=35,
			deposit_card_setup_status=Transaction.CARD_READY,
			deposit_test_hold_status=Transaction.TEST_HOLD_SUCCESS,
			transpact_text_status='SCENARIO:scenario-verified-users-only',
			deposit_resolution_notes='Verified users only test scenario',
		)

	def test_dashboard_shows_scenario_links_and_checks(self):
		self.client.force_login(self.staff)
		response = self.client.get(reverse('transaction:transaction_scenario_dashboard'))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'scenario-verified-users-only')
		self.assertContains(response, 'Verified users only')
		self.assertContains(response, 'Mobile API')
		self.assertContains(response, 'Live state')


@override_settings(MOBILE_VERIFICATION_ENABLED=False)
class PendingReminderWorkflowTests(TestCase):
	def setUp(self):
		self.category = Category.objects.create(title='Tools')
		self.product = Product.objects.create(category_id=self.category, name='Ladder')
		self.lender = User.objects.create_user(username='reminder-lender', email='rl@example.com', password='x')
		self.renter = User.objects.create_user(username='reminder-renter', email='rr@example.com', password='x')
		Profile.objects.create(
			user=self.lender,
			date_of_birth=timezone.now().date() - timedelta(days=365 * 30),
			mobile_number='07111111111',
			address_line_1='1 High Street',
			town='London',
			postcode='SW1A1AA',
		)
		Profile.objects.create(
			user=self.renter,
			date_of_birth=timezone.now().date() - timedelta(days=365 * 30),
			mobile_number='07222222222',
			address_line_1='2 High Street',
			town='London',
			postcode='SW1A1AA',
		)
		self.order = Order.objects.create(
			product=self.product,
			user=self.lender,
			direction=Order.TO_LET,
			expiry_date=timezone.now() + timedelta(days=30),
			status=Order.ACTIVE,
			price=25,
			deposit=100,
			postcode='SW1A1AA',
		)

	def _create_txn(self, status):
		return Transaction.objects.create(
			user_passive=self.lender,
			user_aggressive=self.renter,
			order_passive=self.order,
			product=self.product,
			transaction_status=status,
			prev_transaction_status=Transaction.RENTAL_ENQUIRY,
			rental_start_date=timezone.now().date() + timedelta(days=2),
			rental_end_date=timezone.now().date() + timedelta(days=4),
			price=25,
			deposit=100,
			current_spot_value=100,
			price_as_pct_spot_value=25,
		)

	@override_settings(TEMPORAL_RETURN_AUTO_ASSIGN=True)
	def test_temporal_agreement_is_queued_once_and_notifies_on_expiry(self):
		from transaction.tasks import assign_agreements_to_temporal
		from transaction.temporal_activities import check_agreement_deadline
		txn = self._create_txn(Transaction.RENTAL_AGREED)
		txn.lender_agreed_at = timezone.now() - timedelta(hours=25)
		txn.save(update_fields=['lender_agreed_at', 'amended'])
		self.assertEqual(assign_agreements_to_temporal()['assigned'], 1)
		self.assertEqual(assign_agreements_to_temporal()['assigned'], 0)
		self.assertTrue(check_agreement_deadline(txn.pk)['active'])
		self.assertTrue(check_agreement_deadline(txn.pk)['active'])
		self.assertEqual(TransactionMessage.objects.filter(
			transaction=txn, user_to=self.lender, subject__startswith='Agreement confirmation expired',
		).count(), 1)
		txn.renter_agreed_at = timezone.now()
		txn.save(update_fields=['renter_agreed_at', 'amended'])
		self.assertFalse(check_agreement_deadline(txn.pk)['active'])

	@override_settings(TEMPORAL_RETURN_AUTO_ASSIGN=False)
	def test_manually_assigned_agreement_records_confirmation_event(self):
		from transaction.management.commands.assign_temporal_agreement import assign_agreement
		txn = self._create_txn(Transaction.RENTAL_AGREED)
		self.assertTrue(assign_agreement(txn.pk))
		txn.renter_agreed_at = timezone.now()
		txn.save(update_fields=['renter_agreed_at', 'amended'])
		self.assertTrue(WorkflowEvent.objects.filter(transaction=txn, event_type='agreement.changed').exists())

	def test_contract_counterparty_reminder_with_countdown(self):
		now = timezone.now().replace(hour=13, minute=0, second=0, microsecond=0)
		txn = self._create_txn(Transaction.RENTAL_AGREED)
		txn.lender_agreed_at = now - timedelta(hours=3)
		txn.save(update_fields=['lender_agreed_at', 'amended'])

		with patch('transaction.tasks.timezone.now', return_value=now):
			result = send_pending_action_reminders()
		self.assertGreaterEqual(result.get('contract_counterparty', 0), 1)

		msg = TransactionMessage.objects.filter(
			transaction=txn,
			user_to=self.renter,
			subject__startswith='Contract confirmation reminder',
		).last()
		self.assertIsNotNone(msg)
		self.assertIn('24-hour window', msg.description)
		txn.refresh_from_db()
		self.assertIsNotNone(txn.contract_counterparty_reminder_at)

	def test_contract_first_signer_reminder_sent(self):
		now = timezone.now().replace(hour=9, minute=0, second=0, microsecond=0)
		txn = self._create_txn(Transaction.RENTAL_AGREED)

		with patch('transaction.tasks.timezone.now', return_value=now):
			result = send_pending_action_reminders()
		self.assertGreaterEqual(result.get('contract_first_signer', 0), 1)
		msg = TransactionMessage.objects.filter(
			transaction=txn,
			user_to=self.lender,
			subject__startswith='First signature reminder',
		).last()
		self.assertIsNotNone(msg)
		self.assertIn('first signer', msg.description.lower())

	def test_feedback_reminder_sent_to_missing_side(self):
		now = timezone.now().replace(hour=17, minute=0, second=0, microsecond=0)
		txn = self._create_txn(Transaction.FEEDBACK_ONE_SIDED)
		txn.feedback_window_expires_at = now + timedelta(days=5)
		txn.save(update_fields=['feedback_window_expires_at', 'amended'])
		TransactionFeedback.objects.create(
			transaction=txn,
			left_by=self.lender,
			left_for=self.renter,
			rating=4,
			communication_rating=4,
			delivery_return_rating=4,
			overall_rating=4,
		)

		with patch('transaction.tasks.timezone.now', return_value=now):
			result = send_pending_action_reminders()
		self.assertGreaterEqual(result.get('feedback', 0), 1)
		msg = TransactionMessage.objects.filter(
			transaction=txn,
			user_to=self.renter,
			subject__startswith='Feedback reminder',
		).last()
		self.assertIsNotNone(msg)
		self.assertIn('Time left before auto-close', msg.description)

	def test_return_policy_warns_lender_at_end_of_return_day(self):
		now = timezone.make_aware(
			datetime.combine(timezone.localdate(), time(21, 0)),
			timezone=ZoneInfo('Europe/London'),
		)
		txn = self._create_txn(Transaction.RENTAL_ONGOING)
		txn.rental_end_date = timezone.localdate(now)
		txn.save(update_fields=['rental_end_date', 'amended'])

		with patch('transaction.tasks.timezone.now', return_value=now):
			result = process_uncontested_overdue_returns()

		self.assertEqual(result['return_day_alerts'], 1)
		self.assertEqual(TransactionMessage.objects.filter(
			transaction=txn,
			user_to=self.lender,
			subject__startswith='Return check needed tonight',
		).count(), 1)
		txn.refresh_from_db()
		self.assertIsNotNone(txn.return_auto_resolution_eod_alert_at)

	def test_temporal_return_waits_for_warning_grace_and_pending_settlement(self):
		from transaction.temporal_activities import prepare_return_warning, begin_return_resolution
		now = timezone.make_aware(datetime.combine(timezone.localdate(), time(23, 40)), timezone=ZoneInfo('Europe/London'))
		txn = self._create_txn(Transaction.RENTAL_ONGOING)
		txn.rental_end_date = timezone.localdate(now)
		txn.temporal_return_owned = True
		txn.save(update_fields=['rental_end_date', 'temporal_return_owned', 'amended'])
		with patch('transaction.temporal_activities.timezone.now', return_value=now):
			warning = prepare_return_warning(txn.id)
			self.assertEqual(datetime.fromisoformat(warning['deadline']), now + timedelta(minutes=150))
			self.assertEqual(begin_return_resolution(txn.id), 'retry_warning')
		with patch('transaction.temporal_activities.timezone.now', return_value=now + timedelta(minutes=150)):
			self.assertEqual(begin_return_resolution(txn.id), 'settle')
		txn.refresh_from_db()
		self.assertEqual(txn.deposit_status, Transaction.DEPOSIT_PENDING)
		self.assertEqual(txn.transaction_status, Transaction.RENTAL_RETURNED_DEPOSIT_PENDING)

	def test_temporal_return_does_not_close_a_reported_missing_item(self):
		from transaction.temporal_activities import begin_return_resolution
		txn = self._create_txn(Transaction.DISPUTE_REQUESTED)
		txn.temporal_return_owned = True
		txn.save(update_fields=['temporal_return_owned', 'amended'])
		self.assertEqual(begin_return_resolution(txn.id), 'stopped')

	@override_settings(TEMPORAL_RETURN_AUTO_ASSIGN=True)
	def test_temporal_assignment_creates_one_start_event_and_excludes_legacy_job(self):
		from transaction.tasks import assign_active_returns_to_temporal
		now = timezone.make_aware(datetime.combine(timezone.localdate(), time(23, 30)), timezone=ZoneInfo('Europe/London'))
		txn = self._create_txn(Transaction.RENTAL_ONGOING)
		txn.rental_end_date = timezone.localdate(now)
		txn.save(update_fields=['rental_end_date', 'amended'])
		self.assertEqual(assign_active_returns_to_temporal()['assigned'], 1)
		self.assertEqual(assign_active_returns_to_temporal()['assigned'], 0)
		self.assertEqual(WorkflowEvent.objects.filter(transaction=txn, event_type='return.workflow.start').count(), 1)
		with patch('transaction.tasks.timezone.now', return_value=now):
			self.assertEqual(process_uncontested_overdue_returns()['resolved'], 0)
		txn.refresh_from_db()
		self.assertTrue(txn.temporal_return_owned)
		self.assertEqual(txn.transaction_status, Transaction.RENTAL_ONGOING)

	@override_settings(TEMPORAL_RETURN_AUTO_ASSIGN=True)
	def test_dispatcher_adopt_queues_both_agreements_and_returns(self):
		from django.core.management import call_command
		from unittest.mock import AsyncMock
		agreement = self._create_txn(Transaction.RENTAL_AGREED)
		rental = self._create_txn(Transaction.RENTAL_ONGOING)
		with patch('transaction.management.commands.dispatch_temporal_events.Command.deliver', new_callable=AsyncMock) as deliver:
			call_command('dispatch_temporal_events', '--adopt')
		deliver.assert_awaited_once()
		self.assertTrue(WorkflowEvent.objects.filter(transaction=agreement, event_type='agreement.workflow.start').exists())
		rental.refresh_from_db()
		self.assertTrue(rental.temporal_return_owned)
		self.assertTrue(WorkflowEvent.objects.filter(transaction=rental, event_type='return.workflow.start').exists())

	@override_settings(OPERATIONAL_ALERT_RECIPIENTS=('operator@example.test',))
	@patch('django.core.mail.send_mail')
	def test_temporal_monitor_alerts_once_for_stale_owned_event(self, send_mail):
		from common.models import SiteFailure
		from transaction.tasks import monitor_temporal_returns
		txn = self._create_txn(Transaction.RENTAL_ONGOING)
		txn.temporal_return_owned = True
		txn.save(update_fields=['temporal_return_owned', 'amended'])
		event = WorkflowEvent.objects.create(transaction=txn, event_type='return.workflow.start')
		WorkflowEvent.objects.filter(pk=event.pk).update(created_at=timezone.now() - timedelta(minutes=11))
		self.assertEqual(monitor_temporal_returns()['stale_events'], 1)
		self.assertEqual(monitor_temporal_returns()['stale_events'], 1)
		self.assertEqual(SiteFailure.objects.filter(title='Temporal return processing needs attention').count(), 1)
		send_mail.assert_called_once()

	@patch('transaction.stripe_connect.stripe_connect_service.resolve_deposit_hold')
	def test_temporal_settlement_stays_pending_on_stripe_failure(self, resolve):
		from transaction.temporal_activities import settle_return_deposit
		txn = self._create_txn(Transaction.RENTAL_RETURNED_DEPOSIT_PENDING)
		txn.temporal_return_owned = True
		txn.return_auto_resolved_at = timezone.now()
		txn.deposit_status = Transaction.DEPOSIT_PENDING
		txn.save(update_fields=['temporal_return_owned', 'return_auto_resolved_at', 'deposit_status', 'amended'])
		resolve.return_value = {'ok': False, 'error': 'Temporary Stripe outage'}
		with self.assertRaisesRegex(RuntimeError, 'Temporary Stripe outage'):
			settle_return_deposit(txn.id)
		txn.refresh_from_db()
		self.assertEqual(txn.deposit_status, Transaction.DEPOSIT_PENDING)
		resolve.return_value = {'ok': True, 'returned_amount': 0}
		with self.assertRaisesRegex(RuntimeError, 'full deposit amount'):
			settle_return_deposit(txn.id)
		resolve.return_value = {'ok': True, 'returned_amount': txn.deposit}
		self.assertEqual(settle_return_deposit(txn.id), 'done')
		txn.refresh_from_db()
		self.assertEqual(txn.deposit_status, Transaction.DEPOSIT_RETURNED_FULL)
		self.assertEqual(txn.transaction_status, Transaction.RENTAL_PROCESS_COMPLETED_NO_FEEDBACK)

	@patch('transaction.stripe_connect.stripe_connect_service._load_stripe_client')
	@patch('transaction.stripe_connect.stripe_connect_service.resolve_deposit_hold')
	def test_temporal_pending_refund_is_retrieved_before_completion(self, resolve, load_client):
		from types import SimpleNamespace
		from transaction.temporal_activities import settle_return_deposit
		txn = self._create_txn(Transaction.RENTAL_RETURNED_DEPOSIT_PENDING)
		txn.temporal_return_owned = True
		txn.return_auto_resolved_at = timezone.now()
		txn.deposit_status = Transaction.DEPOSIT_PENDING
		txn.save(update_fields=['temporal_return_owned', 'return_auto_resolved_at', 'deposit_status', 'amended'])
		attempt = PaymentAttempt.objects.create(
			transaction=txn, status=PaymentAttempt.STATUS_PENDING,
			failure_point=PaymentAttempt.POINT_DEPOSIT_SETTLEMENT,
			stripe_object_id='re_pending', context={'award_amount': 0, 'refund_amount': txn.deposit},
		)
		from unittest.mock import Mock
		stripe = Mock()
		load_client.return_value = (stripe, None)
		stripe.Refund.retrieve.return_value = SimpleNamespace(status='pending')
		with self.assertRaisesRegex(RuntimeError, 'pending'):
			settle_return_deposit(txn.id)
		# Stripe's webhook may update the attempt before the activity retries.
		attempt.status = PaymentAttempt.STATUS_SUCCESS
		attempt.save(update_fields=['status'])
		stripe.Refund.retrieve.return_value = SimpleNamespace(status='succeeded')
		self.assertEqual(settle_return_deposit(txn.id), 'done')
		resolve.assert_not_called()
		txn.refresh_from_db()
		self.assertEqual(txn.deposit_status, Transaction.DEPOSIT_RETURNED_FULL)

	def test_return_policy_auto_closes_and_returns_a_zero_deposit(self):
		now = timezone.make_aware(
			datetime.combine(timezone.localdate(), time(23, 30)),
			timezone=ZoneInfo('Europe/London'),
		)
		txn = self._create_txn(Transaction.RENTAL_ONGOING)
		txn.rental_end_date = timezone.localdate(now)
		txn.deposit = 0
		txn.save(update_fields=['rental_end_date', 'deposit', 'amended'])

		with patch('transaction.tasks.timezone.now', return_value=now):
			result = process_uncontested_overdue_returns()

		self.assertEqual(result['resolved'], 1)
		txn.refresh_from_db()
		self.assertEqual(txn.transaction_status, Transaction.RENTAL_PROCESS_COMPLETED_NO_FEEDBACK)
		self.assertEqual(txn.deposit_status, Transaction.DEPOSIT_RETURNED_FULL)
		self.assertIsNotNone(txn.return_auto_resolved_at)


@override_settings(MOBILE_VERIFICATION_ENABLED=False)
class DisputeWorkflowTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(title='Tools')
        self.product = Product.objects.create(category_id=self.category, name='Drill')
        self.lender = User.objects.create_user(username='dispute-lender', email='dl@example.com', password='x')
        self.renter = User.objects.create_user(username='dispute-renter', email='dr@example.com', password='x')
        self.staff = User.objects.create_user(username='dispute-admin', email='da@example.com', password='x', is_staff=True)
        self.order = Order.objects.create(
            product=self.product,
            user=self.lender,
            direction=Order.TO_LET,
            expiry_date=timezone.now() + timedelta(days=30),
            status=Order.ACTIVE,
            price=30,
            deposit=80,
            postcode='SW1A1AA',
        )

    def _create_txn(self):
        return Transaction.objects.create(
            user_passive=self.lender,
            user_aggressive=self.renter,
            order_passive=self.order,
            product=self.product,
            transaction_status=Transaction.DISPUTE_REQUESTED,
            prev_transaction_status=Transaction.RENTAL_RETURNED_DEPOSIT_CONTESTED,
            rental_start_date=timezone.localdate() - timedelta(days=5),
            rental_end_date=timezone.localdate() - timedelta(days=2),
            price=30,
            deposit=80,
            current_spot_value=100,
            price_as_pct_spot_value=30,
            payment_collection_reference='pi_rental',
            deposit_collection_reference='pi_deposit',
            deposit_resolution_notes='Deposit dispute',
            transaction_status_raised_by=self.lender,
        )

    def test_dispute_case_created_and_review_link_exposed(self):
        txn = self._create_txn()
        case = txn.dispute_cases.first()
        self.assertIsNotNone(case)

        self.client.force_login(self.staff)
        response = self.client.get(reverse('transaction:view_transaction', kwargs={'transaction_reference': txn.transaction_reference}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, case.case_number)
        self.assertContains(response, reverse('transaction:dispute_case_review', kwargs={'case_number': case.case_number}))

    @patch('transaction.views.stripe_connect_service.refund_rental_payment')
    @patch('transaction.views.async_resolve_deposit_hold.delay')
    def test_dispute_resolution_closes_transaction_and_triggers_settlement(
        self,
        mock_resolve_deposit_hold,
        mock_refund_rental_payment,
    ):
        txn = self._create_txn()
        case = txn.dispute_cases.first()
        mock_refund_rental_payment.return_value = {'ok': True, 'refunded_amount': 12.50, 'refund_reference': 're_123'}

        self.client.force_login(self.staff)
        response = self.client.post(
            reverse('transaction:dispute_case_review', kwargs={'case_number': case.case_number}),
            {
                'action': 'resolve_lender',
                'resolution_notes': 'Evidence supports lender.',
                'deposit_return_amount': '20.00',
                'payment_offset_amount': '20.00',
            },
        )

        self.assertEqual(response.status_code, 302)
        txn.refresh_from_db()
        case.refresh_from_db()
        self.assertEqual(txn.transaction_status, Transaction.DISPUTE_DECIDED)
        self.assertEqual(case.status, case.STATUS_RESOLVED)
        self.assertEqual(case.outcome, case.OUTCOME_LENDER)
        self.assertAlmostEqual(case.deposit_return_amount, 20.00)
        self.assertAlmostEqual(case.payment_offset_amount, 20.00)
        mock_resolve_deposit_hold.assert_called_once()
        mock_refund_rental_payment.assert_called_once()
        self.assertEqual(mock_refund_rental_payment.call_args.kwargs['refund_amount'], 20.00)

    def test_overdue_dispute_case_is_escalated(self):
        txn = self._create_txn()
        case = txn.dispute_cases.first()
        case.sla_due_at = timezone.now() - timedelta(hours=1)
        case.save(update_fields=['sla_due_at', 'amended'])

        result = escalate_overdue_disputes()
        self.assertGreaterEqual(result.get('updated', 0), 1)
        case.refresh_from_db()
        txn.refresh_from_db()
        self.assertEqual(case.status, case.STATUS_ESCALATED)
        self.assertEqual(txn.transaction_status, Transaction.DISPUTE_REQUESTED)

    def test_admin_transaction_browser_allows_state_override(self):
        txn = self._create_txn()

        self.client.force_login(self.staff)
        response = self.client.post(
            reverse('transaction:admin_transaction_browser'),
            {
                'transaction_reference': txn.transaction_reference,
                'new_status': Transaction.RENTAL_PROCESS_COMPLETED,
                'note': 'Admin override for closure.',
            },
        )
        self.assertEqual(response.status_code, 302)

        txn.refresh_from_db()
        self.assertEqual(txn.transaction_status, Transaction.RENTAL_PROCESS_COMPLETED)
        self.assertIn('[ADMIN_STATE_CHANGE]', txn.deposit_resolution_notes)


@override_settings(MOBILE_VERIFICATION_ENABLED=False)
class TransitionNotificationTests(TestCase):
	def setUp(self):
		self.category = Category.objects.create(title='Electronics')
		self.product = Product.objects.create(category_id=self.category, name='Camera')
		self.lender = User.objects.create_user(username='notif-lender', email='nl@example.com', password='x')
		self.renter = User.objects.create_user(username='notif-renter', email='nr@example.com', password='x')
		self.order = Order.objects.create(
			product=self.product,
			user=self.lender,
			direction=Order.TO_LET,
			expiry_date=timezone.now() + timedelta(days=30),
			status=Order.ACTIVE,
			price=30,
			deposit=80,
			postcode='SW1A1AA',
		)
		Profile.objects.create(
			user=self.lender,
			date_of_birth=timezone.now().date() - timedelta(days=365 * 30),
			mobile_number='07333333333',
			address_line_1='1 High Street',
			town='London',
			postcode='SW1A1AA',
		)
		Profile.objects.create(
			user=self.renter,
			date_of_birth=timezone.now().date() - timedelta(days=365 * 30),
			mobile_number='07444444444',
			address_line_1='2 High Street',
			town='London',
			postcode='SW1A1AA',
		)

	def _create_txn(self):
		return Transaction.objects.create(
			user_passive=self.lender,
			user_aggressive=self.renter,
			order_passive=self.order,
			product=self.product,
			transaction_status=Transaction.RENTAL_ENQUIRY,
			prev_transaction_status=Transaction.RENTAL_ENQUIRY,
			rental_start_date=timezone.now().date() + timedelta(days=2),
			rental_end_date=timezone.now().date() + timedelta(days=3),
			price=30,
			deposit=80,
			current_spot_value=100,
			price_as_pct_spot_value=30,
		)

	@override_settings(TRANSACTION_MAJOR_NOTIFICATION_STATUSES=['RAGR'])
	def test_major_transition_creates_email_enabled_system_message(self):
		txn = self._create_txn()
		txn.prev_transaction_status = txn.transaction_status
		txn.transaction_status = txn.RENTAL_AGREED
		txn.transaction_status_raised_by = self.lender
		txn.save(update_fields=['prev_transaction_status', 'transaction_status', 'transaction_status_raised_by', 'amended'])

		msg = TransactionMessage.objects.filter(transaction=txn, user_to=self.renter).last()
		self.assertIsNotNone(msg)
		self.assertTrue(msg.is_system_generated)
		self.assertTrue(msg.email_to_recepient)
		self.assertIn('Review and confirm the rental agreement', msg.description)
		self.assertIn('Next step:', msg.description)

	def test_dispute_transition_marks_include_admin(self):
		txn = self._create_txn()
		txn.prev_transaction_status = txn.transaction_status
		txn.transaction_status = txn.DISPUTE_REQUESTED
		txn.transaction_status_raised_by = self.lender
		txn.save(update_fields=['prev_transaction_status', 'transaction_status', 'transaction_status_raised_by', 'amended'])

		msg = TransactionMessage.objects.filter(transaction=txn, user_to=self.renter).last()
		self.assertIsNotNone(msg)
		self.assertTrue(msg.include_admin)

	def test_admin_config_can_disable_specific_transition_notifications(self):
		System.objects.create(name='TRANSACTION_MAJOR_NOTIFICATION_STATUSES', value='DREQ')
		txn = self._create_txn()
		txn.prev_transaction_status = txn.transaction_status
		txn.transaction_status = txn.RENTAL_AGREED
		txn.transaction_status_raised_by = self.lender
		txn.save(update_fields=['prev_transaction_status', 'transaction_status', 'transaction_status_raised_by', 'amended'])

		msg = TransactionMessage.objects.filter(transaction=txn, user_to=self.renter).last()
		self.assertIsNone(msg)

	def test_admin_config_can_enable_dispute_notification_only(self):
		System.objects.create(name='TRANSACTION_MAJOR_NOTIFICATION_STATUSES', value='DREQ')
		txn = self._create_txn()
		txn.prev_transaction_status = txn.transaction_status
		txn.transaction_status = txn.DISPUTE_REQUESTED
		txn.transaction_status_raised_by = self.lender
		txn.save(update_fields=['prev_transaction_status', 'transaction_status', 'transaction_status_raised_by', 'amended'])

		msg = TransactionMessage.objects.filter(transaction=txn, user_to=self.renter).last()
		self.assertIsNotNone(msg)
		self.assertIn('Dispute requested', msg.subject)


@override_settings(MOBILE_VERIFICATION_ENABLED=False)
class AutoCancelOverdueRentalTests(TestCase):
	def setUp(self):
		self.category = Category.objects.create(title='Home')
		self.product = Product.objects.create(category_id=self.category, name='Projector')
		self.lender = User.objects.create_user(username='cancel-lender', email='cl@example.com', password='x')
		self.renter = User.objects.create_user(username='cancel-renter', email='cr@example.com', password='x')
		Profile.objects.create(
			user=self.lender,
			date_of_birth=timezone.now().date() - timedelta(days=365 * 30),
			mobile_number='07555555555',
			address_line_1='1 High Street',
			town='London',
			postcode='SW1A1AA',
		)
		Profile.objects.create(
			user=self.renter,
			date_of_birth=timezone.now().date() - timedelta(days=365 * 30),
			mobile_number='07666666666',
			address_line_1='2 High Street',
			town='London',
			postcode='SW1A1AA',
		)
		self.order = Order.objects.create(
			product=self.product,
			user=self.lender,
			direction=Order.TO_LET,
			expiry_date=timezone.now() + timedelta(days=30),
			status=Order.ACTIVE,
			price=25,
			deposit=50,
			postcode='SW1A1AA',
		)

	def test_overdue_first_day_booking_awaits_participant_confirmation(self):
		start_date = timezone.localdate() - timedelta(days=1)
		end_date = start_date + timedelta(days=2)
		txn = Transaction.objects.create(
			user_passive=self.lender,
			user_aggressive=self.renter,
			order_passive=self.order,
			product=self.product,
			transaction_status=Transaction.RENTAL_AGREED,
			prev_transaction_status=Transaction.RENTAL_ENQUIRY,
			rental_start_date=start_date,
			rental_end_date=end_date,
			price=25,
			deposit=50,
			current_spot_value=100,
			price_as_pct_spot_value=25,
		)

		with patch('transaction.tasks.timezone.localtime') as mock_localtime:
			mock_localtime.return_value = timezone.now()
			result = auto_cancel_overdue_first_day_bookings()

		self.assertEqual(result['cancelled'], 0)
		txn.refresh_from_db()
		self.assertEqual(txn.transaction_status, Transaction.RENTAL_AGREED)
		self.assertEqual(txn.get_overdue_kind(), 'collection')
		for user in (self.lender, self.renter):
			self.assertIn('confirm_no_collection', txn.get_allowed_actions_for_user(user))

	def test_first_day_booking_is_not_cancelled_before_end_of_day(self):
		start_date = timezone.localdate()
		end_date = start_date + timedelta(days=2)
		txn = Transaction.objects.create(
			user_passive=self.lender,
			user_aggressive=self.renter,
			order_passive=self.order,
			product=self.product,
			transaction_status=Transaction.RENTAL_AGREED,
			prev_transaction_status=Transaction.RENTAL_ENQUIRY,
			rental_start_date=start_date,
			rental_end_date=end_date,
			price=25,
			deposit=50,
			current_spot_value=100,
			price_as_pct_spot_value=25,
		)

		now = timezone.now().replace(hour=12, minute=0, second=0, microsecond=0)
		with patch('transaction.tasks.timezone.localtime') as mock_localtime:
			mock_localtime.return_value = now
			result = auto_cancel_overdue_first_day_bookings()

		self.assertEqual(result['cancelled'], 0)
		txn.refresh_from_db()
		self.assertEqual(txn.transaction_status, Transaction.RENTAL_AGREED)
