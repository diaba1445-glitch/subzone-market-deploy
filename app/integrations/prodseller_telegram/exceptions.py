"""Domain exceptions for ProdSeller Telegram User Client automation.

All exceptions inherit from ProdSellerTelegramError.
No secrets, credentials, or session tokens are ever leaked in exception messages.
"""
from __future__ import annotations


class ProdSellerTelegramError(Exception):
    """Base exception for all ProdSeller Telegram automation errors."""
    pass


class ProdSellerConfigError(ProdSellerTelegramError):
    """Raised when Telegram or ProdSeller credentials/configuration are missing or invalid."""
    pass


class ProdSellerConnectionError(ProdSellerTelegramError):
    """Raised when MTProto connection to Telegram fails or is dropped."""
    pass


class ProdSellerAuthenticationError(ProdSellerTelegramError):
    """Raised when the Telegram session is invalid or unauthorized."""
    pass


class ProdSellerEntityNotFoundError(ProdSellerTelegramError):
    """Raised when the ProdSeller bot entity/username cannot be resolved on Telegram."""
    pass


class ProdSellerTimeoutError(ProdSellerTelegramError):
    """Raised when waiting for a response or update from ProdSeller times out."""
    pass


class ProdSellerUnexpectedResponseError(ProdSellerTelegramError):
    """Raised when ProdSeller bot sends an unexpected message or missing buttons."""
    pass


class BinanceUIDExtractionError(ProdSellerTelegramError):
    """Raised when a dynamic Binance Pay UID cannot be extracted or is invalid."""
    pass


class InvalidAmountError(ProdSellerTelegramError):
    """Raised when a funding amount is non-positive, invalid format, or below minimum."""
    pass


class ProdSellerFloodWaitError(ProdSellerTelegramError):
    """Raised when Telegram issues a FloodWaitError.
    
    Attributes:
        seconds: Number of seconds Telegram requires the client to wait.
    """

    def __init__(self, seconds: int, message: str | None = None) -> None:
        self.seconds = int(seconds)
        super().__init__(message or f"Telegram FloodWait: must wait {self.seconds}s before retrying.")


class ProdSellerConcurrencyError(ProdSellerTelegramError):
    """Raised when another ProdSeller funding conversation is already in progress."""
    pass
