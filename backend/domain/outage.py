"""Power-outage supplementary room-temperature transfers.

Duty staff record, per reserved bundle, the start/end of its transfer to room
temperature. Overlapping spans of the same bundle are unioned so an outage
window is counted once. Survival risk is accumulated segment by segment on the
shared exit-age axis (hours since the source lot was retired):

* from the bundle's visual inspection pass (``assessed_at``)
* to the recipient commitment's display end (``display_until``)
* recorded room spans use the ``room`` Weibull curve
* the post-receipt tail (actual pickup once handed over, otherwise the
  committed pickup time) is always counted as room temperature
* the remaining time keeps the source lot's storage condition (``cool``)

A missing curve or any bundle below the original 0.75 threshold defers signing.
"""
from datetime import datetime
from hashlib import sha256
import math

from pydantic import AliasChoices, BaseModel, Field, model_validator
from psycopg.types.json import Jsonb

from core.errors import DomainError
from core.jobs import enqueue
from domain import donation_selection, flower_inventory as flowers, recipient_promises, weibull_appearance

SIGN_THRESHOLD = 0.75
JOB_KIND = "estimate_outage_survival"


class IntervalInput(BaseModel):
    bundle: flowers.Code
    started_at: datetime = Field(validation_alias=AliasChoices("started_at", "start_at", "start"))
    ended_at: datetime = Field(validation_alias=AliasChoices("ended_at", "end_at", "end"))

    @model_validator(mode="after")
    def _check_span(self):
        if self.started_at.tzinfo is None or self.ended_at.tzinfo is None:
            raise ValueError("Interval start/end must include an explicit time offset")
        if self.ended_at <= self.started_at:
            raise ValueError("Interval end must be after its start")
        return self


class SupplementInput(BaseModel):
    code: flowers.Code
    offer: flowers.Code | None = Field(
        default=None, validation_alias=AliasChoices("offer", "offer_code", "order"))
    intervals: list[IntervalInput] = Field(
        min_length=1, max_length=400,
        validation_alias=AliasChoices("intervals", "items", "records"))
    note: str | None = Field(default=None, max_length=500)


def merge_spans(spans):
    """Union of (start, end) datetimes; overlapping (and touching) spans count once."""
    ordered = sorted((start, end) for start, end in spans if end > start)
    merged: list[list[datetime]] = []
    for start, end in ordered:
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        elif end > merged[-1][1]:
            merged[-1][1] = end
    return [(start, end) for start, end in merged]


def _job(conn, job_id):
    if job_id is None:
        return None
    return conn.execute(
        "SELECT id, kind, status, error, created_at, completed_at FROM jobs WHERE id=%s",
        (job_id,)).fetchone()


def _latest_supplement(conn, offer_code):
    return conn.execute(
        "SELECT * FROM outage_supplements WHERE offer=%s ORDER BY id DESC LIMIT 1",
        (offer_code,)).fetchone()


def _merged_recorded_intervals(conn, offer_code):
    rows = conn.execute(
        "SELECT bundle, started_at, ended_at FROM outage_intervals WHERE offer=%s "
        "ORDER BY bundle, started_at", (offer_code,)).fetchall()
    by_bundle: dict[str, list[tuple[datetime, datetime]]] = {}
    for row in rows:
        by_bundle.setdefault(row["bundle"], []).append((row["started_at"], row["ended_at"]))
    return {bundle: merge_spans(spans) for bundle, spans in by_bundle.items()}


