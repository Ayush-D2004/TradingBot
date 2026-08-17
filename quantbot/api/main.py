from fastapi import FastAPI, WebSocket, Request, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
import asyncio
import os
import json
import structlog

logger = structlog.get_logger(__name__)

app = FastAPI(title="QuantBot Management UI", version="1.0.0")

# Setup templates directory
# For scaffolding we assume templates are in quantbot/api/templates
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))

# In-memory default state for the dashboard UI
SYSTEM_STATE = {
    "status": "RUNNING",
    "total_equity": 10500.00,
    "unrealized_pnl": 500.00,
    "realized_pnl": 250.00,
    "drawdown": 0.02,
    "circuit_breaker": "NORMAL",
    "open_positions": [
        {"symbol": "BTCUSDT", "size": 1.5, "entry_price": 60000.0, "unrealized_pnl": 450.0},
        {"symbol": "ETHUSDT", "size": -10.0, "entry_price": 3000.0, "unrealized_pnl": 50.0}
    ],
    "recent_trades": [
        {"id": "t1", "symbol": "BTCUSDT", "side": "BUY", "price": 59950.0, "qty": 0.5, "pnl": 0.0, "signal": "RegimeFilteredMomentum"}
    ]
}

# Keep track of active websocket connections for log streaming
class ConnectionManager:
    def __init__(self):
        self.active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, message: str):
        for connection in self.active_connections:
            try:
                await connection.send_text(message)
            except Exception as e:
                logger.error("ws_broadcast_error", error=str(e))

ws_manager = ConnectionManager()

@app.get("/", response_class=HTMLResponse)
async def get_dashboard(request: Request):
    """
    Renders the main dashboard HTML.
    """
    return templates.TemplateResponse(request=request, name="index.html", context={"state": SYSTEM_STATE})

@app.get("/api/state")
async def get_state():
    """
    Returns the current system state as JSON.
    """
    return SYSTEM_STATE

class CommandRequest(BaseModel):
    command: str
    args: dict = {}

@app.post("/api/command")
async def execute_command(req: CommandRequest):
    """
    Executes a manual command from the UI (e.g., HALT, LIQUIDATE).
    """
    logger.info("manual_command_received", command=req.command, args=req.args)
    if req.command == "HALT":
        SYSTEM_STATE["status"] = "HALTED"
        SYSTEM_STATE["circuit_breaker"] = "HARD_STOP"
        return {"status": "success", "message": "System Halted"}
    elif req.command == "START":
        SYSTEM_STATE["status"] = "RUNNING"
        SYSTEM_STATE["circuit_breaker"] = "NORMAL"
        return {"status": "success", "message": "System Started"}
    
    return {"status": "error", "message": "Unknown Command"}

@app.websocket("/ws/logs")
async def websocket_endpoint(websocket: WebSocket):
    """
    Streams live logs and state updates to the UI.
    """
    await ws_manager.connect(websocket)
    try:
        while True:
            # Keep connection alive, can accept inputs if needed
            data = await websocket.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)

# Background task to simulate live updates for the UI
async def simulate_live_updates():
    while True:
        await asyncio.sleep(2.0)
        # Randomize pnl slightly for visual effect
        import random
        SYSTEM_STATE["unrealized_pnl"] += random.uniform(-10, 10)
        SYSTEM_STATE["total_equity"] = 10000.0 + SYSTEM_STATE["realized_pnl"] + SYSTEM_STATE["unrealized_pnl"]
        
        # Broadcast state update via WS
        await ws_manager.broadcast(json.dumps({"type": "state_update", "data": SYSTEM_STATE}))

@app.on_event("startup")
async def startup_event():
    asyncio.create_task(simulate_live_updates())
