from django.db import models
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
from django.utils import timezone
from common.models import Order, Product, TransactionFee
from django.core.validators import MaxValueValidator, MinValueValidator, FileExtensionValidator
from django.core.exceptions import ValidationError
import random
import string
import uuid
from common.helpers import RandomFileName
from PIL import Image
from io import BytesIO
from django.core.files.base import File
from django.core.files.uploadedfile import InMemoryUploadedFile
import sys
from django.conf import settings
from simple_history.models import HistoricalRecords

# File size limits (in bytes)
MAX_IMAGE_SIZE = 5 * 1024 * 1024  # 5 MB
MAX_VIDEO_SIZE = 50 * 1024 * 1024  # 50 MB
MAX_RENTAL_DAYS = 89
MAX_STANDARD_RENTAL_DAYS = 30


def get_max_rental_days():
    if getattr(settings, 'LONG_TERM_RENTALS_ENABLED', False):
        return MAX_RENTAL_DAYS
    return MAX_STANDARD_RENTAL_DAYS

def validate_image_size(file_obj):
    """Validate image file size (max 5 MB)."""
    if file_obj.size > MAX_IMAGE_SIZE:
        raise ValidationError(f'Image file too large. Max size is 5 MB, got {file_obj.size / (1024*1024):.1f} MB.')

def validate_video_size(file_obj):
    """Validate video file size (max 50 MB)."""
    if file_obj.size > MAX_VIDEO_SIZE:
        raise ValidationError(f'Video file too large. Max size is 50 MB, got {file_obj.size / (1024*1024):.1f} MB.')
from django.utils import timezone
#from djongo import models


    # def random_string_generator(size=10, chars=string.ascii_lowercase + string.digits):
    #     return ''.join(random.choice(chars) for _ in range(size))

def unique_txn_ref_generator():
    new_txn_ref= ''.join(random.choice(string.ascii_lowercase + string.digits) for _ in range(10))
    qs_exists= Transaction.objects.filter(transaction_reference = new_txn_ref).exists()
    if qs_exists:
        return unique_txn_ref_generator()
    return new_txn_ref

