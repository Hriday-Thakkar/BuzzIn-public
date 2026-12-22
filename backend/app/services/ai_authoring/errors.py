"""HTTP errors raised by AI quiz authoring (all `BuzzerError`s, so the app's handler
renders them as {"error", "message"}). Messages are safe to show to users."""

from __future__ import annotations

from ...common.exceptions import BuzzerError

SIGN_IN_MESSAGE = (
    "AI authoring is not signed in to Google Cloud. On the computer running Buzzer, run "
    "`gcloud auth application-default login`, then retry. Also check that the Vertex AI "
    "API is enabled and billing is active for the project."
)


class InvalidSourceError(BuzzerError):
    def __init__(self, message: str):
        super().__init__("INVALID_SOURCE", message, 422)


class RateLimitedError(BuzzerError):
    def __init__(self, message: str):
        super().__init__("RATE_LIMITED", message, 429)


class AIUnavailableError(BuzzerError):
    """503: sign-in, quota, timeout or busy; the user can fix it or retry."""

    def __init__(self, message: str, code: str = "AI_UNAVAILABLE"):
        super().__init__(code, message, 503)


class AIProviderFailedError(BuzzerError):
    """502: the provider answered with an error or with nothing usable."""

    def __init__(self, message: str, code: str = "AI_PROVIDER_ERROR"):
        super().__init__(code, message, 502)


class NoVerifiedQuestionError(BuzzerError):
    def __init__(self) -> None:
        super().__init__(
            "NO_VERIFIED_QUESTION",
            "No verified replacement could be generated. Try different feedback or "
            "regenerate again.",
            422,
        )
