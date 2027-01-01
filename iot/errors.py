"""Error domain modul IoT."""


class DeviceAuthError(Exception):
    """Kegagalan autentikasi perangkat dengan kode status HTTP."""

    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        self.message = message
        super().__init__(message)


class IoTPayloadError(Exception):
    """Payload perangkat IoT tidak valid."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)
