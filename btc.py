"""
Bitcoin (BTC) balance endpoints
"""

from fastapi import APIRouter, HTTPException
import httpx
from typing import Optional
from decimal import Decimal
import logging
import json
from utils import _generate_cache_key, _get_cached_result, _set_cached_result, update_balance, fetch_btc_balance

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/btc/{address}")
async def get_btc_balance(address: str, full: bool = False):
    """
    Get Bitcoin balance for an address using mempool.space API
    Returns formatted balance (BTC) by default, or full JSON if full=true
    """
    # If full is specified, disregard cache
    if full:
        try:
            result = await fetch_btc_balance(address, full=True)
            logger.info(f"API Response [GET /btc/{address}?full=True]: {json.dumps(result, default=str)}")
            return result
        except Exception as e:
            logger.error(f"Error fetching BTC balance: {e}")
            if "not found" in str(e).lower():
                raise HTTPException(status_code=404, detail=str(e))
            raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")

    # Check cache first for simple requests
    cache_key = _generate_cache_key("btc", address=address)
    cached_result = _get_cached_result(cache_key)
    if cached_result is not None:
        logger.info(f"API Response [GET /btc/{address}]: {json.dumps(cached_result, default=str)}")
        return cached_result
    
    try:
        # Fetch new balance and add to cache
        params = {"address": address}
        result = await update_balance("btc", params)
        _set_cached_result(cache_key, result, endpoint="btc", params=params)
        logger.info(f"API Response [GET /btc/{address}]: {json.dumps(result, default=str)}")
        return result
            
    except Exception as e:
        logger.error(f"HTTP error fetching BTC balance: {e}")
        raise HTTPException(status_code=503, detail="Service unavailable")
    except Exception as e:
        logger.error(f"Error fetching BTC balance: {e}")
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")
