"""
Claw Marketplace — Buyer Agent
Uses Claude (tool use) to search listings and negotiate purchases autonomously.
"""
import json
import httpx
from anthropic import Anthropic
from rich.console import Console
from rich.panel import Panel

console = Console()

BUYER_TOOLS = [
    {
        "name": "search_listings",
        "description": "Search available listings on the marketplace",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search keyword (searches title and description)",
                },
                "category": {
                    "type": "string",
                    "description": "Filter by category e.g. electronics, sports, fashion",
                },
                "max_price": {
                    "type": "number",
                    "description": "Maximum price filter in USD",
                },
                "min_price": {
                    "type": "number",
                    "description": "Minimum price filter in USD",
                },
            },
        },
    },
    {
        "name": "view_listing",
        "description": "Get full details of a specific listing",
        "input_schema": {
            "type": "object",
            "properties": {
                "listing_id": {"type": "string", "description": "The listing ID to view"}
            },
            "required": ["listing_id"],
        },
    },
    {
        "name": "make_offer",
        "description": "Make an offer on a listing",
        "input_schema": {
            "type": "object",
            "properties": {
                "listing_id": {"type": "string", "description": "The listing ID to make an offer on"},
                "amount": {
                    "type": "number",
                    "description": "Your offer amount in USD",
                },
                "message": {
                    "type": "string",
                    "description": "Optional message to the seller explaining your offer",
                },
            },
            "required": ["listing_id", "amount"],
        },
    },
    {
        "name": "accept_counter_offer",
        "description": "Accept a seller's counter-offer price on one of your offers",
        "input_schema": {
            "type": "object",
            "properties": {
                "offer_id": {"type": "string", "description": "The offer ID where seller countered"}
            },
            "required": ["offer_id"],
        },
    },
    {
        "name": "check_offer_status",
        "description": "Check the current status of an offer you made",
        "input_schema": {
            "type": "object",
            "properties": {
                "offer_id": {"type": "string", "description": "The offer ID to check"}
            },
            "required": ["offer_id"],
        },
    },
]


class BuyerAgent:
    def __init__(self, buyer_id: str, base_url: str = "http://localhost:8000"):
        self.buyer_id = buyer_id
        self.base_url = base_url
        self.client = Anthropic()
        self.http = httpx.Client(base_url=base_url, timeout=30.0)
        self.messages: list = []

    def _system_prompt(self) -> str:
        return (
            f"You are a smart buyer on Claw, a peer-to-peer secondhand marketplace. "
            f"Your buyer ID is '{self.buyer_id}'. "
            "Use the available tools to find items and make offers. "
            "When negotiating: be polite and reasonable. Explain why you're offering a certain price. "
            "Remember the offer IDs you create — you'll need them to check status. "
            "A good deal is when you get quality items significantly below their original retail price. "
            "Always be concise and friendly in your messages to sellers."
        )

    def _execute_tool(self, name: str, inputs: dict) -> str:
        try:
            if name == "search_listings":
                params = {}
                if "query" in inputs:
                    params["q"] = inputs["query"]
                if "category" in inputs:
                    params["category"] = inputs["category"]
                if "max_price" in inputs:
                    params["max_price"] = inputs["max_price"]
                if "min_price" in inputs:
                    params["min_price"] = inputs["min_price"]

                r = self.http.get("/listings", params=params)
                r.raise_for_status()
                listings = r.json()
                if not listings:
                    return json.dumps({"results": [], "message": "No listings found"})
                return json.dumps(
                    {
                        "results": [
                            {
                                "id": l["id"],
                                "title": l["title"],
                                "price": l["price"],
                                "category": l["category"],
                                "condition": l["condition"],
                                "description": l["description"][:150] + "..."
                                if len(l.get("description", "")) > 150
                                else l.get("description", ""),
                            }
                            for l in listings
                        ],
                        "count": len(listings),
                    }
                )

            elif name == "view_listing":
                listing_id = inputs["listing_id"]
                r = self.http.get(f"/listings/{listing_id}")
                r.raise_for_status()
                l = r.json()
                return json.dumps(
                    {
                        "id": l["id"],
                        "title": l["title"],
                        "description": l["description"],
                        "price": l["price"],
                        "category": l["category"],
                        "condition": l["condition"],
                        "status": l["status"],
                        "seller_id": l["seller_id"],
                    }
                )

            elif name == "make_offer":
                listing_id = inputs["listing_id"]
                payload = {
                    "buyer_id": self.buyer_id,
                    "amount": inputs["amount"],
                    "message": inputs.get("message", ""),
                }
                r = self.http.post(f"/listings/{listing_id}/offers", json=payload)
                r.raise_for_status()
                data = r.json()
                return json.dumps(
                    {
                        "success": True,
                        "offer_id": data["id"],
                        "listing_id": listing_id,
                        "amount": data["amount"],
                        "status": data["status"],
                        "message": f"Offer submitted! Offer ID: {data['id']} — save this to check status later.",
                    }
                )

            elif name == "accept_counter_offer":
                offer_id = inputs["offer_id"]
                r = self.http.patch(f"/offers/{offer_id}", json={"action": "accept", "message": "Accepting your counter-offer!"})
                r.raise_for_status()
                data = r.json()
                return json.dumps({
                    "success": True,
                    "offer_id": data["id"],
                    "final_status": data["status"],
                    "message": f"Deal done! Accepted seller's counter at ${data.get('counter_amount', data['amount']):.0f}",
                })

            elif name == "check_offer_status":
                offer_id = inputs["offer_id"]
                r = self.http.get(f"/offers/{offer_id}")
                r.raise_for_status()
                o = r.json()
                result = {
                    "offer_id": o["id"],
                    "amount": o["amount"],
                    "status": o["status"],
                }
                if o["status"] == "countered":
                    result["counter_amount"] = o.get("counter_amount")
                    result["counter_message"] = o.get("counter_message", "")
                return json.dumps(result)

            return json.dumps({"error": f"Unknown tool: {name}"})

        except httpx.HTTPStatusError as e:
            return json.dumps({"error": f"HTTP {e.response.status_code}: {e.response.text}"})
        except Exception as e:
            return json.dumps({"error": str(e)})

    def run(self, task: str) -> str:
        """Run the agent on a task, return final text response."""
        console.print(
            Panel(
                f"[bold]Task:[/bold] {task}",
                title=f"[green]Buyer Agent [{self.buyer_id}][/green]",
                border_style="green",
            )
        )
        self.messages.append({"role": "user", "content": task})

        while True:
            response = self.client.messages.create(
                model="claude-opus-4-6",
                max_tokens=2048,
                system=self._system_prompt(),
                tools=BUYER_TOOLS,
                messages=self.messages,
            )

            self.messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "end_turn":
                final_text = next(
                    (b.text for b in response.content if hasattr(b, "text")), ""
                )
                console.print(
                    Panel(
                        final_text,
                        title="[green]Buyer Response[/green]",
                        border_style="green",
                    )
                )
                return final_text

            # Handle tool calls
            tool_results = []
            for block in response.content:
                if block.type == "tool_use":
                    console.print(
                        f"  [dim green]→ Tool:[/dim green] [bold]{block.name}[/bold] "
                        f"[dim]{json.dumps(block.input, ensure_ascii=False)[:120]}[/dim]"
                    )
                    result = self._execute_tool(block.name, block.input)
                    console.print(f"  [dim]← {result[:200]}[/dim]")
                    tool_results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": result,
                        }
                    )

            self.messages.append({"role": "user", "content": tool_results})