class Transaction(models.Model):
    WORKFLOW_STAGE_LABELS = {
        1: 'Discussion',
        2: 'Lender confirms contract',
        3: 'Borrower confirms contract',
        4: 'Borrower card setup',
        5: 'Checkout evidence + confirmation/counter + borrower PIN to lender',
        6: 'Return evidence + confirmation/counter + deposit proposal cycle + lender PIN to borrower',
        7: 'Feedback (both parties): star ratings + commentary',
    }
    WORKFLOW_STAGE_HELP_TEXT = {
        1: 'Please discuss any specifics around the rental before progressing.',
        2: 'The lender confirms the rental agreement and prepares the contract.',
        3: 'The borrower reviews and confirms the rental agreement.',
        4: 'The borrower sets up the payment card needed for deposits and charges.',
        5: 'Checkout evidence is reviewed and the handover PIN is used to start the rental.',
        6: 'Return evidence is reviewed, deposit return is agreed, and the return PIN is used to complete the rental.',
        7: 'Both parties leave feedback to close the transaction cleanly.',
    }

    # objects = models.DjongoManager()

    user_passive = models.ForeignKey('auth.User', 
                                    related_name='rel_from_set',
                                    on_delete=models.CASCADE)
    user_aggressive = models.ForeignKey('auth.User', 
                                    related_name='rel_to_set',
                                    on_delete=models.CASCADE)
    order_passive = models.ForeignKey(Order, on_delete=models.CASCADE,
                                    related_name='rel_order_passive',
                                     blank=True, null=True)
    order_passive_description = models.TextField(blank=True, max_length=250)    
    RENTAL_ENQUIRY = 'RENQ'
    RENTAL_AGREED = 'RAGR'
    RENTAL_DAY_AWAITING_VERIFICATION = 'RDAYAWV'
    RENTAL_ONGOING = 'RONG'
    RENTAL_RETURN_DAY_AWAITING_VERIFICATION = 'RRTDAYAWV'
    RENTAL_RETURNED_DEPOSIT_PENDING = 'RRTDPEND'
    RENTAL_RETURNED_DEPOSIT_RETURNED = 'RRTDRET'
    RENTAL_RETURNED_DEPOSIT_CONTESTED = 'RRTDCON'
    AWAITING_FEEDBACK = 'AWFB'
    FEEDBACK_ONE_SIDED = 'FB1SIDE'
    RENTAL_PROCESS_COMPLETED = 'RCOMP'
    RENTAL_PROCESS_COMPLETED_ONE_SIDED = 'RCOMP1S'
    RENTAL_PROCESS_COMPLETED_NO_FEEDBACK = 'RCMPNFB'
    DISPUTE_DECIDED = 'DDEC'
    DEPOSIT_RETURNED = 'DRET'
    DEPOSIT_REDUCED = 'DRED'
    MEDIATION_REQUIRED = 'DMED'

    NEW = 'NEW'
    CANCEL_REQUESTED = 'CREQ'
    CANCEL_ACCEPTED = 'CACK'
    DISPUTE_REQUESTED = 'DREQ'

    PAYMENT_PENDING = 'PAYPEND'
    PAYMENT_CAPTURED_PLACEHOLDER = 'PAYCAP'
    PAYMENT_NOT_REQUIRED = 'PAYNA'

    DEPOSIT_PENDING = 'DEPPEND'
    DEPOSIT_HELD_PLACEHOLDER = 'DEPHOLD'
    DEPOSIT_RETURNED_FULL = 'DEPRETF'
    DEPOSIT_RETURNED_REDUCED = 'DEPRETR'
    DEPOSIT_MEDIATION = 'DEPMED'

    CONDITION_PENDING = 'CONDPEND'
    CHECKOUT_VIDEO_ADDED = 'CHKVID'
    RETURN_VIDEO_ADDED = 'RTNVID'


    TRANSACTION_STATUS_CHOICES = (
        (RENTAL_ENQUIRY, 'Discussion'),
        (RENTAL_AGREED, 'Agreement'),
        (RENTAL_DAY_AWAITING_VERIFICATION, 'Checkout verification'),
        (RENTAL_ONGOING, 'Ongoing'),
        (RENTAL_RETURN_DAY_AWAITING_VERIFICATION, 'Return verification'),
        (RENTAL_RETURNED_DEPOSIT_PENDING, 'Deposit review'),
        (RENTAL_RETURNED_DEPOSIT_RETURNED, 'Deposit returned'),
        (RENTAL_RETURNED_DEPOSIT_CONTESTED, 'Deposit contested'),
        (AWAITING_FEEDBACK, 'Feedback'),
        (FEEDBACK_ONE_SIDED, 'Feedback'),
        (RENTAL_PROCESS_COMPLETED, 'Completed'),
        (RENTAL_PROCESS_COMPLETED_ONE_SIDED, 'Completed'),
        (RENTAL_PROCESS_COMPLETED_NO_FEEDBACK, 'Closed'),
        (DISPUTE_DECIDED, 'Dispute decision reached'),
        (CANCEL_REQUESTED, 'Cancellation requested'),
        (CANCEL_ACCEPTED, 'Cancelled'),
        (DISPUTE_REQUESTED, 'Mediation'),
    )
    transaction_status = models.CharField(
        'transaction status',
        max_length=20,
        choices=TRANSACTION_STATUS_CHOICES,
        default=RENTAL_ENQUIRY,
    )
    prev_transaction_status = models.CharField(
        'previous transaction status',
        max_length=20,
        choices=TRANSACTION_STATUS_CHOICES,
        default=RENTAL_ENQUIRY,
    )
    transaction_status_raised_by = models.ForeignKey('auth.User', 
                                    related_name='status_raised_by',
                                    on_delete=models.CASCADE,
                                    blank=True, null=True)


    PAYMENT_STATUS_CHOICES = (
        (PAYMENT_PENDING, 'Pending'),
        (PAYMENT_CAPTURED_PLACEHOLDER, 'Captured'),
        (PAYMENT_NOT_REQUIRED, 'Not required'),
    )
    payment_status = models.CharField(
        'payment status',
        max_length=20,
        choices=PAYMENT_STATUS_CHOICES,
        default=PAYMENT_PENDING,
    )

    DEPOSIT_STATUS_CHOICES = (
        (DEPOSIT_PENDING, 'Pending'),
        (DEPOSIT_HELD_PLACEHOLDER, 'Held'),
        (DEPOSIT_RETURNED_FULL, 'Returned in full'),
        (DEPOSIT_RETURNED_REDUCED, 'Returned with reduction'),
        (DEPOSIT_MEDIATION, 'Mediation'),
    )
    deposit_status = models.CharField(
        'deposit status',
        max_length=20,
        choices=DEPOSIT_STATUS_CHOICES,
        default=DEPOSIT_PENDING,
    )


    PRODUCT_STATUS_CHOICES = (
        (CONDITION_PENDING, 'Condition pending'),
        (CHECKOUT_VIDEO_ADDED, 'Checkout video added'),
        (RETURN_VIDEO_ADDED, 'Return video added'),
    )
    product_status = models.CharField(
        'product status',
        max_length=20,
        choices=PRODUCT_STATUS_CHOICES,
        default=CONDITION_PENDING,
    )

    # public view of transaction ref to avoid sequential numbers
    transaction_reference = models.CharField(max_length=25, default=unique_txn_ref_generator, db_index=True)
    
    transpact_text_status = models.CharField(max_length=500, blank=True, null=True)
    transpact_update_datetime = models.DateTimeField(blank=True, null=True)
    transpact_scraped_datetime = models.DateTimeField(blank=True, null=True)

    rental_start_date = models.DateField(blank=True, null=True)
    rental_end_date = models.DateField(blank=True, null=True)
    enquiry_message = models.TextField(blank=True, max_length=1000)

    checkout_condition_video_url = models.URLField(blank=True, max_length=500)
    return_condition_video_url = models.URLField(blank=True, max_length=500)

    # Rental-start (checkout) workflow evidence and handover verification
    checkout_borrower_video_url = models.URLField(blank=True, max_length=500)
    checkout_borrower_confirmed = models.BooleanField(default=False)
    checkout_handover_pin = models.CharField(max_length=8, blank=True)
    checkout_handover_pin_generated_at = models.DateTimeField(blank=True, null=True)
    checkout_handover_verified_at = models.DateTimeField(blank=True, null=True)

    # Return-day workflow evidence and handover verification
    return_borrower_video_url = models.URLField(blank=True, max_length=500)
    return_lender_video_url = models.URLField(blank=True, max_length=500)
    return_lender_confirmed = models.BooleanField(default=False)
    return_handover_pin = models.CharField(max_length=8, blank=True)
    return_handover_pin_generated_at = models.DateTimeField(blank=True, null=True)
    return_handover_verified_at = models.DateTimeField(blank=True, null=True)

    payment_collected_placeholder = models.BooleanField(default=False)
    deposit_collected_placeholder = models.BooleanField(default=False)
    payment_collection_requested_at = models.DateTimeField(blank=True, null=True)
    payment_collection_reference = models.CharField(max_length=120, blank=True)
    payment_placeholder_notes = models.TextField(blank=True, max_length=1000)
    deposit_placeholder_notes = models.TextField(blank=True, max_length=1000)
    deposit_resolution_notes = models.TextField(blank=True, max_length=1000)
    feedback_window_expires_at = models.DateTimeField(blank=True, null=True)
    contract_first_signer_reminder_at = models.DateTimeField(blank=True, null=True)
    contract_counterparty_reminder_at = models.DateTimeField(blank=True, null=True)
    return_verification_reminder_at = models.DateTimeField(blank=True, null=True)
    feedback_reminder_at = models.DateTimeField(blank=True, null=True)
    deposit_reminder_at = models.DateTimeField(blank=True, null=True)
    rental_ready_email_sent_at = models.DateTimeField(blank=True, null=True)
    rental_day_reminder_sent_for = models.DateField(blank=True, null=True)
    return_day_reminder_sent_for = models.DateField(blank=True, null=True)
    # Audit/idempotency markers for the no-response return resolution policy.
    return_auto_resolution_eod_alert_at = models.DateTimeField(blank=True, null=True)
    temporal_return_owned = models.BooleanField(default=False, db_index=True)
    return_auto_resolved_at = models.DateTimeField(blank=True, null=True)
    deposit_proposed_return_amount = models.FloatField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(999999)],
        help_text='Current lender proposal for deposit amount to return',
    )
    deposit_proposed_by_lender_at = models.DateTimeField(blank=True, null=True)
    deposit_proposal_contested_at = models.DateTimeField(blank=True, null=True)
    deposit_proposal_accepted_at = models.DateTimeField(blank=True, null=True)
    deposit_proposal_iteration_count = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(5)],
        help_text='Number of lender deposit proposal iterations used (max 5)',
    )

    # Placeholder Stripe Connect deposit setup/collection states
    CARD_NONE = 'NONE'
    CARD_READY = 'READY'
    CARD_FAILED = 'FAILED'
    CARD_SETUP_CHOICES = (
        (CARD_NONE, 'No deposit card on file'),
        (CARD_READY, 'Deposit card ready'),
        (CARD_FAILED, 'Card setup failed'),
    )
    deposit_card_setup_status = models.CharField(
        max_length=10,
        choices=CARD_SETUP_CHOICES,
        default=CARD_NONE,
        help_text='Placeholder status for borrower deposit card setup via Stripe Connect'
    )
    deposit_cardholder_name = models.CharField(max_length=120, blank=True)
    deposit_card_brand = models.CharField(max_length=20, blank=True)
    deposit_card_funding = models.CharField(max_length=20, blank=True, default='')
    deposit_card_last4 = models.CharField(max_length=4, blank=True)

    TEST_HOLD_NOT_RUN = 'NOT_RUN'
    TEST_HOLD_SUCCESS = 'SUCCESS'
    TEST_HOLD_FAILED = 'FAILED'
    TEST_HOLD_STATUS_CHOICES = (
        (TEST_HOLD_NOT_RUN, 'Not run'),
        (TEST_HOLD_SUCCESS, 'Successful'),
        (TEST_HOLD_FAILED, 'Failed'),
    )
    deposit_test_hold_status = models.CharField(
        max_length=10,
        choices=TEST_HOLD_STATUS_CHOICES,
        default=TEST_HOLD_NOT_RUN,
    )
    deposit_test_hold_amount = models.FloatField(default=0)
    deposit_test_hold_reference = models.CharField(max_length=120, blank=True)
    deposit_test_hold_at = models.DateTimeField(blank=True, null=True)
    COLLECT_NOT_RUN = 'NOT_RUN'
    COLLECT_SUCCESS = 'SUCCESS'
    COLLECT_FAILED = 'FAILED'
    COLLECT_STATUS_CHOICES = (
        (COLLECT_NOT_RUN, 'Not run'),
        (COLLECT_SUCCESS, 'Successful'),
        (COLLECT_FAILED, 'Failed'),
    )
    deposit_collection_status = models.CharField(
        max_length=10,
        choices=COLLECT_STATUS_CHOICES,
        default=COLLECT_NOT_RUN,
    )
    deposit_collection_requested_at = models.DateTimeField(blank=True, null=True)
    deposit_collection_reference = models.CharField(max_length=120, blank=True)
    
    # Stripe Connect fields for secure card handling
    stripe_setup_intent_id = models.CharField(
        max_length=100,
        blank=True,
        help_text='Stripe SetupIntent ID for card tokenization'
    )
    stripe_payment_method_id = models.CharField(
        max_length=100,
        blank=True,
        help_text='Stripe PaymentMethod ID for stored card'
    )
    stripe_customer_id = models.CharField(
        max_length=100,
        blank=True,
        help_text='Stripe Customer ID for reusable payment methods'
    )
    stripe_rental_transfer_id = models.CharField(max_length=120, blank=True)
    stripe_rental_transfer_status = models.CharField(max_length=20, blank=True, default='')
    stripe_rental_transfer_amount = models.FloatField(default=0)
    stripe_deposit_transfer_id = models.CharField(max_length=120, blank=True)
    stripe_deposit_transfer_status = models.CharField(max_length=20, blank=True, default='')
    stripe_deposit_transfer_amount = models.FloatField(default=0)
    
    # naming is wrong, but this is in case the orders are matched systematically rather than manually
    order_aggressive = models.ForeignKey(Order, on_delete=models.CASCADE,
                                        related_name='rel_order_aggressive',
                                        blank=True, null=True)

    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1), MaxValueValidator(9999)], default=1)
    
    # price for non-friends
    price = models.FloatField(validators=[MinValueValidator(0), MaxValueValidator(999999)])
    
    # price for friends (optional - if not set, same as regular price)
    friend_price = models.FloatField(
        validators=[MinValueValidator(0), MaxValueValidator(999999)],
        null=True,
        blank=True,
        help_text='Special price for friends. If not set, regular price applies to all.'
    )
    
    # deposit for non-friends
    deposit = models.FloatField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(999999)],
        help_text='Deposit required from non-friends'
    )
    
    # deposit for friends (optional - if not set, same as regular deposit)
    friend_deposit = models.FloatField(
        validators=[MinValueValidator(0), MaxValueValidator(999999)],
        null=True,
        blank=True,
        help_text='Special deposit for friends. If not set, regular deposit applies to all.'
    )
    
    # How far the lender is willing to deliver/travel (in km)
    delivery_distance_km = models.PositiveIntegerField(
        default=10,
        validators=[MinValueValidator(1), MaxValueValidator(1000)],
        help_text='Maximum distance in km the lender can deliver/travel'
    )
    delivery_cost = models.FloatField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(999999)],
        help_text='Computed delivery cost charged for this transaction'
    )
    rentalution_fee = models.FloatField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(999999)],
        help_text='Computed Rentalution service fee charged for this transaction'
    )
    
    total_weight = models.FloatField(default=0, validators=[MinValueValidator(0), MaxValueValidator(999999)])

    # TODO: add
    current_spot_value = models.FloatField(validators=[MinValueValidator(0), MaxValueValidator(999999)])
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    price_as_pct_spot_value = models.FloatField(validators=[MinValueValidator(0), MaxValueValidator(999999)])

    # Contract confirmation tracking
    lender_agreement_pending_at = models.DateTimeField(
        blank=True,
        null=True,
        help_text='When lender initiated agreement; awaiting their confirmation'
    )
    lender_agreed_at = models.DateTimeField(
        blank=True,
        null=True,
        help_text='When lender confirmed the contract'
    )
    renter_agreed_at = models.DateTimeField(
        blank=True,
        null=True,
        help_text='When borrower confirmed the contract'
    )
    
    # Deposit handling type
    DEPOSIT_HELD = 'HELD'
    DEPOSIT_HELD_AND_RETURNED = 'HELD_RTRN'
    DEPOSIT_TAKEN_AND_HELD = 'TAKEN_HELD'
    DEPOSIT_TAKEN_AND_RETURNED = 'TAKEN_RTRN'
    
    DEPOSIT_HANDLING_CHOICES = (
        (DEPOSIT_HELD, 'Held (no collection)'),
        (DEPOSIT_HELD_AND_RETURNED, 'Held (to be collected)'),
        (DEPOSIT_TAKEN_AND_HELD, 'Taken and held'),
        (DEPOSIT_TAKEN_AND_RETURNED, 'Taken and returned at end'),
    )
    
    deposit_handling = models.CharField(
        max_length=20,
        choices=DEPOSIT_HANDLING_CHOICES,
        default=DEPOSIT_HELD,
        help_text='How deposit is collected and managed'
    )
    
    # KYC verification tracking
    requires_kyc = models.BooleanField(
        default=False,
        help_text='Whether KYC verification is required for this high-risk rental'
    )
    requires_kyc_message = models.TextField(
        blank=True,
        max_length=500,
        help_text='Message about why KYC is required'
    )
    lender_kyc_verified = models.BooleanField(
        default=False,
        help_text='Whether lender has completed required KYC verification'
    )
    renter_kyc_verified = models.BooleanField(
        default=False,
        help_text='Whether borrower has completed required KYC verification'
    )

    created = models.DateField(auto_now_add=True)
    amended = models.DateField(auto_now=True)
    history = HistoricalRecords()
    
    def get_rental_length_days(self):
        """Calculate rental length in days"""
        if self.rental_start_date and self.rental_end_date:
            delta = self.rental_end_date - self.rental_start_date
            return delta.days + 1  # inclusive
        return 0

    def get_deposit_policy_tier(self):
        """Return the deposit policy tier for the current rental length."""
        rental_days = self.get_rental_length_days()
        if rental_days > 30:
            return 'long'
        if rental_days >= 7:
            return 'standard'
        return 'short'

    def requires_restricted_deposit_card(self):
        """7 to 30 day rentals need a restricted card mix for deposit handling."""
        return self.get_deposit_policy_tier() == 'standard'

    @staticmethod
    def is_restricted_deposit_card(card_brand, card_funding):
        brand = (card_brand or '').strip().lower()
        funding = (card_funding or '').strip().lower()
        return (
            (brand == 'visa' and funding == 'credit')
            or (brand == 'mastercard' and funding == 'credit')
        )

    @staticmethod
    def feedback_window_days():
        raw_days = getattr(settings, 'TRANSACTION_FEEDBACK_WINDOW_DAYS', 30)
        try:
            return max(1, int(raw_days))
        except (TypeError, ValueError):
            return 30

    def refresh_feedback_deadline(self, *, from_dt=None):
        base_dt = from_dt or timezone.now()
        self.feedback_window_expires_at = base_dt + timedelta(days=self.feedback_window_days())
        return self.feedback_window_expires_at
    
    def calculate_deposit_handling(self):
        """Determine deposit handling based on rental length."""
        policy_tier = self.get_deposit_policy_tier()

        if policy_tier == 'long':
            return self.DEPOSIT_TAKEN_AND_HELD
        if policy_tier == 'standard':
            return self.DEPOSIT_HELD_AND_RETURNED
        return self.DEPOSIT_HELD

    def validate_rental_length(self):
        """Validate rental length constraints."""
        rental_days = self.get_rental_length_days()
        errors = []

        if rental_days <= 0:
            errors.append('Please choose a valid rental date range.')
        elif rental_days > get_max_rental_days():
            errors.append(f'Rentals cannot exceed {get_max_rental_days()} days.')

        return errors

    def get_overdue_kind(self):
        today = self.workflow_today()
        if (self.transaction_status in (self.RENTAL_ENQUIRY, self.RENTAL_AGREED,
                                       self.RENTAL_DAY_AWAITING_VERIFICATION)
                and self.rental_start_date and today > self.rental_start_date
                and not self.checkout_handover_verified_at):
            return 'collection'
        if (self.transaction_status in (self.RENTAL_ONGOING, self.RENTAL_RETURN_DAY_AWAITING_VERIFICATION)
                and self.rental_end_date and today > self.rental_end_date
                and not self.return_handover_verified_at):
            return 'return'
        return ''

    def get_overdue_message(self):
        kind = self.get_overdue_kind()
        if kind == 'collection':
            return ('Past agreement date, transaction presumed not to occur. '
                    'No collection is recorded. Either participant can confirm that collection did not happen. '
                    'If it did happen, complete the collection verification below.')
        if kind == 'return':
            return ('Past return date. Has the renter returned the item? '
                    'Lender: if not, report non-return to start the dispute workflow. '
                    'If it was returned, complete the return evidence and verification below.')
        return ''

    def get_status_display_verbose(self):
        """Return richer user-facing status text for key workflow milestones."""
        overdue = self.get_overdue_kind()
        if overdue == 'collection':
            return 'Collection overdue — confirm whether it happened'
        if overdue == 'return':
            return 'Return overdue — confirm whether the item was returned'
        if self.transaction_status == self.RENTAL_ONGOING:
            return self.get_workflow_message() or self.get_transaction_status_display()
        if self.transaction_status == self.RENTAL_AGREED:
            has_lender_confirmed = bool(self.lender_agreed_at)
            has_borrower_confirmed = bool(self.renter_agreed_at)
            has_card_ready = self.has_verified_payment_card()

            if has_lender_confirmed and has_borrower_confirmed and has_card_ready:
                return self.get_workflow_message().rstrip('.')

            if has_lender_confirmed and has_borrower_confirmed:
                return 'Rental agreed, next step is borrower card setup'
            if has_lender_confirmed:
                return 'Rental agreed, next step is borrower confirmation'

        return self.get_transaction_status_display()

    def get_workflow_stage_number(self):
        status = self.transaction_status
        missing_rental_voided = (
            status == self.CANCEL_ACCEPTED
            and '[MISSING_RENTAL_VOIDED]' in (self.deposit_resolution_notes or '')
        )
        if status == self.RENTAL_ENQUIRY:
            return 1
        if status == self.RENTAL_AGREED:
            if (self.lender_agreed_at and self.renter_agreed_at
                    and self.has_verified_payment_card() and self.rental_start_date
                    and self.workflow_today() >= self.rental_start_date):
                return 5
            if self.renter_agreed_at:
                return 4
            if self.lender_agreed_at:
                return 3
            return 2
        if status == self.RENTAL_ONGOING and self.rental_end_date and self.workflow_today() >= self.rental_end_date:
            return 6
        if status in (
            self.RENTAL_DAY_AWAITING_VERIFICATION,
            self.RENTAL_ONGOING,
        ):
            return 5
        if status in (
            self.RENTAL_RETURN_DAY_AWAITING_VERIFICATION,
            self.RENTAL_RETURNED_DEPOSIT_PENDING,
            self.RENTAL_RETURNED_DEPOSIT_RETURNED,
            self.RENTAL_RETURNED_DEPOSIT_CONTESTED,
            self.DISPUTE_REQUESTED,
            self.RENTAL_PROCESS_COMPLETED_ONE_SIDED,
        ):
            return 6
        if status in (
            self.AWAITING_FEEDBACK,
            self.FEEDBACK_ONE_SIDED,
            self.RENTAL_PROCESS_COMPLETED,
            self.RENTAL_PROCESS_COMPLETED_NO_FEEDBACK,
            self.DISPUTE_DECIDED,
        ) or missing_rental_voided:
            return 7
        return 1

    def get_workflow_stage_label(self):
        if self.transaction_status == self.CANCEL_ACCEPTED:
            return 'Cancelled'
        if self.transaction_status == self.RENTAL_ONGOING:
            return self.get_workflow_message().rstrip('.') or self.WORKFLOW_STAGE_LABELS[5]
        if (
            self.transaction_status == self.RENTAL_AGREED
            and self.lender_agreed_at
            and self.renter_agreed_at
            and self.has_verified_payment_card()
        ):
            return self.get_workflow_message().rstrip('.')
        return self.WORKFLOW_STAGE_LABELS.get(self.get_workflow_stage_number(), 'Workflow step')

    def _workflow_step_display_date(self, step):
        if step == 1:
            return self.created
        if step in (2, 3):
            if self.transaction_status == self.RENTAL_AGREED:
                return 'Earliest start: now'
            return 'TBC'
        if step == 4:
            if self.deposit_test_hold_at:
                return self.deposit_test_hold_at
            if self.transaction_status == self.RENTAL_AGREED and self.renter_agreed_at:
                return 'Available now (contracts signed)'
            return 'TBC'
        if step == 5:
            if self.payment_collection_requested_at:
                return self.payment_collection_requested_at
            if self.rental_start_date:
                return self.rental_start_date
            return 'TBC'
        if step == 6:
            if self.rental_end_date:
                return self.rental_end_date
            return 'TBC'
        if self.transaction_status in (self.AWAITING_FEEDBACK, self.RENTAL_PROCESS_COMPLETED):
            return self.amended
        return 'TBC'

    def _format_workflow_step_display_date(self, value):
        if value is None:
            return 'TBC'
        if isinstance(value, str):
            return value
        try:
            return value.strftime('%b %d, %Y %H:%M')
        except AttributeError:
            return str(value)

    # These actions use the same prerequisites in HTML and API handlers.
    GUARDED_WORKFLOW_ACTIONS = frozenset({
        'confirm_no_collection',
        'initiate_rental', 'confirm_checkout_evidence', 'submit_checkout_borrower_evidence',
        'verify_checkout_handover_pin', 'submit_return_borrower_evidence',
        'confirm_return_evidence', 'submit_lender_return_evidence', 'verify_return_handover_pin',
        'propose_deposit_return', 'agree_deposit_return', 'contest_deposit_return',
        'report_missing_rental', 'report_missing_return', 'collect_deposit',
        'confirm_renter_contract', 'reinitiate_lender_contract',
    })

    def get_allowed_actions(self):
        return list(dict.fromkeys(
            self.get_allowed_actions_for_user(self.user_passive)
            + self.get_allowed_actions_for_user(self.user_aggressive)
        ))

    def ensure_checkout_pin(self):
        self.refresh_from_db()
        if (self.transaction_status == self.RENTAL_DAY_AWAITING_VERIFICATION
                and (self.checkout_borrower_confirmed or self.checkout_borrower_video_url)
                and self.checkout_funds_ready() and not self.checkout_handover_pin):
            pin = ''.join(random.SystemRandom().choices(string.digits, k=6))
            # Do not replace a code another request has already generated.
            type(self).objects.filter(pk=self.pk, checkout_handover_pin='',
                                      transaction_status=self.RENTAL_DAY_AWAITING_VERIFICATION).update(
                checkout_handover_pin=pin, checkout_handover_pin_generated_at=timezone.now(),
                amended=timezone.now(),
            )
            self.refresh_from_db()

    @staticmethod
    def workflow_today():
        return timezone.localtime(timezone.now(), ZoneInfo('Europe/London')).date()

    def get_contract_deadline(self):
        if not self.lender_agreed_at:
            return None
        deadline = self.lender_agreed_at + timedelta(hours=24)
        if self.rental_start_date:
            end_of_day = timezone.make_aware(
                datetime.combine(self.rental_start_date + timedelta(days=1), time.min)
                - timedelta(seconds=1), ZoneInfo('Europe/London'),
            )
            deadline = min(deadline, end_of_day)
        return deadline

    def needs_payment_card(self):
        return any((self.deposit > 0, self.price > 0,
                    (self.delivery_cost or 0) > 0, (self.rentalution_fee or 0) > 0))

    def has_verified_payment_card(self):
        return not self.needs_payment_card() or (
            self.deposit_card_setup_status == self.CARD_READY
            and self.deposit_test_hold_status == self.TEST_HOLD_SUCCESS
        )

    def checkout_funds_ready(self):
        payment_due = ((self.quantity or 0) * (self.price or 0)) + (self.delivery_cost or 0) + (self.rentalution_fee or 0)
        payment_ready = payment_due <= 0 or self.payment_status == self.PAYMENT_CAPTURED_PLACEHOLDER
        deposit_ready = self.deposit <= 0 or bool(
            self.deposit_collected_placeholder
            or self.deposit_collection_status == self.COLLECT_SUCCESS
            or self.deposit_status == self.DEPOSIT_HELD_PLACEHOLDER
        )
        return payment_ready and deposit_ready

    def get_checkout_handover_safety(self):
        """A deliberately unambiguous status for lender collection decisions."""
        if self.checkout_handover_verified_at:
            return {
                'state': 'complete', 'title': 'Handover completed',
                'detail': 'The collection handover has been verified.',
            }
        if not self.checkout_funds_ready():
            missing = []
            payment_due = ((self.quantity or 0) * (self.price or 0)) + (self.delivery_cost or 0) + (self.rentalution_fee or 0)
            if payment_due > 0 and self.payment_status != self.PAYMENT_CAPTURED_PLACEHOLDER:
                missing.append('rental payment')
            if self.deposit > 0 and not (
                self.deposit_collected_placeholder or self.deposit_collection_status == self.COLLECT_SUCCESS
                or self.deposit_status == self.DEPOSIT_HELD_PLACEHOLDER
            ):
                missing.append('deposit')
            return {
                'state': 'blocked', 'title': 'Do not hand over the item',
                'detail': '{} not confirmed yet.'.format(' and '.join(missing).capitalize()),
            }
        if not self.checkout_handover_pin:
            return {
                'state': 'waiting', 'title': 'Funds secured — waiting for collection code',
                'detail': 'The borrower must complete the checkout evidence step before the code is shown.',
            }
        return {
            'state': 'ready', 'title': 'Safe to hand over',
            'detail': 'Rental payment and deposit are confirmed. Verify the borrower’s collection code to complete handover.',
        }

    def get_workflow_message(self):
        if self.transaction_status == self.CANCEL_ACCEPTED:
            if '[NO_COLLECTION_CONFIRMED]' in (self.deposit_resolution_notes or ''):
                return 'This booking was cancelled because collection did not happen.'
            return 'This booking has been cancelled.'
        if self.get_overdue_kind():
            return self.get_overdue_message()
        today = self.workflow_today()
        if self.transaction_status == self.RENTAL_AGREED:
            if not self.lender_agreed_at:
                return 'Awaiting lender contract confirmation.'
            if not self.renter_agreed_at:
                deadline = self.get_contract_deadline()
                if deadline and timezone.now() > deadline:
                    return 'Borrower confirmation expired. The lender can re-send the confirmation request.'
                return 'Awaiting borrower contract confirmation.'
            if not self.has_verified_payment_card():
                return 'Awaiting borrower payment card verification before collection.'
            if self.rental_start_date and today >= self.rental_start_date:
                return 'Collection due. Lender: submit checkout evidence; borrower: review it before sharing the collection code.'
            return 'All required steps complete, awaiting rental day.'
        if self.transaction_status == self.RENTAL_DAY_AWAITING_VERIFICATION:
            if not self.checkout_condition_video_url:
                if not self.has_verified_payment_card():
                    return 'Awaiting borrower payment card verification before collection.'
                if not self.rental_start_date or today < self.rental_start_date:
                    return 'Awaiting rental day for lender checkout evidence.'
                return 'Collection due. Lender: submit checkout evidence; borrower: review it before sharing the collection code.'
            if not (self.checkout_borrower_confirmed or self.checkout_borrower_video_url):
                return 'Awaiting borrower agreement or checkout counter-evidence.'
            if not self.checkout_funds_ready():
                return 'Awaiting rental payment and deposit hold before the collection code is available.'
            return 'Condition accepted. Borrower: share the collection code with the lender to complete handover.'
        if self.transaction_status == self.RENTAL_ONGOING:
            if self.rental_end_date and today == self.rental_end_date:
                return 'Return due today. Borrower: submit return evidence.'
            if self.rental_end_date and today > self.rental_end_date:
                return f'Return due on {self.rental_end_date:%d %b %Y}. Borrower: submit return evidence.'
            if self.rental_end_date:
                return f'Rental commenced, awaiting return day on {self.rental_end_date:%d %b %Y}.'
        if self.transaction_status == self.RENTAL_RETURN_DAY_AWAITING_VERIFICATION:
            if not self.return_borrower_video_url:
                return 'Awaiting borrower return evidence. Borrower: submit return evidence for the lender to review.'
            if not self.return_handover_pin:
                return 'Awaiting lender agreement or return counter-evidence.'
            return 'Condition accepted. Lender: share the return code with the borrower to complete handover.'
        if self.transaction_status == self.RENTAL_RETURNED_DEPOSIT_PENDING:
            if self.temporal_return_owned and self.return_auto_resolved_at:
                return 'The return was automatically resolved. The deposit return is being processed.'
            if not self.deposit_proposed_by_lender_at:
                return 'Return completed. Awaiting lender deposit return proposal.'
            return 'Awaiting borrower acceptance or contest of the deposit return proposal.'
        if self.transaction_status == self.RENTAL_RETURNED_DEPOSIT_CONTESTED:
            return 'Deposit proposal contested. Lender: update the proposal or escalate the dispute.'
        return ''

    def get_allowed_actions_for_user(self, user):
        if user is None or not getattr(user, 'is_authenticated', False):
            return []
        is_lender = user.id == self.user_passive_id
        is_renter = user.id == self.user_aggressive_id
        if not (is_lender or is_renter):
            return []
        status = self.transaction_status
        today = self.workflow_today()
        start_due = bool(self.rental_start_date and today >= self.rental_start_date)
        return_due = bool(self.rental_end_date and today >= self.rental_end_date)
        actions = []
        if self.get_overdue_kind() == 'collection':
            actions.append('confirm_no_collection')
        if status == self.RENTAL_ENQUIRY:
            if is_lender:
                actions.extend(['agree_rental', 'reject_enquiry'])
            actions.append('request_cancellation')
        elif status == self.RENTAL_AGREED:
            deadline = self.get_contract_deadline()
            expired = bool(deadline and timezone.now() > deadline)
            if is_lender and not self.lender_agreed_at:
                actions.append('confirm_lender_contract')
            if (is_lender and self.lender_agreed_at and not self.renter_agreed_at and expired
                    and (not self.rental_start_date or today <= self.rental_start_date)):
                actions.append('reinitiate_lender_contract')
            if is_renter and self.lender_agreed_at and not self.renter_agreed_at and not expired:
                actions.extend(['confirm_renter_contract', 'reject_rental_agreement'])
            if is_lender and self.lender_agreed_at and self.renter_agreed_at and start_due and self.has_verified_payment_card():
                actions.append('initiate_rental')
            actions.append('send_message')
        elif status == self.RENTAL_DAY_AWAITING_VERIFICATION:
            if is_lender and not self.checkout_condition_video_url and start_due and self.has_verified_payment_card():
                actions.append('initiate_rental')
            if is_renter and not self.checkout_funds_ready():
                actions.extend(['change_payment_card', 'retry_rental_payment'])
            if is_renter and self.checkout_condition_video_url:
                actions.extend(['confirm_checkout_evidence', 'submit_checkout_borrower_evidence'])
            if is_lender and self.checkout_handover_pin and self.checkout_funds_ready():
                actions.append('verify_checkout_handover_pin')
        elif status == self.RENTAL_ONGOING:
            if is_renter and return_due:
                actions.append('submit_return_borrower_evidence')
        elif status == self.RENTAL_RETURN_DAY_AWAITING_VERIFICATION:
            if is_lender and self.return_borrower_video_url:
                actions.extend(['confirm_return_evidence', 'submit_lender_return_evidence'])
            if is_renter:
                actions.append('submit_return_borrower_evidence')
                if self.return_handover_pin:
                    actions.append('verify_return_handover_pin')
        elif status in (self.RENTAL_RETURNED_DEPOSIT_PENDING, self.RENTAL_RETURNED_DEPOSIT_CONTESTED):
            if self.deposit > 0 and not (self.temporal_return_owned and self.return_auto_resolved_at):
                if is_lender and (self.deposit_proposal_iteration_count or 0) < 5:
                    actions.append('propose_deposit_return')
                if is_renter and status == self.RENTAL_RETURNED_DEPOSIT_PENDING and self.deposit_proposed_by_lender_at:
                    actions.extend(['agree_deposit_return', 'contest_deposit_return'])
                actions.append('raise_deposit_dispute_admin')
        elif status in (self.AWAITING_FEEDBACK, self.FEEDBACK_ONE_SIDED):
            actions.append('submit_feedback')
        if is_renter and status in (self.RENTAL_ENQUIRY, self.RENTAL_AGREED) and self.needs_payment_card() and not self.deposit_collected_placeholder:
            actions.extend(['add_deposit_card', 'use_existing_card', 'confirm_stripe_card'])
        if is_lender and status in (self.RENTAL_AGREED, self.RENTAL_DAY_AWAITING_VERIFICATION,
                                   self.RENTAL_ONGOING, self.RENTAL_RETURN_DAY_AWAITING_VERIFICATION,
                                   self.RENTAL_RETURNED_DEPOSIT_PENDING) and self.deposit > 0 and start_due and self.has_verified_payment_card() and not self.deposit_collected_placeholder and self.deposit_collection_status != self.COLLECT_SUCCESS:
            actions.append('collect_deposit')
        if is_lender and self.deposit > 0 and status in (self.RENTAL_RETURNED_DEPOSIT_CONTESTED, self.DISPUTE_REQUESTED):
            actions.append('secure_dispute_funds')
        if is_renter and status in (self.RENTAL_ENQUIRY, self.RENTAL_AGREED, self.RENTAL_DAY_AWAITING_VERIFICATION) and self.rental_start_date and today > self.rental_start_date and not self.checkout_handover_verified_at:
            actions.append('report_missing_rental')
        if (is_lender and status in (self.RENTAL_ONGOING, self.RENTAL_RETURN_DAY_AWAITING_VERIFICATION)
                and return_due and not self.return_handover_verified_at):
            actions.append('report_missing_return')
        if is_renter and status == self.CANCEL_ACCEPTED and '[MISSING_RENTAL_VOIDED]' in (self.deposit_resolution_notes or ''):
            actions.append('submit_feedback')
        return list(dict.fromkeys(actions))

    def get_workflow_payload(self):
        current = self.get_workflow_stage_number()
        cancellation_banner = None
        if self.transaction_status == self.CANCEL_REQUESTED:
            cancellation_banner = {
                'label': 'Cancellation requested',
                'user': 'System',
                'status': 'Awaiting cancellation outcome',
                'badge': 'badge-warning',
                'row_class': 'table-warning',
                'date': self.amended,
            }
        elif self.transaction_status == self.CANCEL_ACCEPTED:
            cancellation_banner = {
                'label': 'Rental cancelled',
                'user': 'System',
                'status': 'Cancelled',
                'badge': 'badge-warning',
                'row_class': 'table-warning',
                'date': self.amended,
            }
        timeline = [
            {
                'step': step,
                'label': (
                    self.get_workflow_stage_label()
                    if step == current
                    else self.WORKFLOW_STAGE_LABELS.get(step, 'Workflow step')
                ),
                'help_text': (
                    'The rental is fully prepared. Nothing else is required until the rental day.'
                    if (step == current and self.transaction_status == self.RENTAL_AGREED
                        and self.lender_agreed_at and self.renter_agreed_at
                        and self.has_verified_payment_card() and self.rental_start_date
                        and self.workflow_today() < self.rental_start_date)
                    else self.get_workflow_message() if step == current and self.get_workflow_message()
                    else self.WORKFLOW_STAGE_HELP_TEXT.get(step, '')
                ),
                'current': step == current,
                'done': step < current,
                'display_date': self._format_workflow_step_display_date(
                    self._workflow_step_display_date(step)
                ),
            }
            for step in range(1, 8)
        ]
        return {
            'current_stage': current,
            'current_label': self.get_workflow_stage_label(),
            'message': self.get_workflow_message(),
            'overdue_kind': self.get_overdue_kind(),
            'today': self.workflow_today().isoformat(),
            'contract_deadline': self.get_contract_deadline().isoformat() if self.get_contract_deadline() else None,
            'timeline': timeline,
            'allowed_actions': self.get_allowed_actions(),
            'cancellation_banner': cancellation_banner,
            'rental_terms': self.get_rental_terms(),
        }

    def get_rental_terms(self):
        """Canonical, booking-specific rental terms for web and mobile clients."""
        return_date = self.rental_end_date.strftime('%-d %B %Y') if self.rental_end_date else 'the agreed return date'
        deposit = f'£{float(self.deposit or 0):.2f}'
        return [
            {'title': 'Condition on Collection', 'body': 'You agree that you have inspected and accepted the item in its current condition. Any existing damage, wear, or faults are noted at collection.'},
            {'title': 'Use and Care', 'body': 'You agree to use the item only for its intended purpose and to exercise reasonable care and diligence to preserve it.'},
            {'title': 'Normal Wear and Tear', 'body': 'Normal wear and tear is accepted. This includes minor surface scratches, dust marks, fading from use, and other minor cosmetic changes resulting from ordinary use.'},
            {'title': 'Damage Beyond Wear and Tear', 'body': 'You are responsible for damage beyond normal wear and tear, including broken parts, cracks, dents, stains, burns, or mechanical or electrical failure caused by misuse, neglect, or accident.'},
            {'title': 'Return Condition', 'body': 'You agree to return the item in the same condition as received, allowing for normal wear and tear.'},
            {'title': 'Return Date and Time', 'body': f'The item must be returned on or before {return_date}. Late returns are not permitted and may incur additional charges.'},
            {'title': 'Return Location', 'body': 'You agree to return the item to the location specified by the lender.'},
            {'title': 'Deposit', 'body': f'A deposit of {deposit} will be held during this rental as security against damage beyond normal wear and tear.'},
            {'title': 'Deposit Return and Presumed Return', 'body': 'Rentalution presumes that the item is returned on the agreed return date unless a return problem is reported through the booking. At 21:00 UK time on that date, the lender will be reminded to report any missing return, damage, or other issue. If no problem is reported by 23:30 UK time, Rentalution will automatically return the full deposit and close the booking. Reporting a problem before that deadline stops automatic resolution; the deposit may then be partially or fully retained or returned in line with the resolution or dispute outcome.'},
            {'title': 'Loss or Theft', 'body': 'You agree to be fully responsible for any loss or theft of the item during the rental period.'},
            {'title': 'Insurance', 'body': 'It is recommended that you arrange appropriate insurance coverage during the rental period.'},
            {'title': 'Disputes', 'body': 'Disputes regarding item condition, missing return, missing rental, or deposit return are handled through the transaction flow first. If unresolved, they may be escalated to the dispute team and the deposit may be retained until the outcome is final.'},
        ]

    def get_workflow_timeline(self):
        return self.get_workflow_payload()['timeline']

    def __str__(self):
        return self.transaction_reference


