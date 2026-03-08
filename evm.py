"""
EVM chain balance endpoints (native and ERC20)
"""

from fastapi import APIRouter, HTTPException
from web3 import Web3
import logging
import json
import asyncio
from utils import (
    _generate_cache_key,
    _get_cached_result,
    _set_cached_result,
    _get_cached_erc20_metadata,
    _set_cached_erc20_metadata,
    get_or_create_web3,
    update_balance,
    fetch_evm_native_balance,
    fetch_evm_erc20_balance
)

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/evm/{chain_id}/native/{address}")
async def get_evm_native_balance(chain_id: int, address: str, full: bool = False):
    """
    Get native token (ETH, MATIC, etc.) balance for an EVM address
    Returns formatted balance (ether) by default, or full JSON if full=true
    """
    # If full is specified, disregard cache
    if full:
        try:
            result = await fetch_evm_native_balance(chain_id, address, full=True)
            logger.info(f"API Response [GET /evm/{chain_id}/native/{address}?full=True]: {json.dumps(result, default=str)}")
            return result
        except Exception as e:
            logger.error(f"Error fetching EVM native balance: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    # Check cache first for simple requests
    cache_key = _generate_cache_key("evm_native", chain_id=chain_id, address=address)
    cached_result = _get_cached_result(cache_key)
    if cached_result is not None:
        logger.info(f"API Response [GET /evm/{chain_id}/native/{address}]: {json.dumps(cached_result, default=str)}")
        return cached_result
    
    try:
        if not Web3.is_address(address):
            raise HTTPException(status_code=400, detail="Invalid EVM address format")
        params = {"chain_id": chain_id, "address": address}
        result = await update_balance("evm_native", params)
        _set_cached_result(cache_key, result, endpoint="evm_native", params=params)
        logger.info(f"API Response [GET /evm/{chain_id}/native/{address}]: {json.dumps(result, default=str)}")
        return result
    except HTTPException: raise
    except Exception as e:
        logger.error(f"Error fetching EVM native balance: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/evm/{chain_id}/erc20/{erc20_contract_address}/{address}")
async def get_evm_erc20_balance(
    chain_id: int,
    erc20_contract_address: str,
    address: str,
    full: bool = False
):
    """
    Get ERC20 token balance for an EVM address
    Returns formatted balance by default, or full JSON if full=true
    """
    # If full is specified, disregard cache
    if full:
        try:
            result = await fetch_evm_erc20_balance(chain_id, erc20_contract_address, address, full=True)
            logger.info(f"API Response [GET /evm/{chain_id}/erc20/...]: {json.dumps(result, default=str)}")
            return result
        except Exception as e:
            logger.error(f"Error fetching ERC20 balance: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    # Check cache first for simple requests
    cache_key = _generate_cache_key("evm_erc20", chain_id=chain_id, erc20_contract_address=erc20_contract_address, address=address)
    cached_result = _get_cached_result(cache_key)
    if cached_result is not None:
        logger.info(f"API Response [GET /evm/{chain_id}/erc20/...]: {json.dumps(cached_result, default=str)}")
        return cached_result
    
    try:
        if not Web3.is_address(address) or not Web3.is_address(erc20_contract_address):
            raise HTTPException(status_code=400, detail="Invalid address format")
        params = {"chain_id": chain_id, "erc20_contract_address": erc20_contract_address, "address": address}
        result = await update_balance("evm_erc20", params)
        _set_cached_result(cache_key, result, endpoint="evm_erc20", params=params)
        logger.info(f"API Response [GET /evm/{chain_id}/erc20/...]: {json.dumps(result, default=str)}")
        return result
    except HTTPException: raise
    except Exception as e:
        logger.error(f"Error fetching ERC20 balance: {e}")
        raise HTTPException(status_code=500, detail=str(e))
