"""
Claw Marketplace — Seller Agent
Uses Claude (tool use) to list items and negotiate offers autonomously.
"""
import json
import httpx
from anthropic import Anthropic
from rich.console import Console
from rich.panel import Panel
from rich.text import Text

console = Console()

SELLER_TOOLS = [
    {
        "name": "create_listing",
        "description": "Create a new item listing on the marketplace",
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short item title"},
                "description": {
                    "type": "string",
                    "description": "Detailed item description including features and condition details",
                },
                "price": {"type": "number", "description": "Asking price in USD"},
                "category": {
                    "type": "string",
                    "description": "Category e.g. electronics, sports, fashion, home, collectibles",
                },
                "condition": {
                    "type": "string",
                    "enum": ["new", "like_new", "good", "fair", "poor"],
                    "description": "Item condition",
                },
            },
            "required": ["title", "description", "price", "category", "condition"],
        },
    },
    {
        "name": "view_my_listings",
        "description": "View all your active and sold listings",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "view_offers",
        "description": "View all offers on a specific listing",
        "input_schema": {
            "type": "object",
            "properties": {
                "listing_id": {
                    "type": "string",
                    "description": "The listing ID to check offers for",
                }
            },
            "required": ["listing_id"],
        },
    },
    {
        "name": "respond_to_offer",
        "description": "Accept, reject, or counter an offer from a buyer",
        "input_schema": {
            "type": "object",
            "properties": {
                "offer_id": {"type": "string", "description": "The offer ID to respond to"},
                "action": {
                    "type": "string",
                    "enum": ["accept", "reject", "counter"],
                    "description": "Your response: accept the offer, reject it, or make a counter-offer",
                },
                "counter_amount": {
                    "type": "number",
                    "description": "Your counter-offer price (required if action is 'counter')",
                },
                "message": {
                    "type": "string",
                    "description": "Optional message to the buyer",
                },
            },
            "required": ["offer_id", "action"],
        },
    },
]


class SellerAgent:
    def __init__(self, seller_id: str, base_url: str = "http://localhost:8000"):
        self.seller_id = seller_id
        self.base_url = base_url
        self.client = Anthropic()
        self.http = httpx.Client(base_url=base_url, timeout=30.0)
        self.messages: list = []

    def _system_prompt(self) -> str:
        return (
            f"You are a savvy seller on Claw, a peer-to-peer secondhand marketplace. "
            f"Your seller ID is '{self.seller_id}'. "
            "Use the available tools to list items and manage offers. "
            "When negotiating: be friendly but firm. Aim for the best price. "
            "If an offer is reasonable (within 15% of asking), accept it. "
            "If it's low, make a fair counter-offer with a brief explanation. "
            "Always be concise and professional."
        )

    def _execute_tool(self, name: str, inputs: dict) -> str:
        try:
            if name == "create_listing":
                payload = {**inputs, "seller_id": self.seller_id}
                r = self.http.post("/listings", json=payload)
                r.raise_for_status()
                data = r.json()
                return json.dumps(
                    {
                        "success": True,
                        "listing_id": data["id"],
                        "title": data["title"],
                        "price": data["price"],
                        "message": f"Listing created! ID: {data['id']}",
                    }
                )

            elif name == "view_my_listings":
                r = self.http.get(f"/sellers/{self.seller_id}/listings")
                r.raise_for_status()
                listings = r.json()
                if not listings:
                    return json.dumps({"listings": [], "message": "No listings yet"})
                return json.dumps(
                    {
                        "listings": [
                            {
                                "id": l["id"],
                                "title": l["title"],
                                "price": l["price"],
                                "status": l["status"],
                            }
                            for l in listings
                        ]
                    }
                )

            elif name == "view_offers":
                listing_id = inputs["listing_id"]
                r = self.http.get(f"/listings/{listing_id}/offers")
                r.raise_for_status()
                offers = r.json()
                if not offers:
                    return json.dumps({"offers": [], "message": "No offers yet"})
                return json.dumps(
                    {
                        "offers": [
                            {
                                "offer_id": o["id"],
                                "buyer_id": o["buyer_id"],
                                "amount": o["amount"],
                                "message": o["message"],
                                "status": o["status"],
                            }
                            for o in offers
                        ]
                    }
                )

            elif name == "respond_to_offer":
                offer_id = inputs["offer_id"]
                payload = {
                    "action": inputs["action"],
                    "counter_amount": inputs.get("counter_amount"),
                    "message": inputs.get("message", ""),
                }
                r = self.http.patch(f"/offers/{offer_id}", json=payload)
                r.raise_for_status()
                data = r.json()
                return json.dumps(
                    {
                        "success": True,
                        "offer_id": data["id"],
                        "new_status": data["status"],
                        "counter_amount": data.get("counter_amount"),
                    }
                )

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
                title=f"[cyan]Seller Agent [{self.seller_id}][/cyan]",
                border_style="cyan",
            )
        )
        self.messages.append({"role": "user", "content": task})

        while True:
            response = self.client.messages.create(
                model="claude-opus-4-6",
                max_tokens=2048,
                system=self._system_prompt(),
                tools=SELLER_TOOLS,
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
                        title="[cyan]Seller Response[/cyan]",
                        border_style="cyan",
                    )
                )
                return final_text

            # Handle tool calls
            tool_results = []
            for block in response.content:
                if block.type == "tool_use":
                    console.print(
                        f"  [dim cyan]→ Tool:[/dim cyan] [bold]{block.name}[/bold] "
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
