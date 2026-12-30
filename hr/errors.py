from django.core.exceptions import ValidationError


class HRActionError(ValidationError):
    """Error domain khusus HR; selalu muncul pesan Indonesia verbatim."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code
        self.verbatim_message = message

    def __str__(self):
        return self.verbatim_message
