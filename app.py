"""
Blockchain Balance API
A REST API to query Bitcoin and EVM chain balances
"""

from fastapi import FastAPI
import logging
import json
import asyncio
from btc import router as btc_router
from evm import router as evm_router
from utils import _balance_cache, update_balance, get_http_client
from contextlib import asynccontextmanager

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

async def background_update_task():
    """
    Background task that updates the balance of the oldest item in the cache every 60 seconds.
    """
    while True:
        try:
            await asyncio.sleep(60)
            if not _balance_cache:
                continue

            # Pick the oldest item (first item in OrderedDict)
            # We use next(iter(...)) to get the first key without removing it
            oldest_key = next(iter(_balance_cache))
            entry = _balance_cache.get(oldest_key)
            if not entry:
                continue

            endpoint = entry.get("endpoint")
            params = entry.get("params")

            if endpoint and params:
                logger.info(f"Background update: Updating balance for {endpoint} {params}")
                try:
                    new_balance = await update_balance(endpoint, params)
                    # Update the result in the cache if it still exists
                    if oldest_key in _balance_cache:
                        _balance_cache[oldest_key]["result"] = new_balance
                        _balance_cache.move_to_end(oldest_key)
                        logger.info(f"Background update: Success for {oldest_key}")
                except Exception as e:
                    logger.error(f"Background update: Failed for {oldest_key}: {e}")
                    # If it failed, move it to the end anyway to cycle
                    if oldest_key in _balance_cache:
                        _balance_cache.move_to_end(oldest_key)

        except Exception as e:
            logger.error(f"Error in background update task: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Start background task
    bg_task = asyncio.create_task(background_update_task())
    yield
    # Shutdown: Clean up resources
    bg_task.cancel()
    try:
        await bg_task
    except asyncio.CancelledError:
        pass
    client = get_http_client()
    await client.aclose()


app = FastAPI(
    title="Blockchain Balance API",
    description="API to query Bitcoin and EVM chain balances",
    version="1.0.0",
    lifespan=lifespan
)

# Include routers
app.include_router(btc_router)
app.include_router(evm_router)


@app.get("/")
async def root():
    """Root endpoint"""
    response = {
        "message": "Blockchain Balance API",
        "endpoints": {
            "btc": "/btc/<address>",
            "evm_native": "/evm/<chainid>/native/<address>",
            "evm_erc20": "/evm/<chainid>/erc20/<erc20-ca>/<address>"
        }
    }
    logger.info(f"API Response [GET /]: {json.dumps(response)}")
    return response


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)