class WorkflowEvent(models.Model):
    """A durable event awaiting delivery to the rental workflow."""

    event_id = models.UUIDField(unique=True, editable=False, default=uuid.uuid4)
    transaction = models.ForeignKey(Transaction, on_delete=models.CASCADE, related_name='workflow_events')
    event_type = models.CharField(max_length=100)
    payload = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)

    class Meta:
        indexes = [models.Index(fields=['delivered_at', 'created_at'], name='workflow_event_pending_idx')]


class PaymentAttempt(models.Model):
    STATUS_SUCCESS = 'SUCCESS'
    STATUS_FAILURE = 'FAILURE'
    STATUS_PENDING = 'PENDING'
    STATUS_CHOICES = (
        (STATUS_SUCCESS, 'Success'),
        (STATUS_FAILURE, 'Failure'),
        (STATUS_PENDING, 'Pending'),
    )

    POINT_CARD_SETUP = 'card_setup'
    POINT_DEPOSIT_AUTH = 'deposit_auth'
    POINT_RENTAL_CAPTURE = 'rental_capture'
    POINT_DEPOSIT_SETTLEMENT = 'deposit_settlement'
    POINT_VERIFICATION = 'verification_charge'
    POINT_CHOICES = (
        (POINT_CARD_SETUP, 'Card setup'),
        (POINT_DEPOSIT_AUTH, 'Deposit authorization'),
        (POINT_RENTAL_CAPTURE, 'Rental capture'),
        (POINT_DEPOSIT_SETTLEMENT, 'Deposit settlement'),
        (POINT_VERIFICATION, 'Verification charge'),
    )

    transaction = models.ForeignKey('Transaction', on_delete=models.CASCADE, related_name='payment_attempts')
    created_at = models.DateTimeField(auto_now_add=True)
    stripe_object_id = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES)
    failure_point = models.CharField(max_length=32, choices=POINT_CHOICES)
    card_brand = models.CharField(max_length=40, blank=True)
    card_funding = models.CharField(max_length=20, blank=True)
    amount = models.FloatField(default=0)
    currency = models.CharField(max_length=8, default='gbp')
    error_message = models.TextField(blank=True)
    context = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ('-created_at',)

    def __str__(self):
        return f'{self.transaction.transaction_reference} {self.failure_point} {self.status}'


