"""Shared CLI errors."""
from __future__ import annotations


class AylaCliError(Exception):
    """Base error with a user-readable message."""


class ApiError(AylaCliError):
    def __init__(self, status: int, message: str, detail=None):
        super().__init__(message)
        self.status = status
        self.detail = detail


class AuthError(AylaCliError):
    """Login/session failure."""


class CommandError(AylaCliError):
    """Invalid or unsupported command."""


class MediaError(AylaCliError):
    """Media cannot be fetched or decoded."""