def _build_segments(bundle, promise, pickup, default_condition, cleared_at, conn, offer_code):
    """Split [assessed_at, display_until] into condition segments on the age axis."""
    start = bundle["assessed_at"]
    end = promise["display_until"]
    pickup_at = pickup["actual_pickup"] if pickup is not None else promise["pickup_at"]
    boundary = min(max(pickup_at, start), end)

    spans = []
    for row in conn.execute(
            "SELECT started_at, ended_at FROM outage_intervals WHERE offer=%s AND bundle=%s",
            (offer_code, bundle["code"])).fetchall():
        clipped_start = max(row["started_at"], start)
        clipped_end = min(row["ended_at"], end)
        if clipped_end > clipped_start:
            spans.append((clipped_start, clipped_end))
    if boundary < end:  # after actual/committed receipt the bouquet is at room temperature
        spans.append((boundary, end))
    room_spans = merge_spans(spans)

    raw_segments = []
    cursor = start
    for room_start, room_end in room_spans:
        if room_start > cursor:
            raw_segments.append((default_condition, cursor, room_start))
        raw_segments.append(("room", room_start, room_end))
        cursor = room_end
    if cursor < end:
        raw_segments.append((default_condition, cursor, end))

    # Coalesce adjacent pieces that share a condition.
    segments = []
    for condition, seg_start, seg_end in raw_segments:
        if segments and segments[-1][0] == condition and segments[-1][2] == seg_start:
            segments[-1] = (condition, segments[-1][1], seg_end)
        else:
            segments.append((condition, seg_start, seg_end))
    return segments, room_spans


def create_supplement(conn, offer_code, data: SupplementInput, actor):
    offer = conn.execute(
        "SELECT * FROM donation_offers WHERE code=%s FOR UPDATE", (offer_code,)).fetchone()
    if offer is None:
        raise DomainError(404, "Flower donation offer missing")
    if conn.execute("SELECT 1 FROM donation_reservations WHERE offer=%s", (offer_code,)).fetchone() is None:
        raise DomainError(409, "Outage room-temperature intervals can only be recorded for a reserved order")

    reserved_bundles = {bundle["code"] for bundle in donation_selection.subset(conn, offer_code)}
    unknown = {item.bundle for item in data.intervals} - reserved_bundles
    if unknown:
        raise DomainError(409, f"Intervals must reference bundles of this reserved order: {sorted(unknown)}")

    existing = conn.execute("SELECT * FROM outage_supplements WHERE code=%s", (data.code,)).fetchone()
    if existing is not None:
        if existing["offer"] != offer_code:
            raise DomainError(409, "Supplement code is already used by another order")
        intervals = conn.execute(
            "SELECT * FROM outage_intervals WHERE supplement=%s ORDER BY id", (data.code,)).fetchall()
        return {"replayed": True, "supplement": existing, "intervals": intervals,
                "job": _job(conn, existing["job_id"])}

    pickup = conn.execute(
        "SELECT actual_pickup FROM recipient_pickups WHERE offer=%s", (offer_code,)).fetchone()
    role = "archived" if offer["phase"] == "handed_over" or pickup is not None else "active"

    supplement = conn.execute(
        "INSERT INTO outage_supplements(code, offer, submitted_by, role, state, note) "
        "VALUES (%s,%s,%s,%s,'recorded',%s) RETURNING *",
        (data.code, offer_code, actor, role, data.note)).fetchone()

    intervals = []
    for item in data.intervals:
        intervals.append(conn.execute(
            "INSERT INTO outage_intervals(supplement, offer, bundle, started_at, ended_at) "
            "VALUES (%s,%s,%s,%s,%s) RETURNING *",
            (data.code, offer_code, item.bundle, item.started_at, item.ended_at)).fetchone())

    job = enqueue(conn, JOB_KIND, {"supplement": data.code, "offer": offer_code})
    conn.execute("UPDATE outage_supplements SET job_id=%s WHERE code=%s", (job["id"], data.code))
    supplement["job_id"] = job["id"]
    return {"replayed": False, "supplement": supplement, "intervals": intervals, "job": job}


