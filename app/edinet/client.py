from __future__ import annotations

__all__ = [
    "EdinetMaintenanceError",
    "is_maintenance",
    "is_not_found",
    "reraise",
    "skip_on_maintenance",
    "warn_maintenance",
]


class EdinetMaintenanceError(Exception):
    pass


def is_maintenance(exc: BaseException) -> bool:
    return any(c.__name__ == "EdinetMaintenanceError" for c in type(exc).__mro__)


def is_not_found(exc: BaseException) -> bool:
    if getattr(exc, "status", None) == 404:
        return True
    resp = getattr(exc, "response", None)
    if getattr(resp, "status_code", None) == 404:
        return True
    return type(exc).__name__ == "EdinetNotFoundError"


def reraise(exc: BaseException) -> None:
    if not is_maintenance(exc):
        return
    if isinstance(exc, EdinetMaintenanceError):
        raise exc
    raise EdinetMaintenanceError(str(exc)) from exc


def warn_maintenance(job: str, exc: BaseException) -> int:
    print(f"WARN edinet maintenance skip job={job} err={exc}", flush=True)
    return 0


def skip_on_maintenance(job: str, exc: BaseException) -> int | None:
    if is_maintenance(exc):
        return warn_maintenance(job, exc)
    return None
