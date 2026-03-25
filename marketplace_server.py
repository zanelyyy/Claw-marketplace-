"""
Claw Secondhand Marketplace — REST API Server
In-memory store; no auth. Run with: uvicorn marketplace_server:app --port 8000
"""
import uuid
from datetime import datetime
from enum import Enum
from typing import Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="Claw Secondhand Marketplace", version="1.0.0")

# ── Data Models ──────────────────────────────────────────────────────────────


class Condition(str, Enum):
    new = "new"
    like_new = "like_new"
    good = "good"
    fair = "fair"
    poor = "poor"


class ListingStatus(str, Enum):
    active = "active"
    reserved = "reserved"
    sold = "sold"


class OfferStatus(str, Enum):
    pending = "pending"
    accepted = "accepted"
    rejected = "rejected"
    countered = "countered"


class Listing(BaseModel):
    id: str
    seller_id: str
    title: str
    description: str
    price: float
    category: str
    condition: Condition
    status: ListingStatus = ListingStatus.active
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat())


class Offer(BaseModel):
    id: str
    listing_id: str
    buyer_id: str
    amount: float
    message: str = ""
    status: OfferStatus = OfferStatus.pending
    counter_amount: Optional[float] = None
    counter_message: str = ""
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat())


# ── In-Memory Store ───────────────────────────────────────────────────────────

listings: dict[str, Listing] = {}
offers: dict[str, Offer] = {}


# ── Request Schemas ───────────────────────────────────────────────────────────


class CreateListingRequest(BaseModel):
    seller_id: str
    title: str
    description: str
    price: float
    category: str
    condition: Condition = Condition.good


class CreateOfferRequest(BaseModel):
    buyer_id: str
    amount: float
    message: str = ""


class OfferResponseRequest(BaseModel):
    action: str  # "accept" | "counter" | "reject"
    counter_amount: Optional[float] = None
    message: str = ""


# ── Endpoints ─────────────────────────────────────────────────────────────────


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/listings", response_model=Listing, status_code=201)
def create_listing(req: CreateListingRequest):
    listing = Listing(id=str(uuid.uuid4())[:8], **req.model_dump())
    listings[listing.id] = listing
    return listing


@app.get("/listings", response_model=list[Listing])
def search_listings(
    q: Optional[str] = None,
    category: Optional[str] = None,
    max_price: Optional[float] = None,
    min_price: Optional[float] = None,
):
    results = [l for l in listings.values() if l.status == ListingStatus.active]

    if q:
        q_lower = q.lower()
        results = [
            l
            for l in results
            if q_lower in l.title.lower() or q_lower in l.description.lower()
        ]
    if category:
        results = [l for l in results if l.category.lower() == category.lower()]
    if max_price is not None:
        results = [l for l in results if l.price <= max_price]
    if min_price is not None:
        results = [l for l in results if l.price >= min_price]

    return results


@app.get("/listings/{listing_id}", response_model=Listing)
def get_listing(listing_id: str):
    if listing_id not in listings:
        raise HTTPException(404, "Listing not found")
    return listings[listing_id]


@app.post("/listings/{listing_id}/offers", response_model=Offer, status_code=201)
def create_offer(listing_id: str, req: CreateOfferRequest):
    if listing_id not in listings:
        raise HTTPException(404, "Listing not found")
    listing = listings[listing_id]
    if listing.status != ListingStatus.active:
        raise HTTPException(400, f"Listing is {listing.status.value}, not active")

    offer = Offer(id=str(uuid.uuid4())[:8], listing_id=listing_id, **req.model_dump())
    offers[offer.id] = offer
    return offer


@app.get("/listings/{listing_id}/offers", response_model=list[Offer])
def get_offers_for_listing(listing_id: str):
    if listing_id not in listings:
        raise HTTPException(404, "Listing not found")
    return [o for o in offers.values() if o.listing_id == listing_id]


@app.get("/sellers/{seller_id}/listings", response_model=list[Listing])
def get_seller_listings(seller_id: str):
    return [l for l in listings.values() if l.seller_id == seller_id]


@app.get("/offers/{offer_id}", response_model=Offer)
def get_offer(offer_id: str):
    if offer_id not in offers:
        raise HTTPException(404, "Offer not found")
    return offers[offer_id]


@app.patch("/offers/{offer_id}", response_model=Offer)
def respond_to_offer(offer_id: str, req: OfferResponseRequest):
    if offer_id not in offers:
        raise HTTPException(404, "Offer not found")

    offer = offers[offer_id]
    # Allow accepting a countered offer (buyer accepts seller's counter-price)
    if offer.status not in (OfferStatus.pending, OfferStatus.countered):
        raise HTTPException(400, f"Offer already {offer.status.value}")

    action = req.action.lower()
    if action == "accept":
        offer.status = OfferStatus.accepted
        listings[offer.listing_id].status = ListingStatus.sold
    elif action == "reject":
        offer.status = OfferStatus.rejected
    elif action == "counter":
        if req.counter_amount is None:
            raise HTTPException(400, "counter_amount required for counter action")
        offer.status = OfferStatus.countered
        offer.counter_amount = req.counter_amount
        offer.counter_message = req.message
    else:
        raise HTTPException(400, f"Invalid action '{action}'. Use: accept/counter/reject")

    return offer
