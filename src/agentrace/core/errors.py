class AgenTraceError(Exception):
    code = "error"


class NotFoundError(AgenTraceError):
    code = "not_found"


class InvalidRequestError(AgenTraceError):
    code = "invalid_request"


class ConflictError(AgenTraceError):
    code = "conflict"
