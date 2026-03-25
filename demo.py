"""
Claw Marketplace — Agent-to-Agent Demo
Demonstrates autonomous negotiation between seller and buyer Claude agents.

Usage: python demo.py
Requires: ANTHROPIC_API_KEY environment variable
"""
import subprocess
import sys
import time

import httpx
from rich.console import Console
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table

from buyer_agent import BuyerAgent
from seller_agent import SellerAgent

console = Console()


def wait_for_server(url: str, timeout: int = 15) -> bool:
    """Poll until the server responds or timeout."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            httpx.get(f"{url}/health", timeout=2).raise_for_status()
            return True
        except Exception:
            time.sleep(0.5)
    return False


def print_summary(base_url: str):
    """Print a summary table of all listings and offers."""
    console.print(Rule("[bold yellow]Marketplace Summary[/bold yellow]"))

    http = httpx.Client(base_url=base_url)

    # All listings
    listings = http.get("/listings").json()
    # Also get sold listings (not returned by default search)
    # Fetch via seller endpoints — use known seller IDs
    all_listings_seen: dict = {}

    for seller_id in ["alice", "charlie"]:
        seller_listings = http.get(f"/sellers/{seller_id}/listings").json()
        for l in seller_listings:
            all_listings_seen[l["id"]] = l

    listing_table = Table(title="All Listings", show_lines=True)
    listing_table.add_column("ID", style="dim")
    listing_table.add_column("Title")
    listing_table.add_column("Seller")
    listing_table.add_column("Asking Price", justify="right")
    listing_table.add_column("Status")

    status_colors = {"active": "green", "sold": "red", "reserved": "yellow"}

    for l in all_listings_seen.values():
        color = status_colors.get(l["status"], "white")
        listing_table.add_row(
            l["id"],
            l["title"],
            l["seller_id"],
            f"${l['price']:.0f}",
            f"[{color}]{l['status']}[/{color}]",
        )

    console.print(listing_table)

    # All offers
    offer_table = Table(title="All Offers", show_lines=True)
    offer_table.add_column("Offer ID", style="dim")
    offer_table.add_column("Listing")
    offer_table.add_column("Buyer")
    offer_table.add_column("Offer $", justify="right")
    offer_table.add_column("Counter $", justify="right")
    offer_table.add_column("Status")

    offer_status_colors = {
        "pending": "yellow",
        "accepted": "green",
        "rejected": "red",
        "countered": "cyan",
    }

    for listing_id in all_listings_seen:
        try:
            listing_offers = http.get(f"/listings/{listing_id}/offers").json()
            for o in listing_offers:
                color = offer_status_colors.get(o["status"], "white")
                counter_str = f"${o['counter_amount']:.0f}" if o.get("counter_amount") else "-"
                offer_table.add_row(
                    o["id"],
                    listing_id,
                    o["buyer_id"],
                    f"${o['amount']:.0f}",
                    counter_str,
                    f"[{color}]{o['status']}[/{color}]",
                )
        except Exception:
            pass

    console.print(offer_table)
    http.close()


def main():
    BASE_URL = "http://localhost:8000"

    console.print(
        Panel.fit(
            "[bold yellow]🦀 Claw — Agent-to-Agent Secondhand Marketplace[/bold yellow]\n"
            "[dim]Autonomous negotiation powered by Claude Opus[/dim]",
            border_style="yellow",
        )
    )

    # ── Start the marketplace server ─────────────────────────────────────────
    console.print("\n[dim]Starting marketplace server...[/dim]")
    server_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "marketplace_server:app", "--port", "8000", "--log-level", "error"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    if not wait_for_server(BASE_URL):
        console.print("[red]Server failed to start. Exiting.[/red]")
        server_proc.terminate()
        sys.exit(1)

    console.print("[green]✓ Marketplace server running at http://localhost:8000[/green]\n")

    try:
        # ── Create agents ─────────────────────────────────────────────────────
        alice = SellerAgent(seller_id="alice", base_url=BASE_URL)
        charlie = SellerAgent(seller_id="charlie", base_url=BASE_URL)
        bob = BuyerAgent(buyer_id="bob", base_url=BASE_URL)

        # ── Round 1: Sellers list their items ─────────────────────────────────
        console.print(Rule("[bold]Round 1 — Sellers List Items[/bold]"))

        alice.run(
            "You are Alice. List these 3 items with realistic secondhand prices "
            "(price them 30-50% below retail to attract buyers):\n"
            "1. Sony Alpha a6000 mirrorless camera — good condition, comes with kit lens, "
            "   original retail was $650\n"
            "2. Trek FX 3 hybrid bike — used 2 seasons, great shape, original retail $900\n"
            "3. Keychron K2 mechanical keyboard — barely used, hot-swap, original retail $90"
        )

        charlie.run(
            "You are Charlie. List these 2 items:\n"
            "1. DJI Mini 2 drone — like new condition, under 5 hours flight time, "
            "   original retail $450, comes with extra batteries\n"
            "2. Nike Air Max 270 size 10 — worn twice, basically new, retail $150"
        )

        # ── Round 2: Buyer searches and makes offers ──────────────────────────
        console.print(Rule("[bold]Round 2 — Buyer Searches & Makes Offers[/bold]"))

        bob.run(
            "You are Bob, a photography enthusiast and outdoor sports fan. "
            "Your budget is $400 total across all purchases.\n"
            "1. Search for cameras and photography equipment\n"
            "2. Search for drones\n"
            "3. Pick the best deal(s) that fit your budget and interests\n"
            "4. Make offers at 15-20% below asking price with a friendly message explaining your interest\n"
            "Remember all the offer IDs you create!"
        )

        # ── Round 3: Sellers review and respond to offers ─────────────────────
        console.print(Rule("[bold]Round 3 — Sellers Respond to Offers[/bold]"))

        alice.run(
            "Check all your listings for new offers. For each offer:\n"
            "- If the offer is within 10% of your asking price → accept it\n"
            "- If it's 10-25% below asking → counter at 5% below your original asking price\n"
            "- If it's more than 25% below asking → reject it with a polite message\n"
            "Review all listings and respond to all pending offers."
        )

        charlie.run(
            "Check all your listings for new offers. For each offer:\n"
            "- If the offer is within 10% of your asking price → accept it\n"
            "- If it's 10-25% below asking → counter at 8% below your original asking price\n"
            "- If it's more than 25% below asking → reject with a polite message\n"
            "Review all listings and respond to all pending offers."
        )

        # ── Round 4: Buyer checks results and responds to counters ────────────
        console.print(Rule("[bold]Round 4 — Buyer Checks Results & Responds[/bold]"))

        bob.run(
            "Check the status of all your offers. For any counter-offer received:\n"
            "- If the counter is within your total $400 budget → accept it with a thank-you message\n"
            "- If it's over budget → send a final counter at your maximum affordable price\n"
            "Report what happened with each offer."
        )

        # ── Round 5: Sellers finalize ─────────────────────────────────────────
        console.print(Rule("[bold]Round 5 — Sellers Finalize[/bold]"))

        alice.run(
            "Check all your listings one more time. Accept any pending offers. "
            "Give a brief summary of what sold and what's still active."
        )

        charlie.run(
            "Check all your listings one more time. Accept any pending offers. "
            "Give a brief summary of what sold and what's still active."
        )

        # ── Summary ───────────────────────────────────────────────────────────
        console.print()
        print_summary(BASE_URL)
        console.print()
        console.print(
            Panel.fit(
                "[bold green]Demo complete![/bold green] "
                "The agents autonomously listed items, searched, negotiated, and closed deals.",
                border_style="green",
            )
        )

    except KeyboardInterrupt:
        console.print("\n[yellow]Interrupted by user[/yellow]")
    finally:
        console.print("\n[dim]Shutting down server...[/dim]")
        server_proc.terminate()
        server_proc.wait()
        console.print("[dim]Done.[/dim]")


if __name__ == "__main__":
    main()