class StripeSettlement(models.Model):
    """Auditable, idempotent record of money due to a lender via Connect."""
    KIND_RENTAL = 'rental'
    KIND_DEPOSIT = 'deposit'
    KIND_CHOICES = ((KIND_RENTAL, 'Rental proceeds'), (KIND_DEPOSIT, 'Deposit award'))
    STATUS_PENDING = 'pending'
    STATUS_SUCCEEDED = 'succeeded'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = (
        (STATUS_PENDING, 'Pending'), (STATUS_SUCCEEDED, 'Succeeded'), (STATUS_FAILED, 'Failed'),
    )

    transaction = models.ForeignKey('Transaction', on_delete=models.CASCADE, related_name='stripe_settlements')
    kind = models.CharField(max_length=16, choices=KIND_CHOICES)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING)
    gross_amount = models.FloatField(default=0)
    stripe_fee = models.FloatField(default=0)
    net_transfer_amount = models.FloatField(default=0)
    platform_shortfall = models.FloatField(default=0)
    payment_intent_id = models.CharField(max_length=120, blank=True)
    charge_id = models.CharField(max_length=120, blank=True)
    balance_transaction_id = models.CharField(max_length=120, blank=True)
    transfer_id = models.CharField(max_length=120, blank=True)
    idempotency_key = models.CharField(max_length=160, unique=True)
    failure_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('-created_at',)
        constraints = [models.UniqueConstraint(fields=('transaction', 'kind'), name='one_connect_settlement_per_kind')]

    def __str__(self):
        return f'{self.transaction.transaction_reference} {self.kind} {self.status}'


