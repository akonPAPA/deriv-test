# Keycloak registration template

Adapted from Keycloak 26.8.0, `theme/keycloak.v2/login/register.ftl` in the official keycloak-themes JAR.

Source: https://github.com/keycloak/keycloak/tree/26.8.0/themes/src/main/resources/theme/keycloak.v2/login

License: Apache-2.0. Copyright the Keycloak authors.

Original SHA-256: 75661cb29cd3139aa7b8bcfed5bad9192cb3a2f4788f88c98777f0888725dc24

The only functional change guards password-validation JavaScript when email-first registration does not render password fields. The later password-setup page and server-side validation are inherited unchanged.
