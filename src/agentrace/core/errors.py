class AgenTraceError(Exception):
    code = "error"


class NotFoundError(AgenTraceError):
    code = "not_found"


class InvalidRequestError(AgenTraceError):
    code = "invalid_request"


class ConflictError(AgenTraceError):
    code = "conflict"


class AuthenticationError(AgenTraceError):
    """Missing, malformed, unknown or revoked API key."""

    code = "unauthorized"


class ForbiddenError(AgenTraceError):
    """A valid key tried to touch something outside its project."""

    code = "forbidden"


class PayloadTooLargeError(AgenTraceError):
    code = "payload_too_large"