class DisputeCase(models.Model):
    REASON_MISSING_RENTAL = 'missing_rental'
    REASON_MISSING_RETURN = 'missing_return'
    REASON_DEPOSIT_CONTEST = 'deposit_contest'
    REASON_GENERAL = 'general'
    REASON_DISPUTE_TEAM = 'dispute_team'

    REASON_CODE_CHOICES = (
        (REASON_MISSING_RENTAL, 'Missing rental'),
        (REASON_MISSING_RETURN, 'Missing return'),
        (REASON_DEPOSIT_CONTEST, 'Deposit contest'),
        (REASON_GENERAL, 'General dispute'),
        (REASON_DISPUTE_TEAM, 'Dispute team review'),
    )

    STATUS_OPEN = 'open'
    STATUS_NEEDS_INFO = 'needs_info'
    STATUS_UNDER_REVIEW = 'under_review'
    STATUS_ESCALATED = 'escalated'
    STATUS_RESOLVED = 'resolved'
    STATUS_CLOSED = 'closed'

    STATUS_CHOICES = (
        (STATUS_OPEN, 'Open'),
        (STATUS_NEEDS_INFO, 'Needs info'),
        (STATUS_UNDER_REVIEW, 'Under review'),
        (STATUS_ESCALATED, 'Escalated'),
        (STATUS_RESOLVED, 'Resolved'),
        (STATUS_CLOSED, 'Closed'),
    )

    OUTCOME_PENDING = 'pending'
    OUTCOME_LENDER = 'lender'
    OUTCOME_BORROWER = 'borrower'
    OUTCOME_SPLIT = 'split'
    OUTCOME_VOID = 'void'
    OUTCOME_REFUND = 'refund'
    OUTCOME_OTHER = 'other'

    OUTCOME_CHOICES = (
        (OUTCOME_PENDING, 'Pending'),
        (OUTCOME_LENDER, 'Lender favoured'),
        (OUTCOME_BORROWER, 'Borrower favoured'),
        (OUTCOME_SPLIT, 'Split outcome'),
        (OUTCOME_VOID, 'Void / no payout'),
        (OUTCOME_REFUND, 'Refund / release'),
        (OUTCOME_OTHER, 'Other'),
    )

    transaction = models.ForeignKey(
        Transaction,
        related_name='dispute_cases',
        on_delete=models.CASCADE,
    )
    case_number = models.CharField(max_length=32, unique=True, db_index=True)
    reason_code = models.CharField(max_length=32, choices=REASON_CODE_CHOICES, default=REASON_GENERAL)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_OPEN)
    outcome = models.CharField(max_length=20, choices=OUTCOME_CHOICES, default=OUTCOME_PENDING)
    owner = models.ForeignKey(
        'auth.User',
        related_name='owned_dispute_cases',
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
    )
    raised_by = models.ForeignKey(
        'auth.User',
        related_name='raised_dispute_cases',
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
    )
    resolved_by = models.ForeignKey(
        'auth.User',
        related_name='resolved_dispute_cases',
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
    )
    summary = models.TextField(blank=True, default='')
    resolution_notes = models.TextField(blank=True, default='')
    internal_resolution_notes = models.TextField(blank=True, default='')
    external_resolution_notes = models.TextField(blank=True, default='')
    lender_final_statement_at = models.DateTimeField(blank=True, null=True)
    borrower_final_statement_at = models.DateTimeField(blank=True, null=True)
    evidence_bundle = models.JSONField(blank=True, default=dict)
    deposit_return_amount = models.FloatField(default=0)
    payment_offset_amount = models.FloatField(default=0)
    sla_due_at = models.DateTimeField(blank=True, null=True)
    escalated_at = models.DateTimeField(blank=True, null=True)
    resolved_at = models.DateTimeField(blank=True, null=True)
    closed_at = models.DateTimeField(blank=True, null=True)
    created = models.DateTimeField(auto_now_add=True)
    amended = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.case_number

    @staticmethod
    def next_case_number():
        prefix = 'DCASE'
        existing = DisputeCase.objects.order_by('-id').values_list('id', flat=True).first() or 0
        return f'{prefix}-{existing + 1:06d}'

    def save(self, *args, **kwargs):
        if not self.case_number:
            self.case_number = self.next_case_number()
        super().save(*args, **kwargs)

