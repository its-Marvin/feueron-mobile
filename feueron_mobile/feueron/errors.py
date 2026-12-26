class FeueronError(Exception):
    """Base class for problems talking to feueron."""


class LoginFailed(FeueronError):
    """feueron rejected the credentials (or the login page could not be used)."""


class SessionExpired(FeueronError):
    """feueron sent us back to the login page: the remote session is gone."""


class FeatureNotReady(FeueronError):
    """The scraper for this feature has not been implemented yet."""


class FeueronUnavailable(FeueronError):
    """feueron did not answer in time or returned something unexpected."""


class FeueronBusy(FeueronUnavailable):
    """A report is being entered from this session: its page in feueron is taken for minutes."""


class LoginIncomplete(FeueronError):
    """feueron took the credentials but did not finish the login: it shows a page of its own
    first (owner, 2026-12-25: with an expired password one to change it)."""


class NotFound(FeueronError):
    """The requested record does not exist (or is not visible to this user)."""


class AccessDenied(FeueronError):
    """feueron refused access for this user (missing permission)."""


class ReportNotSaved(FeueronError):
    """feueron did not save a new report (nothing was created)."""

    def __init__(self, reason: str = ""):
        super().__init__(reason or "report not saved")
        #: feueron's own message, if it showed one (shown to the user, never logged)
        self.reason = reason
