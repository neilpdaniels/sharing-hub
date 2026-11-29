# Sign in with Apple setup

The app uses the existing explicit identity-linking policy: Apple identities are matched by Apple's stable subject ID. A verified email that already belongs to a different Rentalution account is not linked automatically.

When a verified Apple or Google email already belongs to a Rentalution account but that provider identity is not linked, web and mobile sign-in request a short-lived verification code sent to the existing account email. The identity is attached only after the code is confirmed. Codes expire after 10 minutes, allow five attempts, and support up to three rate-limited resends.

## Apple Developer account

The primary App ID is `com.rentalution.mobile`, with **Sign in with Apple** enabled. The iOS target carries the matching entitlement and capability metadata.

Website sign-in also needs a Services ID and a Sign in with Apple private key:

1. In **Certificates, Identifiers & Profiles → Identifiers**, add a **Services ID**. For example, `uk.co.rentalution.web` if that identifier is available.
2. Open the Services ID, enable **Sign in with Apple**, and configure it to use the primary App ID `com.rentalution.mobile`.
3. Add `rentalution.co.uk` (and `www.rentalution.co.uk` if it serves the site) as website domains. Add this exact return URL:
   `https://rentalution.co.uk/account/apple/callback/`
4. In **Keys**, create a key with **Sign in with Apple** enabled and associate it with the primary App ID. Download the `.p8` key once and record its Key ID. The Team ID is shown in the developer account membership details.

The web flow is a cross-site `form_post`; the callback uses a short-lived, browser-bound state cookie and exchanges Apple's one-time authorization code on the server.

## Server environment

Set these values in the production secret manager or private `.env`, then deploy the backend:

```text
APPLE_TEAM_ID=<Apple Team ID>
APPLE_KEY_ID=<Sign in with Apple key ID>
APPLE_PRIVATE_KEY=<contents of the .p8 file; newlines may be written as \n>
APPLE_SERVICE_ID=<Services ID>
APPLE_IOS_CLIENT_ID=com.rentalution.mobile
APPLE_WEB_REDIRECT_URI=https://rentalution.co.uk/account/apple/callback/
```

Keep `APPLE_PRIVATE_KEY` out of Git and mobile builds. `APPLE_IOS_CLIENT_ID` defaults to the production bundle ID. The web login button remains hidden until all website settings are present.

## Email relay

Apple users can choose a private relay address. Add and verify the email source domains used by Rentalution with Apple, and publish the SPF record Apple provides, so account and verification emails can reach relay addresses.

## Mobile flow

The iOS app requests Apple's identity token with a one-time nonce and sends it to `POST /api/v1/auth/social/apple/`. The API verifies its signature, issuer, audience, expiry, email claim, and nonce against Apple's public signing keys, then issues the normal Rentalution JWT session. New accounts use the existing profile and SMS verification onboarding.