class TransactionImage(models.Model):
    transaction = models.ForeignKey(Transaction, on_delete=models.CASCADE, blank=True, null=True)
    image = models.ImageField(upload_to=RandomFileName('images/transactions/'))

class TransactionCharge(models.Model):
    transaction = models.ForeignKey(Transaction, on_delete=models.CASCADE, blank=True, null=True)
    transaction_fee = models.ForeignKey(TransactionFee, on_delete=models.CASCADE, blank=True, null=True)
    user_to_pay = models.ForeignKey('auth.User', 
                                    related_name='user_to_pay',
                                    on_delete=models.CASCADE)
    price = models.FloatField(default=0, validators=[MinValueValidator(0), MaxValueValidator(999999)])

class TransactionMessage(models.Model):
    user_from = models.ForeignKey('auth.User', 
                                    related_name='message_user_from',
                                    on_delete=models.CASCADE) 
    user_to = models.ForeignKey('auth.User', 
                                    related_name='message_user_to',
                                    on_delete=models.CASCADE)
    transaction = models.ForeignKey(Transaction, on_delete=models.CASCADE, blank=True, null=True)
    subject = models.CharField(blank=True, max_length=150) 
    description = models.TextField(blank=True, max_length=2500) 
    created = models.DateTimeField(auto_now_add=True, db_index=True)
    email_to_sender = models.BooleanField(default=False)
    read_by_user_to = models.BooleanField(default=False)
    email_to_recepient = models.BooleanField(default=False)
    include_admin = models.BooleanField(default=False)
    private_to_sender = models.BooleanField(
        default=False,
        help_text='If true, only the sender and admin should be able to see this message on the transaction view.',
    )
    is_system_generated = models.BooleanField(default=False)
    moderation_hidden = models.BooleanField(
        default=False,
        db_index=True,
        help_text='Hidden from members following a confirmed moderation decision.',
    )
    history = HistoricalRecords()