def estimate_supplement(conn, code):
    """Worker task: fit each needed condition curve and accumulate per-bundle risk."""
    supplement = conn.execute(
        "SELECT * FROM outage_supplements WHERE code=%s FOR UPDATE", (code,)).fetchone()
    if supplement is None:
        raise DomainError(404, "Outage supplement missing")
    offer_code = supplement["offer"]
    offer = conn.execute("SELECT * FROM donation_offers WHERE code=%s", (offer_code,)).fetchone()
    if offer is None:
        raise DomainError(404, "Flower donation offer missing")
    lot = flowers.lot(conn, offer["lot"])
    promise = recipient_promises.load(conn, offer["promise"])
    bundles = donation_selection.subset(conn, offer_code)
    if not bundles:
        raise DomainError(409, "Offer has no inspected bundles to score")
    pickup = conn.execute(
        "SELECT actual_pickup FROM recipient_pickups WHERE offer=%s", (offer_code,)).fetchone()

    variety = lot["variety"]
    curve_cache: dict[tuple[str, str], dict] = {}

    def curve_for(condition):
        key = (variety, condition)
        if key not in curve_cache:
            rows = conn.execute(
                "SELECT ref, duration_hours, lost_display FROM appearance_trials "
                "WHERE variety=%s AND keeping=%s ORDER BY ref", (variety, condition)).fetchall()
            try:
                curve_cache[key] = weibull_appearance.fit_curve(rows)
            except DomainError:
                raise DomainError(
                    409,
                    f"Missing usable {variety} {condition} appearance curve; "
                    "the mixed-condition survival estimate cannot be produced") from None
        return curve_cache[key]

    probabilities = []
    for bundle in bundles:
        segments, room_spans = _build_segments(
            bundle, promise, pickup, lot["keeping"], lot["cleared_at"], conn, offer_code)
        total_hazard = 0.0
        segment_payload = []
        curves_used = {}
        for condition, seg_start, seg_end in segments:
            curve = curve_for(condition)
            curves_used[condition] = curve
            age_start = (seg_start - lot["cleared_at"]).total_seconds() / 3600
            age_end = (seg_end - lot["cleared_at"]).total_seconds() / 3600
            increment = weibull_appearance.hazard_increment(curve, age_start, age_end)
            total_hazard += increment
            segment_payload.append({
                "condition": condition,
                "started_at": seg_start.isoformat(),
                "ended_at": seg_end.isoformat(),
                "age_start_hours": round(age_start, 6),
                "age_end_hours": round(age_end, 6),
                "shape": curve["shape"],
                "scale_hours": curve["scale"],
                "hazard_increment": increment,
                "segment_probability": math.exp(-increment),
            })
        probability = math.exp(-total_hazard)
        cool = curves_used.get("cool")
        room = curves_used.get("room")
        digest = sha256(
            "|".join(sorted(c["digest"] for c in curve_cache.values())).encode()
        ).hexdigest()
        merged_room = [{"started_at": start.isoformat(), "ended_at": end.isoformat()}
                       for start, end in room_spans]
        conn.execute(
            "INSERT INTO bundle_survival(offer, bundle, supplement, variety, threshold, probability, "
            "cool_shape, cool_scale_hours, room_shape, room_scale_hours, segment_count, "
            "merged_room_intervals, segments, training_digest) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT (offer, bundle, supplement) DO UPDATE SET "
            "probability=EXCLUDED.probability, cool_shape=EXCLUDED.cool_shape, "
            "cool_scale_hours=EXCLUDED.cool_scale_hours, room_shape=EXCLUDED.room_shape, "
            "room_scale_hours=EXCLUDED.room_scale_hours, segment_count=EXCLUDED.segment_count, "
            "merged_room_intervals=EXCLUDED.merged_room_intervals, segments=EXCLUDED.segments, "
            "training_digest=EXCLUDED.training_digest, created_at=now()",
            (offer_code, bundle["code"], code, variety, SIGN_THRESHOLD, probability,
             cool["shape"] if cool else None, cool["scale"] if cool else None,
             room["shape"] if room else None, room["scale"] if room else None,
             len(segment_payload), Jsonb(merged_room), Jsonb(segment_payload), digest))
        probabilities.append({"bundle": bundle["code"], "probability": probability})

    conn.execute(
        "UPDATE outage_supplements SET state='estimated', estimated_at=now(), error=NULL WHERE code=%s",
        (code,))
    return {"supplement": code, "offer": offer_code, "threshold": SIGN_THRESHOLD,
            "bundle_probabilities": probabilities}


