class InterfaceError(Exception):
    """A machine-readable failure of the shared interface contract."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class ModelNotImplemented(InterfaceError):
    def __init__(self, message="The scientific model has not been implemented."):
        super().__init__("MODEL_NOT_IMPLEMENTED", message)
