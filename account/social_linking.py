"""Email-confirmed linking for social identities that collide with accounts."""

from datetime import timedelta
import logging
import secrets
from uuid import UUID

from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import SocialIdentity, SocialLinkChallenge
from .tasks import send_social_link_verification_email


CHALLENGE_LIFETIME = timedelta(minutes=10)
MAX_CODE_ATTEMPTS = 5
MAX_RESENDS = 3
RESEND_COOLDOWN_SECONDS = 60
logger = logging.getLogger(__name__)


class SocialLinkChallengeError(Exception):
    """Raised when a social identity cannot be safely linked."""


def _parse_challenge_id(challenge_id):
    try:
        return UUID(str(challenge_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise SocialLinkChallengeError(
            'This linking request has expired. Start sign-in again.'
        ) from exc


def _queue_link_code(email, code, provider):
    try:
        send_social_link_verification_email.delay(email, code, provider)
    except Exception:
        # Keep auth responsive if Celery is briefly unavailable. The user can
        # request a resend from the verification screen after the cooldown.
        logger.exception('Could not queue social account-link verification email.')


def mask_email(email):
    local, separator, domain = email.partition('@')
    if not separator:
        return 'your email address'
    visible = local[:1] or '*'
    return f'{visible}***@{domain}'


def _check_provider_identity(user, provider, subject):
    linked_identity = SocialIdentity.objects.filter(
        provider=provider,
        provider_subject=subject,
    ).first()
    if linked_identity:
        if linked_identity.user_id == user.id:
            return linked_identity
        raise SocialLinkChallengeError(
            'That sign-in account is already linked to another Rentalution account.'
        )

    other_provider_identity = SocialIdentity.objects.filter(
        user=user,
        provider=provider,
    ).first()
    if other_provider_identity:
        raise SocialLinkChallengeError(
            f'A different {provider.title()} account is already linked to this Rentalution account.'
        )
    return None


def start_social_link_challenge(*, provider, subject, email, return_path=''):
    """Email a one-time code to the existing Rentalution account owner."""
    now = timezone.now()
    matching_users = User.objects.filter(email__iexact=email)
    if not matching_users.exists():
        raise SocialLinkChallengeError('We could not find the Rentalution account for that email.')
    if matching_users.count() > 1:
        raise SocialLinkChallengeError(
            'More than one Rentalution account uses this email. Please contact support to link sign-in.'
        )
    user = matching_users.first()
    if not user.is_active:
        raise SocialLinkChallengeError('This Rentalution account is not active.')

    linked_identity = _check_provider_identity(user, provider, subject)
    if linked_identity:
        return None, user

    pending_challenge = SocialLinkChallenge.objects.filter(
        user=user,
        provider=provider,
        provider_subject=subject,
        consumed_at__isnull=True,
        expires_at__gt=now,
    ).order_by('-created_at').first()
    if pending_challenge:
        return pending_challenge, user

    # Avoid sending a new code for every rapid OAuth retry.
    throttle_key = f'social-link-code:{user.pk}:{provider}'
    if not cache.add(throttle_key, True, timeout=RESEND_COOLDOWN_SECONDS):
        raise SocialLinkChallengeError(
            'A linking code was sent recently. Check your email or wait a minute before trying again.'
        )

    SocialLinkChallenge.objects.filter(
        user=user,
        provider=provider,
        consumed_at__isnull=True,
        expires_at__gt=now,
    ).update(expires_at=now)

    code = f'{secrets.randbelow(1_000_000):06d}'
    challenge = SocialLinkChallenge.objects.create(
        user=user,
        provider=provider,
        provider_subject=subject,
        provider_email=email,
        verification_code_hash=make_password(code),
        return_path=return_path[:500],
        expires_at=now + CHALLENGE_LIFETIME,
        last_sent_at=now,
    )
    transaction.on_commit(lambda: _queue_link_code(user.email, code, provider))
    return challenge, user


def resend_social_link_challenge(challenge_id):
    now = timezone.now()
    try:
        challenge = SocialLinkChallenge.objects.select_related('user').get(
            pk=_parse_challenge_id(challenge_id),
        )
    except SocialLinkChallenge.DoesNotExist as exc:
        raise SocialLinkChallengeError('This linking request has expired. Start sign-in again.') from exc
    if challenge.consumed_at or challenge.expires_at <= now:
        raise SocialLinkChallengeError('This linking request has expired. Start sign-in again.')
    if challenge.resend_count >= MAX_RESENDS:
        raise SocialLinkChallengeError('Too many codes were requested. Start sign-in again later.')
    if (now - challenge.last_sent_at).total_seconds() < RESEND_COOLDOWN_SECONDS:
        raise SocialLinkChallengeError('Please wait a minute before requesting another code.')

    code = f'{secrets.randbelow(1_000_000):06d}'
    challenge.verification_code_hash = make_password(code)
    challenge.last_sent_at = now
    challenge.expires_at = now + CHALLENGE_LIFETIME
    challenge.resend_count += 1
    challenge.save(update_fields=(
        'verification_code_hash', 'last_sent_at', 'expires_at', 'resend_count',
    ))
    transaction.on_commit(
        lambda: _queue_link_code(challenge.user.email, code, challenge.provider),
    )
    return challenge


def verify_social_link_challenge(challenge_id, code):
    now = timezone.now()
    incorrect_code = False
    try:
        with transaction.atomic():
            challenge = SocialLinkChallenge.objects.select_for_update().select_related('user').get(
                pk=_parse_challenge_id(challenge_id),
            )
            if challenge.consumed_at or challenge.expires_at <= now:
                raise SocialLinkChallengeError('This linking request has expired. Start sign-in again.')
            if challenge.attempts >= MAX_CODE_ATTEMPTS:
                raise SocialLinkChallengeError('Too many incorrect codes. Start sign-in again.')
            if not check_password(str(code or '').strip(), challenge.verification_code_hash):
                challenge.attempts += 1
                challenge.save(update_fields=['attempts'])
                incorrect_code = True
            else:
                user = User.objects.select_for_update().get(pk=challenge.user_id)
                if user.email.casefold() != challenge.provider_email.casefold():
                    raise SocialLinkChallengeError(
                        'The account email has changed. Start sign-in again to request a fresh code.'
                    )
                linked_identity = _check_provider_identity(
                    user,
                    challenge.provider,
                    challenge.provider_subject,
                )
                if not linked_identity:
                    try:
                        with transaction.atomic():
                            SocialIdentity.objects.create(
                                user=user,
                                provider=challenge.provider,
                                provider_subject=challenge.provider_subject,
                                provider_email=challenge.provider_email,
                            )
                    except IntegrityError as exc:
                        linked_identity = SocialIdentity.objects.filter(
                            provider=challenge.provider,
                            provider_subject=challenge.provider_subject,
                        ).first()
                        if not linked_identity or linked_identity.user_id != challenge.user_id:
                            raise SocialLinkChallengeError(
                                'That sign-in account could not be linked. Please try again.'
                            ) from exc

                challenge.consumed_at = now
                challenge.verification_code_hash = ''
                return_path = challenge.return_path
                challenge.delete()
                return user, return_path
    except SocialLinkChallenge.DoesNotExist as exc:
        raise SocialLinkChallengeError('This linking request has expired. Start sign-in again.') from exc
    if incorrect_code:
        raise SocialLinkChallengeError('That code is incorrect. Please check it and try again.')
