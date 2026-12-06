import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from . import alerts, database, guard, metrics, scheduler
from . import stats as statistics
from .security import validate_url
from .services import check
from .static import mount_static


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """The scheduler only runs when APIWATCH_SCHEDULER=1; otherwise APIWatch checks only when asked."""
    task = asyncio.create_task(scheduler.loop(check)) if scheduler.enabled() else None
    try:
        yield
    finally:
        if task:
            task.cancel()


app = FastAPI(title="APIWatch", description="Local API health and performance monitor", lifespan=lifespan)
app.middleware("http")(guard.guard)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"], allow_methods=["*"], allow_headers=["*"])


class EndpointIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    url: str = Field(max_length=2048)
    method: Literal["GET", "POST", "HEAD"] = "GET"
    timeout: float = Field(5, ge=1, le=30)
    interval_seconds: int | None = Field(
        None, ge=scheduler.MIN_INTERVAL_SECONDS, le=scheduler.MAX_INTERVAL_SECONDS, description="Check automatically every N seconds (needs APIWATCH_SCHEDULER=1). Empty means manual checks only."
    )
    webhook_url: str | None = Field(None, max_length=2048, description="Optional URL called with a JSON body when the endpoint goes down or recovers.")


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "APIWatch"}


def public(item: dict | None):
    """API view of an endpoint: the webhook URL (often a secret) is replaced by its host."""
    if item is None:
        return None
    shown = dict(item)
    shown["has_webhook"] = bool(shown.get("webhook_url"))
    shown["webhook_url"] = alerts.mask_webhook(shown.get("webhook_url"))
    return shown


@app.get("/api/metrics", response_class=PlainTextResponse)
def prometheus_metrics():
    """Prometheus text format; ids only, never names or URLs. Needs the API key when one is configured."""
    return metrics.collect()


@app.get("/api/endpoints")
def list_endpoints():
    return [public(e) for e in database.endpoints()]


@app.post("/api/endpoints", status_code=201)
def create_endpoint(body: EndpointIn):
    url = validate_url(str(body.url))
    webhook = validate_url(body.webhook_url) if body.webhook_url else None
    now = datetime.now(timezone.utc).isoformat()
    with database.connect() as db:
        if db.execute("SELECT COUNT(*) FROM endpoints").fetchone()[0] >= guard.max_endpoints():
            raise HTTPException(409, "Endpoint limit reached.")
        cur = db.execute(
            "INSERT INTO endpoints(name,url,method,timeout,created_at,interval_seconds,webhook_url) VALUES(?,?,?,?,?,?,?)",
            (body.name.strip(), url, body.method, body.timeout, now, body.interval_seconds, webhook),
        )
        id = cur.lastrowid
    return public(database.endpoint(id))


@app.get("/api/endpoints/{id}")
def get_endpoint(id: int):
    value = database.endpoint(id)
    if not value:
        raise HTTPException(404, "Endpoint not found.")
    return public(value) | {"history": database.history(id)}


@app.delete("/api/endpoints/{id}", status_code=204)
def delete_endpoint(id: int):
    with database.connect() as db:
        if not db.execute("DELETE FROM endpoints WHERE id=?", (id,)).rowcount:
            raise HTTPException(404, "Endpoint not found.")


@app.post("/api/endpoints/{id}/check")
async def check_one(id: int):
    item = database.endpoint(id)
    if not item:
        raise HTTPException(404, "Endpoint not found.")
    return await check(item)


@app.post("/api/check-all")
async def check_all():
    results = []
    for item in database.endpoints():
        try:
            results.append(await check(item))
        except Exception:
            results.append({"endpoint_id": item["id"], "success": False, "error_message": "Internal check failure"})
    return results


@app.get("/api/endpoints/{id}/history")
def endpoint_history(id: int):
    if not database.endpoint(id):
        raise HTTPException(404, "Endpoint not found.")
    return database.history(id)


@app.get("/api/endpoints/{id}/alerts")
def endpoint_alerts(id: int):
    if not database.endpoint(id):
        raise HTTPException(404, "Endpoint not found.")
    return database.alerts_for(id)


@app.get("/api/endpoints/{id}/stats")
def endpoint_stats(id: int):
    if not database.endpoint(id):
        raise HTTPException(404, "Endpoint not found.")
    return statistics.summarize(database.checks_for(id))


@app.get("/api/dashboard/stats")
def stats():
    endpoints = database.endpoints()
    checks = database.history()
    recent = checks[:50]
    times = [c["response_time_ms"] for c in recent if c["response_time_ms"] is not None]
    healthy = sum(1 for e in endpoints if e.get("success") == 1)
    unhealthy = sum(1 for e in endpoints if e.get("success") == 0)
    return {
        "total_endpoints": len(endpoints),
        "healthy_endpoints": healthy,
        "unhealthy_endpoints": unhealthy,
        "average_response_time_ms": round(sum(times) / len(times), 2) if times else None,
        "recent_checks": recent,
        "success_count": sum(1 for c in recent if c["success"]),
        "failure_count": sum(1 for c in recent if not c["success"]),
    }


@app.delete("/api/history")
def clear_history():
    with database.connect() as db:
        db.execute("DELETE FROM checks")
    return {"message": "History cleared"}


mount_static(app)  # keep last: the API routes above must match first
