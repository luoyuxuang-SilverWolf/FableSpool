"""Application errors shared by the HTTP and desktop transports."""


class ApiError(ValueError):
    def __init__(self, message, code='invalid_request', status=400, *, retriable=False, details=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.retriable = retriable
        self.details = details

    def public(self):
        error = {'error': str(self), 'message': str(self), 'code': self.code, 'retriable': self.retriable}
        if self.details is not None:
            error['details'] = self.details
        return error