class TransactionMessageImage(models.Model):
    ROLE_LENDER = 'lender'
    ROLE_BORROWER = 'borrower'
    ROLE_SYSTEM = 'system'
    UPLOADER_ROLE_CHOICES = (
        (ROLE_LENDER, 'Lender'),
        (ROLE_BORROWER, 'Borrower'),
        (ROLE_SYSTEM, 'System'),
    )

    txn_message = models.ForeignKey(TransactionMessage, related_name='txn_msg_img', on_delete=models.CASCADE, blank=True, null=True)
    transaction = models.ForeignKey(
        Transaction,
        related_name='evidence_items',
        on_delete=models.CASCADE,
        blank=True,
        null=True,
    )
    image = models.ImageField(
        upload_to=RandomFileName('images/txn_msg/'),
        blank=True,
        null=True,
        validators=[validate_image_size],
        help_text='Max 5 MB'
    )
    video = models.FileField(
        upload_to=RandomFileName('videos/txn_msg/'),
        blank=True,
        null=True,
        validators=[validate_video_size],
        help_text='Max 50 MB. Optimized/display version.'
    )
    video_preview = models.FileField(upload_to=RandomFileName('videos/txn_preview/'), blank=True)
    preview_status = models.CharField(max_length=12, default='pending', choices=[
        ('pending', 'Preparing'), ('processing', 'Processing'), ('ready', 'Ready'), ('failed', 'Unavailable'),
    ])
    preview_updated_at = models.DateTimeField(null=True, blank=True)

    @property
    def video_download_url(self):
        from django.core import signing
        from django.urls import reverse
        from urllib.parse import urlencode
        if not (self.video_raw or self.video):
            return self.external_video_url
        token = signing.dumps(self.pk, salt='transaction-video-download')
        return reverse('transaction:download_video', args=[self.pk]) + '?' + urlencode({'token': token})

    video_raw = models.FileField(
        upload_to=RandomFileName('videos/txn_msg_raw/'),
        blank=True,
        null=True,
        help_text='Raw/uncompressed video archive for verification purposes. Chain of custody.'
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    captured_at = models.DateTimeField(blank=True, null=True)
    capture_device = models.CharField(max_length=120, blank=True)
    checksum_sha256 = models.CharField(max_length=64, blank=True)
    uploader_role = models.CharField(max_length=12, choices=UPLOADER_ROLE_CHOICES, blank=True)
    evidence_stage = models.CharField(max_length=40, blank=True)
    external_video_url = models.URLField(blank=True, max_length=500)
    active = models.BooleanField(default=True)
    archived_at = models.DateTimeField(blank=True, null=True, db_index=True)
    archive_expires_at = models.DateTimeField(blank=True, null=True, db_index=True)
    archive_manifest = models.JSONField(default=dict, blank=True)
    first_image = models.BooleanField(default=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    def _save_shared_video_archive(self):
        if (self.video and self.video_raw
                and not self.video._committed and not self.video_raw._committed
                and self.video.file is self.video_raw.file):
            # Both fields reference the same preserved upload. Only the derived
            # preview is a second stored file; do not duplicate/move the upload.
            self.video.save(self.video.name, self.video.file, save=False)
            self.video_raw = self.video.name

    def _queue_video_preview(self):
        from django.db import transaction
        def enqueue():
            from .video import queue_video_preview
            try:
                queue_video_preview(self.pk)
            except Exception:
                import logging
                logging.getLogger(__name__).exception('Unable to queue video preview %s', self.pk)
                type(self).objects.filter(pk=self.pk).update(preview_status='failed')
        transaction.on_commit(enqueue)

    def saveNoImageModification(self, *args, **kwargs):
        new_video = self.pk is None and bool(self.video)
        if new_video:
            validate_video_size(self.video)
        self._save_shared_video_archive()
        super(TransactionMessageImage, self).save(*args, **kwargs)
        if new_video:
            self._queue_video_preview()

    def save(self, *args, **kwargs):
        new_video = self.pk is None and bool(self.video)
        if new_video:
            validate_video_size(self.video)
        self._save_shared_video_archive()
        # Check if we should skip image processing (used by async task)
        skip_processing = getattr(self, '_skip_image_processing', False)
        
        if self.video and not self.image:
            super(TransactionMessageImage, self).save(*args, **kwargs)
            if new_video:
                self._queue_video_preview()
            return

        if not self.image:
            super(TransactionMessageImage, self).save(*args, **kwargs)
            return
        
        # If image is new and we haven't already processed it, save it first then queue async processing
        if not skip_processing and self.pk is None:  # New object
            super(TransactionMessageImage, self).save(*args, **kwargs)
            # Queue async image processing task
            from .tasks import process_transaction_message_image
            process_transaction_message_image.delay(self.id)
            return
        
        if skip_processing:
            # Just save without processing (called from async task)
            super(TransactionMessageImage, self).save(*args, **kwargs)
            return

        # Existing object being updated - do processing synchronously for backward compatibility
        im = Image.open(self.image)
        output = BytesIO()
        fill_color = 'white'  # your background
        if im.mode in ('RGBA', 'LA'):
            background = Image.new(im.mode[:-1], im.size, fill_color)
            background.paste(im, im.split()[-1])
            im = background

# Resize/modify the image for web optimization (max 1920px width, 80% quality)
        max_width = 1920
        if im.size[0] > max_width:
            ratio = im.size[0] / max_width
            new_height = int(im.size[1] / ratio)
            im = im.resize((max_width, new_height), Image.Resampling.LANCZOS)
        
        # Also limit height to prevent extremely tall images
        max_height = 1920
        if im.size[1] > max_height:
            ratio = im.size[1] / max_height
            new_width = int(im.size[0] / ratio)
            im = im.resize((new_width, max_height), Image.Resampling.LANCZOS)
	
        # After modifications, save to output with 80% quality for web optimization
        im.save(output, format='JPEG', quality=80, optimize=True)
        output.seek(0)

        # Change the imagefield value to the optimized image
        self.image = InMemoryUploadedFile(
            output,
            'ImageField',
            "%s.jpg" % self.image.name.split('.')[0],
            'image/jpeg',
            sys.getsizeof(output),
            None
        )
        super(TransactionMessageImage, self).save(*args, **kwargs)


class TransactionFeedback(models.Model):
    transaction = models.ForeignKey(Transaction, on_delete=models.CASCADE, related_name='feedbacks')
    left_by = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='feedbacks_left')
    left_for = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='feedbacks_received')
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(0), MaxValueValidator(5)])
    communication_rating = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(5)],
    )
    delivery_return_rating = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(5)],
    )
    overall_rating = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(5)],
    )
    comment = models.TextField(max_length=1000, blank=True)
    is_negative = models.BooleanField(
        default=False,
        help_text='True if feedback is negative (for non-site payments)',
    )
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['transaction', 'left_by', 'left_for'],
                name='uniq_feedback_per_direction_per_transaction',
            ),
        ]

    def __str__(self):
        return f"Feedback {self.rating} for {self.left_for} by {self.left_by} (txn {self.transaction_id})"
