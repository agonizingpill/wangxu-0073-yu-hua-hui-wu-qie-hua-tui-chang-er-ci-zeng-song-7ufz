"""HTTP surface for power-outage supplementary interval recording and review."""
from fastapi import APIRouter, Depends, Response

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain import outage, flower_inventory as flowers

router = APIRouter(tags=["Power outage supplementary recording"])


def _submit(offer_code, data: outage.SupplementInput, user, response: Response):
    if data.offer is not None and data.offer != offer_code:
        raise DomainError(422, "Offer code in the body must match the offer path")
    with transaction() as conn:
        result = outage.create_supplement(conn, offer_code, data, user["username"])
    result["outage_intervals"] = result["intervals"]
    if result["replayed"]:
        response.status_code = 200
    return result


@router.post("/offers/{code}/outage", status_code=202)
def submit_offer_outage(
    code: flowers.Code, data: outage.SupplementInput, response: Response,
    user=Depends(allow("operator", "admin")),
):
    return _submit(code, data, user, response)


@router.post("/offers/{code}/outage-supplements", status_code=202)
def submit_offer_supplement(
    code: flowers.Code, data: outage.SupplementInput, response: Response,
    user=Depends(allow("operator", "admin")),
):
    return _submit(code, data, user, response)


@router.post("/offers/{code}/outage-intervals", status_code=202)
def submit_offer_intervals(
    code: flowers.Code, data: outage.SupplementInput, response: Response,
    user=Depends(allow("operator", "admin")),
):
    return _submit(code, data, user, response)


@router.post("/outage-supplements", status_code=202)
def submit_top_supplement(
    data: outage.SupplementInput, response: Response,
    user=Depends(allow("operator", "admin")),
):
    if not data.offer:
        raise DomainError(422, "The offer code is required when posting to /outage-supplements")
    return _submit(data.offer, data, user, response)


@router.post("/outage-intervals", status_code=202)
def submit_top_intervals(
    data: outage.SupplementInput, response: Response,
    user=Depends(allow("operator", "admin")),
):
    if not data.offer:
        raise DomainError(422, "The offer code is required when posting to /outage-intervals")
    return _submit(data.offer, data, user, response)


@router.get("/outage-supplements/{code}")
def supplement_detail(code: flowers.Code, _user=Depends(allow())):
    with transaction() as conn:
        return outage.supplement_view(conn, code)


@router.get("/offers/{code}/outage-supplements")
def offer_supplements(code: flowers.Code, _user=Depends(allow())):
    with transaction() as conn:
        return outage.list_for_offer(conn, code)


@router.get("/offers/{code}/outage")
def offer_outage(code: flowers.Code, _user=Depends(allow())):
    with transaction() as conn:
        view = outage.offer_view(conn, code)
    if view is None:
        raise DomainError(404, "No outage supplement recorded for this offer")
    return view


@router.get("/offers/{code}/outage-intervals")
def offer_outage_intervals(code: flowers.Code, _user=Depends(allow())):
    with transaction() as conn:
        return outage.offer_intervals(conn, code)


@router.post("/outage-supplements/{code}/estimate", status_code=200)
def run_estimate(code: flowers.Code, _user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return outage.estimate_supplement(conn, code)
