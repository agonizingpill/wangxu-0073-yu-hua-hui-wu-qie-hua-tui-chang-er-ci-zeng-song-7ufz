"""Run the post-venue display survival model."""
from core.errors import DomainError
from domain import outage
from domain.donation_selection import estimate


def run(conn, kind, payload):
    if kind == "estimate_display_survival":
        return estimate(conn, payload["code"])
    if kind == outage.JOB_KIND:
        return outage.estimate_supplement(conn, payload["supplement"])
    raise DomainError(422, "Unknown flower donation task")