def _gate_context(conn, offer_code):
    """Latest supplement + its assessment readiness. Does not raise."""
    supplement = _latest_supplement(conn, offer_code)
    if supplement is None:
        return None
    job = _job(conn, supplement["job_id"])
    assessments = conn.execute(
        "SELECT * FROM bundle_survival WHERE supplement=%s ORDER BY bundle",
        (supplement["code"],)).fetchall()
    expected = {bundle["code"] for bundle in donation_selection.subset(conn, offer_code)}
    return {"supplement": supplement, "job": job, "assessments": assessments, "expected": expected}


def gate_state(conn, offer_code):
    """Read-only signing decision for the query interface."""
    ctx = _gate_context(conn, offer_code)
    if ctx is None:
        return None
    supp, job, rows, expected = ctx["supplement"], ctx["job"], ctx["assessments"], ctx["expected"]
    if supp["role"] == "archived":
        return {"state": "archived", "supplement": supp["code"],
                "reason": "Supplement was recorded after pickup; archived separately"}
    got = {row["bundle"] for row in rows}
    if not expected.issubset(got):
        if job is not None and job["status"] == "failed":
            return {"state": "failed", "supplement": supp["code"],
                    "reason": job["error"] or "Outage estimate failed", "job_id": job["id"]}
        return {"state": "pending", "supplement": supp["code"],
                "reason": "New outage estimate is running; signing waits for it",
                "job_id": job["id"] if job else None}
    below = [{"bundle": row["bundle"], "probability": row["probability"]}
             for row in rows if row["probability"] < SIGN_THRESHOLD]
    if below:
        return {"state": "deferred", "supplement": supp["code"], "threshold": SIGN_THRESHOLD,
                "below_threshold": below,
                "reason": "At least one bundle is below the original probability threshold"}
    return {"state": "pass", "supplement": supp["code"], "threshold": SIGN_THRESHOLD,
            "min_probability": min(row["probability"] for row in rows),
            "reason": "All bundles meet the signing threshold"}


def assert_signable(conn, offer_code):
    """Gate used by the pickup signing transaction; raises 409 to defer the signature."""
    state = gate_state(conn, offer_code)
    if state is None or state["state"] == "archived":
        return None
    if state["state"] == "pending":
        raise DomainError(409, "Defer signing: the new room-temperature estimate is not ready; "
                               "recorded intervals wait for the new estimate")
    if state["state"] == "failed":
        raise DomainError(409, f"Defer signing: {state['reason']}")
    if state["state"] == "deferred":
        details = ", ".join(f"{item['bundle']}={item['probability']:.4f}"
                            for item in sorted(state["below_threshold"], key=lambda x: x["bundle"]))
        raise DomainError(409, f"Defer signing: bundle probability below the original "
                               f"{SIGN_THRESHOLD:.2f} threshold ({details})")
    return _gate_context(conn, offer_code)


def record_adoption(conn, offer_code, actor):
    """Snapshot the intervals and per-bundle probabilities adopted at pickup signing."""
    ctx = assert_signable(conn, offer_code)
    if ctx is None:
        return None
    supplement = ctx["supplement"]
    assessments = ctx["assessments"]
    merged = _merged_recorded_intervals(conn, offer_code)

    adopted_intervals = [
        {"bundle": bundle, "started_at": start.isoformat(), "ended_at": end.isoformat()}
        for bundle, spans in sorted(merged.items()) for start, end in spans
    ]
    bundle_probabilities = [{
        "bundle": row["bundle"],
        "probability": row["probability"],
        "threshold": row["threshold"],
        "variety": row["variety"],
        "segment_count": row["segment_count"],
        "cool_shape": row["cool_shape"],
        "cool_scale_hours": row["cool_scale_hours"],
        "room_shape": row["room_shape"],
        "room_scale_hours": row["room_scale_hours"],
        "merged_room_intervals": row["merged_room_intervals"],
        "segments": row["segments"],
        "training_digest": row["training_digest"],
    } for row in assessments]
    min_probability = min(row["probability"] for row in assessments)
    conn.execute(
        "INSERT INTO signing_assessments(offer, pickup_offer, supplement, threshold, "
        "min_probability, interval_count, adopted_intervals, bundle_probabilities, adopted_by) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (offer_code, offer_code, supplement["code"], SIGN_THRESHOLD, min_probability,
         len(adopted_intervals), Jsonb(adopted_intervals), Jsonb(bundle_probabilities), actor))
    return conn.execute(
        "SELECT * FROM signing_assessments WHERE offer=%s", (offer_code,)).fetchone()


