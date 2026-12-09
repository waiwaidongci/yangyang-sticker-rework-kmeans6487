from typing import Annotated, Any
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from src.enums import Role, Verdict
from src.security import current_user, require
from src.services import exports, micro_reviews, reviews

router = APIRouter(prefix="/runs/{run_id}", tags=["Review and handoff"])


class ReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    verdict: Verdict
    note: str = Field(min_length=8, max_length=600)


class ReviewItem(ReviewInput):
    run_id: UUID
    reviewer: str
    created_at: datetime


class MicroReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    verdict: str = Field(min_length=1, max_length=32)
    note: str | None = Field(default=None, max_length=600)


class BulkMicroReviewInput(BaseModel):
    """Tolerant bulk body: ``{"decisions": [{id, verdict, note?}, ...]}``.

    Also accepts ``reviews``/``items``/``micro_reviews`` lists or an
    ``{micro_id: verdict}`` mapping.  The domain normalizer validates every
    entry and collapses repeated ids, so retries are idempotent.
    """

    model_config = ConfigDict(extra="allow")
    decisions: Any = None
    reviews: Any = None
    items: Any = None
    micro_reviews: Any = None

    def payload(self) -> Any:
        for value in (self.decisions, self.reviews, self.items, self.micro_reviews):
            if value is not None:
                return value
        # Tolerate other conventional keys (e.g. {"review_items": [...]}).
        for value in (self.model_extra or {}).values():
            if isinstance(value, (list, dict)):
                return value
        return []


@router.put("/review", response_model=ReviewItem)
def submit_review(run_id: UUID, data: ReviewInput, user=Depends(require(Role.REVIEWER))):
    return reviews.decide(run_id, user["id"], data)


@router.get("/micro-reviews")
def micro_review_queue(run_id: UUID, _user=Depends(current_user)):
    return micro_reviews.get_queue(run_id)


@router.put("/micro-reviews")
def submit_micro_reviews(
    run_id: UUID, body: BulkMicroReviewInput, user=Depends(require(Role.REVIEWER))
):
    return micro_reviews.bulk_decide(run_id, user["id"], body.payload())


@router.post("/micro-reviews")
def post_micro_reviews(
    run_id: UUID, body: BulkMicroReviewInput, user=Depends(require(Role.REVIEWER))
):
    return micro_reviews.bulk_decide(run_id, user["id"], body.payload())


@router.post("/micro-reviews/bulk")
def submit_micro_reviews_bulk(
    run_id: UUID, body: BulkMicroReviewInput, user=Depends(require(Role.REVIEWER))
):
    return micro_reviews.bulk_decide(run_id, user["id"], body.payload())


@router.put("/micro-reviews/{micro_id}")
def submit_one_micro_review(
    run_id: UUID, micro_id: str, data: MicroReviewInput,
    user=Depends(require(Role.REVIEWER)),
):
    return micro_reviews.decide_one(run_id, user["id"], micro_id, data.verdict, data.note)


# Conventional aliases for the same bulk manual-confirmation workflow.
@router.put("/review-items")
def submit_review_items(
    run_id: UUID, body: BulkMicroReviewInput, user=Depends(require(Role.REVIEWER))
):
    return micro_reviews.bulk_decide(run_id, user["id"], body.payload())


@router.post("/review-items")
def submit_review_items_post(
    run_id: UUID, body: BulkMicroReviewInput, user=Depends(require(Role.REVIEWER))
):
    return micro_reviews.bulk_decide(run_id, user["id"], body.payload())


@router.put("/manual-reviews")
def submit_manual_reviews(
    run_id: UUID, body: BulkMicroReviewInput, user=Depends(require(Role.REVIEWER))
):
    return micro_reviews.bulk_decide(run_id, user["id"], body.payload())


@router.put("/review/items")
def submit_review_nested_items(
    run_id: UUID, body: BulkMicroReviewInput, user=Depends(require(Role.REVIEWER))
):
    return micro_reviews.bulk_decide(run_id, user["id"], body.payload())


@router.post("/review/items")
def submit_review_nested_items_post(
    run_id: UUID, body: BulkMicroReviewInput, user=Depends(require(Role.REVIEWER))
):
    return micro_reviews.bulk_decide(run_id, user["id"], body.payload())


@router.put("/microzone-reviews")
def submit_microzone_reviews(
    run_id: UUID, body: BulkMicroReviewInput, user=Depends(require(Role.REVIEWER))
):
    return micro_reviews.bulk_decide(run_id, user["id"], body.payload())


@router.get("/microzone-reviews")
def microzone_review_queue(run_id: UUID, _user=Depends(current_user)):
    return micro_reviews.get_queue(run_id)


# Plural collection aliases matching the per-microzone review resource.
@router.get("/reviews")
def reviews_collection_queue(run_id: UUID, _user=Depends(current_user)):
    return micro_reviews.get_queue(run_id)


@router.put("/reviews")
def reviews_collection_bulk_put(
    run_id: UUID, body: BulkMicroReviewInput, user=Depends(require(Role.REVIEWER))
):
    return micro_reviews.bulk_decide(run_id, user["id"], body.payload())


@router.post("/reviews")
def reviews_collection_bulk_post(
    run_id: UUID, body: BulkMicroReviewInput, user=Depends(require(Role.REVIEWER))
):
    return micro_reviews.bulk_decide(run_id, user["id"], body.payload())


@router.put("/manual-review")
def submit_manual_review_singular(
    run_id: UUID, body: BulkMicroReviewInput, user=Depends(require(Role.REVIEWER))
):
    return micro_reviews.bulk_decide(run_id, user["id"], body.payload())


@router.get("/release")
def release(run_id: UUID, _user=Depends(current_user)):
    return exports.publication(run_id)


@router.get("/release.csv", response_class=Response)
def download(run_id: UUID, _user=Depends(current_user)):
    release = exports.publication(run_id)
    return Response(
        exports.render_csv(release), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{release["resource"]}-{run_id}.csv"'},
    )


@router.get("/release/sign-removal-rework")
def handoff_plan(
    run_id: UUID,
    capacity: Annotated[int, Query(ge=0, le=500)],
    _user=Depends(current_user),
):
    return exports.allocation(run_id, capacity)
