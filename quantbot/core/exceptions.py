class QuantBotError(Exception):
    """Base exception for all custom QuantBot exceptions."""
    pass


class ConfigError(QuantBotError):
    """Raised when there is a configuration error."""
    pass


class RateLimitError(QuantBotError):
    """Raised when an API rate limit is exceeded."""
    def __init__(self, retry_after: int):
        self.retry_after = retry_after
        super().__init__(f"Rate limited. Retry after {retry_after} seconds.")


class BannedError(QuantBotError):
    """Raised when an IP is banned from the exchange."""
    pass


class PermanentError(QuantBotError):
    """Raised for non-retriable API errors (e.g. invalid auth, invalid parameter)."""
    def __init__(self, message: str, code: int = 0):
        self.code = code
        super().__init__(message)


class TransientError(QuantBotError):
    """Raised for temporary API errors (e.g. 5xx, network timeouts)."""
    pass
