import base64
import logging
import os
import time

import requests

logger = logging.getLogger(__name__)


class EbayAppAuth:
    """Application OAuth token for eBay Browse and other app-scoped APIs."""

    OAUTH_SCOPE = "https://api.ebay.com/oauth/api_scope"
    TOKEN_REFRESH_BUFFER_SECONDS = 60

    def __init__(self):
        self._access_token = None
        self._token_expires_at = 0

    @property
    def environment(self):
        return os.environ.get("EBAY_ENV", "sandbox").lower()

    @property
    def api_root(self):
        if self.environment == "production":
            return "https://api.ebay.com"
        return "https://api.sandbox.ebay.com"

    @property
    def client_id(self):
        return os.environ.get("EBAY_APP_ID", "")

    @property
    def client_secret(self):
        return os.environ.get("EBAY_CERT_ID", "")

    def has_credentials(self):
        return bool(self.client_id and self.client_secret)

    def get_access_token(self):
        now = time.time()
        if self._access_token and now < self._token_expires_at:
            return self._access_token

        credentials = base64.b64encode(
            f"{self.client_id}:{self.client_secret}".encode(),
        ).decode()

        try:
            response = requests.post(
                f"{self.api_root}/identity/v1/oauth2/token",
                headers={
                    "Authorization": f"Basic {credentials}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                data={
                    "grant_type": "client_credentials",
                    "scope": self.OAUTH_SCOPE,
                },
                timeout=10,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            logger.warning(
                "eBay OAuth token request failed: %s",
                exc,
                extra={"provider": "ebay"},
            )
            raise

        payload = response.json()
        self._access_token = payload["access_token"]
        expires_in = int(payload.get("expires_in", 7200))
        self._token_expires_at = (
            now + expires_in - self.TOKEN_REFRESH_BUFFER_SECONDS
        )
        return self._access_token
