"""Apple identity token validation and account resolution helpers."""

from datetime import datetime, timedelta, timezone
import hmac
import logging
import re
from uuid import uuid4

import jwt
from django.conf import settings
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction

from .models import SocialIdentity


logger = logging.getLogger(__name__)
APPLE_ISSUER = 'https://appleid.apple.com'
APPLE_JWKS_URL = f'{APPLE_ISSUER}/auth/keys'
_apple_jwk_client = None


class AppleIdentityError(Exception):
    """Raised when Apple credentials cannot be trusted or used safely."""


class AppleEmailConflict(AppleIdentityError):
    """The verified Apple email is already used by a different account."""


def verify_apple_identity_token(token, audience, nonce=None):
    global _apple_jwk_client

    if not token or not audience:
        raise AppleIdentityError('Apple sign-in is not configured.')
    try:
        if _apple_jwk_client is None:
            _apple_jwk_client = jwt.PyJWKClient(
                APPLE_JWKS_URL,
                cache_jwk_set=True,
                timeout=10,
            )
        signing_key = _apple_jwk_client.get_signing_key_from_jwt(token).key
        claims = jwt.decode(
            token,
            signing_key,
            algorithms=['RS256'],
            audience=audience,
            issuer=APPLE_ISSUER,
            leeway=60,
            options={'require': ['exp', 'iat', 'iss', 'sub', 'aud']},
        )
    except Exception as exc:
        logger.info('Rejected invalid Apple identity token: %s', exc)
        raise AppleIdentityError('Apple sign-in could not be verified.') from exc

    if nonce is not None and not hmac.compare_digest(str(claims.get('nonce') or ''), nonce):
        raise AppleIdentityError('Apple sign-in could not be verified.')

    email = (claims.get('email') or '').strip().lower()
    email_verified = claims.get('email_verified')
    if isinstance(email_verified, str):
        email_verified = email_verified.lower() == 'true'
    if not claims.get('sub') or not email or not email_verified:
        raise AppleIdentityError('Apple did not provide a verified email address.')
    return claims


def create_apple_client_secret():
    """Create the short-lived client-secret JWT required by Apple's token API."""
    team_id = settings.APPLE_TEAM_ID
    key_id = settings.APPLE_KEY_ID
    service_id = settings.APPLE_SERVICE_ID
    private_key = settings.APPLE_PRIVATE_KEY
    if not all((team_id, key_id, service_id, private_key)):
        raise AppleIdentityError('Apple website sign-in is not configured.')

    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            'iss': team_id,
            'iat': int(now.timestamp()),
            'exp': int((now + timedelta(minutes=5)).timestamp()),
            'aud': APPLE_ISSUER,
            'sub': service_id,
        },
        private_key,
        algorithm='ES256',
        headers={'kid': key_id},
    )


def get_or_create_apple_user(subject, email, first_name='', last_name=''):
    """Resolve Apple subject to a user without linking accounts by email."""
    if not isinstance(first_name, str):
        first_name = ''
    if not isinstance(last_name, str):
        last_name = ''
    first_name = first_name[:150]
    last_name = last_name[:150]
    identity = SocialIdentity.objects.select_related('user').filter(
        provider=SocialIdentity.PROVIDER_APPLE,
        provider_subject=subject,
    ).first()
    if identity:
        if identity.provider_email != email:
            identity.provider_email = email
            identity.save(update_fields=['provider_email', 'last_used_at'])
        return identity.user, False

    if User.objects.filter(email__iexact=email).exists():
        raise AppleEmailConflict(
            'An account already uses this email. Sign in with your existing method before linking Apple.'
        )

    base = re.sub(r'[^a-zA-Z0-9_]+', '', email.split('@', 1)[0])[:120] or 'member'
    username = base
    while User.objects.filter(username=username).exists():
        username = f'{base[:110]}{uuid4().hex[:8]}'

    try:
        with transaction.atomic():
            user = User.objects.create_user(
                username=username,
                email=email,
                first_name=first_name,
                last_name=last_name,
            )
            user.set_unusable_password()
            user.save(update_fields=['password'])
            SocialIdentity.objects.create(
                user=user,
                provider=SocialIdentity.PROVIDER_APPLE,
                provider_subject=subject,
                provider_email=email,
            )
        return user, True
    except IntegrityError:
        identity = SocialIdentity.objects.select_related('user').filter(
            provider=SocialIdentity.PROVIDER_APPLE,
            provider_subject=subject,
        ).first()
        if identity:
            return identity.user, False
        if User.objects.filter(email__iexact=email).exists():
            raise AppleEmailConflict(
                'An account already uses this email. Sign in with your existing method before linking Apple.'
            )
        raise