def supplement_view(conn, code):
    supplement = conn.execute(
        "SELECT * FROM outage_supplements WHERE code=%s", (code,)).fetchone()
    if supplement is None:
        raise DomainError(404, "Outage supplement missing")
    intervals = conn.execute(
        "SELECT * FROM outage_intervals WHERE supplement=%s ORDER BY id", (code,)).fetchall()
    merged = _merged_recorded_intervals(conn, supplement["offer"])
    merged_list = [
        {"bundle": bundle, "started_at": start.isoformat(), "ended_at": end.isoformat()}
        for bundle, spans in sorted(merged.items()) for start, end in spans
    ]
    assessments = conn.execute(
        "SELECT * FROM bundle_survival WHERE supplement=%s ORDER BY bundle", (code,)).fetchall()
    adoption = conn.execute(
        "SELECT * FROM signing_assessments WHERE offer=%s", (supplement["offer"],)).fetchone()
    return {
        "supplement": supplement,
        "job": _job(conn, supplement["job_id"]),
        "intervals": intervals,
        "merged_intervals": merged_list,
        "assessments": assessments,
        "bundle_survival": assessments,
        "bundle_probabilities": [
            {"bundle": row["bundle"], "probability": row["probability"], "threshold": row["threshold"]}
            for row in assessments],
        "per_bundle_probabilities": [
            {"bundle": row["bundle"], "probability": row["probability"], "threshold": row["threshold"]}
            for row in assessments],
        "adoption": adoption,
        "gate": gate_state(conn, supplement["offer"]),
    }


def offer_view(conn, offer_code):
    latest = _latest_supplement(conn, offer_code)
    if latest is None:
        return None
    return supplement_view(conn, latest["code"])


def offer_intervals(conn, offer_code):
    if conn.execute("SELECT 1 FROM donation_offers WHERE code=%s", (offer_code,)).fetchone() is None:
        raise DomainError(404, "Flower donation offer missing")
    rows = conn.execute(
        "SELECT * FROM outage_intervals WHERE offer=%s ORDER BY bundle, started_at, id",
        (offer_code,)).fetchall()
    merged = _merged_recorded_intervals(conn, offer_code)
    merged_list = [
        {"bundle": bundle, "started_at": start.isoformat(), "ended_at": end.isoformat()}
        for bundle, spans in sorted(merged.items()) for start, end in spans
    ]
    return {"offer": offer_code, "intervals": rows, "merged_intervals": merged_list}


def list_for_offer(conn, offer_code):
    if conn.execute("SELECT 1 FROM donation_offers WHERE code=%s", (offer_code,)).fetchone() is None:
        raise DomainError(404, "Flower donation offer missing")
    supplements = conn.execute(
        "SELECT * FROM outage_supplements WHERE offer=%s ORDER BY id DESC", (offer_code,)).fetchall()
    result = []
    for supp in supplements:
        result.append({
            "supplement": supp,
            "job": _job(conn, supp["job_id"]),
            "interval_count": conn.execute(
                "SELECT count(*) AS n FROM outage_intervals WHERE supplement=%s", (supp["code"],)
            ).fetchone()["n"],
            "assessment_count": conn.execute(
                "SELECT count(*) AS n FROM bundle_survival WHERE supplement=%s", (supp["code"],)
            ).fetchone()["n"],
        })
    return {"offer": offer_code, "supplements": result, "gate": gate_state(conn, offer_code)}
