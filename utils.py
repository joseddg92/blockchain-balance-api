"""
Utility functions for caching and chainlist management
"""

import httpx
from typing import Optional, Dict, List, Any, Union
import logging
import time
import hashlib
import json
from collections import OrderedDict
from decimal import Decimal

# Configure logging
logger = logging.getLogger(__name__)

# Cache for chainlist JSON data
_chainlist_cache: Optional[List[Dict[str, Any]]] = None
_cache_timestamp: float = 0
_cache_ttl: int = 3600  # Cache for 1 hour

# Cache for balance results (LRU, 1024 items)
# Each entry: {"result": Any, "endpoint": str, "params": dict}
_balance_cache: OrderedDict[str, Dict[str, Any]] = OrderedDict()
MAX_BALANCE_CACHE_SIZE = 1024

# Cache for permanent entries (ERC20 metadata)
_metadata_cache: Dict[str, Any] = {}

# Persistent HTTP client
_http_client: Optional[httpx.AsyncClient] = None


def get_http_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(timeout=30.0)
    return _http_client


# Cache for Web3 clients (keyed by rpc_url)
_web3_cache: Dict[str, Any] = {}

# RPC blacklist (URL -> expiry_timestamp)
_rpc_blacklist: Dict[str, float] = {}
RPC_BLACKLIST_DURATION = 300  # 5 minutes

# Round-robin trackers (chain_id -> current_index)
_rpc_round_robin: Dict[int, int] = {}


async def _fetch_chainlist_json() -> Optional[List[Dict[str, Any]]]:
    """
    Fetch chainlist JSON from chainlist.org/rpcs.json
    """
    try:
        client = get_http_client()
        url = "https://chainlist.org/rpcs.json"
        response = await client.get(url)

        if response.status_code == 200:
            return response.json()
        else:
            logger.warning(f"Chainlist API returned status {response.status_code}")
            return None
    except Exception as e:
        logger.error(f"Error fetching chainlist JSON: {e}")
        return None


def _generate_cache_key(endpoint: str, **kwargs) -> str:
    """
    Generate a cache key from endpoint name and parameters
    """
    key_data = {"endpoint": endpoint, **kwargs}
    key_string = json.dumps(key_data, sort_keys=True)
    return hashlib.md5(key_string.encode()).hexdigest()


def _get_cached_result(cache_key: str) -> Optional[Any]:
    """
    Get cached result from the LRU balance cache.
    Moves the accessed item to the end (most recently used).
    """
    if cache_key in _balance_cache:
        # Move to end to mark as most recently used
        _balance_cache.move_to_end(cache_key)
        logger.debug(f"Cache hit for key: {cache_key}")
        return _balance_cache[cache_key]["result"]
    return None


def _set_cached_result(cache_key: str, result: Any, endpoint: str = None, params: dict = None):
    """
    Store result in the LRU balance cache.
    Enforces MAX_BALANCE_CACHE_SIZE limit.
    """
    if cache_key in _balance_cache:
        _balance_cache.move_to_end(cache_key)
    
    _balance_cache[cache_key] = {
        "result": result,
        "endpoint": endpoint,
        "params": params
    }

    if len(_balance_cache) > MAX_BALANCE_CACHE_SIZE:
        # Pop the oldest item (from the beginning)
        old_key, _ = _balance_cache.popitem(last=False)
        logger.debug(f"Cache evicted oldest key: {old_key}")

    logger.debug(f"Cached result for key: {cache_key}")


def _get_erc20_metadata_key(chain_id: int, contract_address: str) -> str:
    """
    Generate a cache key for ERC20 metadata (chain_id + contract_address)
    """
    return _generate_cache_key("erc20_metadata", chain_id=chain_id, contract_address=contract_address.lower())


def _get_cached_erc20_metadata(chain_id: int, contract_address: str) -> Optional[Dict[str, Any]]:
    """
    Get cached ERC20 metadata (symbol and decimals) if it exists.
    """
    cache_key = _get_erc20_metadata_key(chain_id, contract_address)
    return _metadata_cache.get(cache_key)


def _set_cached_erc20_metadata(chain_id: int, contract_address: str, decimals: Optional[int] = None, symbol: Optional[str] = None):
    """
    Store ERC20 metadata in permanent metadata cache.
    Only updates provided fields.
    """
    cache_key = _get_erc20_metadata_key(chain_id, contract_address)
    if cache_key not in _metadata_cache:
        _metadata_cache[cache_key] = {"decimals": None, "symbol": None}

    if decimals is not None:
        _metadata_cache[cache_key]["decimals"] = decimals
    if symbol is not None:
        _metadata_cache[cache_key]["symbol"] = symbol

    logger.debug(f"Cached ERC20 metadata for chain {chain_id}, contract {contract_address}: {_metadata_cache[cache_key]}")


async def get_chainlist_rpcs(chain_id: int) -> List[str]:
    """
    Fetch up to 20 RPC URLs for a given chain ID from chainlist.org/rpcs.json
    """
    global _chainlist_cache, _cache_timestamp
    
    current_time = time.time()
    if _chainlist_cache is None or (current_time - _cache_timestamp) > _cache_ttl:
        _chainlist_cache = await _fetch_chainlist_json()
        _cache_timestamp = current_time
    
    if not _chainlist_cache:
        return []

    rpcs = []
    for chain in _chainlist_cache:
        if chain.get("chainId") == chain_id:
            for rpc_entry in chain.get("rpc", []):
                url = rpc_entry.get("url") if isinstance(rpc_entry, dict) else rpc_entry
                if url and isinstance(url, str) and url.startswith("http"):
                    rpcs.append(url)
                if len(rpcs) >= 20:
                    break
            break
    return rpcs


def get_next_rpc(chain_id: int, rpcs: List[str]) -> Optional[str]:
    """
    Get the next non-blacklisted RPC using round-robin.
    """
    current_time = time.time()
    # Filter out blacklisted RPCs
    valid_rpcs = [url for url in rpcs if _rpc_blacklist.get(url, 0) < current_time]
    
    if not valid_rpcs:
        return None

    index = _rpc_round_robin.get(chain_id, 0)
    # Ensure index is within bounds of currently valid RPCs
    index = index % len(valid_rpcs)
    rpc_url = valid_rpcs[index]

    # Update tracker for next time
    _rpc_round_robin[chain_id] = (index + 1) % len(valid_rpcs)
    return rpc_url


def blacklist_rpc(rpc_url: str):
    """
    Temporarily blacklist an RPC URL.
    """
    _rpc_blacklist[rpc_url] = time.time() + RPC_BLACKLIST_DURATION
    logger.warning(f"Blacklisted RPC: {rpc_url} for {RPC_BLACKLIST_DURATION} seconds")


async def get_chainlist_rpc(chain_id: int) -> Optional[str]:
    """
    DEPRECATED: Use get_chainlist_rpcs and get_next_rpc for multi-RPC support.
    """
    rpcs = await get_chainlist_rpcs(chain_id)
    return get_next_rpc(chain_id, rpcs)


def get_web3_for_rpc(rpc_url: str) -> Optional[Any]:
    """
    Get or create Web3 instance for a specific RPC URL.
    """
    from web3 import Web3
    if rpc_url in _web3_cache:
        w3 = _web3_cache[rpc_url]
        try:
            if w3.is_connected():
                return w3
            del _web3_cache[rpc_url]
        except Exception:
            del _web3_cache[rpc_url]

    try:
        w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={'timeout': 10}))
        if w3.is_connected():
            _web3_cache[rpc_url] = w3
            return w3
    except Exception as e:
        logger.warning(f"Failed to connect to RPC {rpc_url}: {e}")
    return None


async def get_or_create_web3(chain_id: int) -> Optional[Dict[str, Any]]:
    """
    DEPRECATED: Use get_web3_for_rpc for explicit fallback control.
    """
    rpcs = await get_chainlist_rpcs(chain_id)
    rpc_url = get_next_rpc(chain_id, rpcs)
    if not rpc_url:
        return None

    w3 = get_web3_for_rpc(rpc_url)
    if w3:
        return {'w3': w3, 'rpc_url': rpc_url}
    return None


async def fetch_btc_balance(address: str, full: bool = False) -> Union[float, Dict[str, Any]]:
    """
    Fetch Bitcoin balance for an address using mempool.space API
    """
    client = get_http_client()
    url = f"https://mempool.space/api/address/{address}"
    response = await client.get(url)

    if response.status_code == 404:
        raise Exception("Bitcoin address not found")
    elif response.status_code != 200:
        raise Exception(f"Error fetching BTC balance: {response.status_code}")

    data = response.json()
    chain_stats = data.get("chain_stats", {})
    mempool_stats = data.get("mempool_stats", {})

    funded = chain_stats.get("funded_txo_sum", 0) + mempool_stats.get("funded_txo_sum", 0)
    spent = chain_stats.get("spent_txo_sum", 0) + mempool_stats.get("spent_txo_sum", 0)
    balance_satoshi = funded - spent
    balance_btc = Decimal(balance_satoshi) / Decimal(100_000_000)

    if full:
        return {
            "address": address,
            "balance_satoshi": balance_satoshi,
            "balance_btc": float(balance_btc),
            "confirmed_balance_satoshi": chain_stats.get("funded_txo_sum", 0) - chain_stats.get("spent_txo_sum", 0),
            "unconfirmed_balance_satoshi": mempool_stats.get("funded_txo_sum", 0) - mempool_stats.get("spent_txo_sum", 0)
        }
    return float(balance_btc)


async def fetch_evm_native_balance(chain_id: int, address: str, full: bool = False) -> Union[float, Dict[str, Any]]:
    """
    Fetch native token balance for an EVM address with RPC fallback.
    """
    from web3 import Web3
    if not Web3.is_address(address):
        raise Exception("Invalid EVM address format")

    rpcs = await get_chainlist_rpcs(chain_id)
    if not rpcs:
        raise Exception(f"No RPCs found for chain {chain_id}")

    # Try up to 20 RPCs
    last_error = None
    for _ in range(min(len(rpcs), 20)):
        rpc_url = get_next_rpc(chain_id, rpcs)
        if not rpc_url: break

        w3 = get_web3_for_rpc(rpc_url)
        if not w3:
            blacklist_rpc(rpc_url)
            continue

        try:
            balance_wei = w3.eth.get_balance(Web3.to_checksum_address(address))
            balance_ether = Web3.from_wei(balance_wei, "ether")

            if full:
                return {
                    "address": address, "chain_id": chain_id,
                    "balance_wei": str(balance_wei), "balance_ether": str(balance_ether),
                    "rpc_url": rpc_url
                }
            return float(balance_ether)
        except Exception as e:
            logger.warning(f"RPC failure for {rpc_url}: {e}")
            blacklist_rpc(rpc_url)
            last_error = e

    raise Exception(f"Failed to fetch EVM native balance after trying multiple RPCs: {last_error}")


async def fetch_evm_erc20_balance(chain_id: int, erc20_contract_address: str, address: str, full: bool = False) -> Union[float, Dict[str, Any]]:
    """
    Fetch ERC20 token balance for an EVM address with RPC fallback.
    """
    from web3 import Web3
    if not Web3.is_address(address) or not Web3.is_address(erc20_contract_address):
        raise Exception("Invalid address format")

    rpcs = await get_chainlist_rpcs(chain_id)
    if not rpcs:
        raise Exception(f"No RPCs found for chain {chain_id}")

    erc20_abi = [
        {"constant": True, "inputs": [{"name": "_owner", "type": "address"}], "name": "balanceOf", "outputs": [{"name": "balance", "type": "uint256"}], "type": "function"},
        {"constant": True, "inputs": [], "name": "decimals", "outputs": [{"name": "", "type": "uint8"}], "type": "function"},
        {"constant": True, "inputs": [], "name": "symbol", "outputs": [{"name": "", "type": "string"}], "type": "function"}
    ]

    last_error = None
    for _ in range(min(len(rpcs), 20)):
        rpc_url = get_next_rpc(chain_id, rpcs)
        if not rpc_url: break

        w3 = get_web3_for_rpc(rpc_url)
        if not w3:
            blacklist_rpc(rpc_url)
            continue

        try:
            contract = w3.eth.contract(address=Web3.to_checksum_address(erc20_contract_address), abi=erc20_abi)

            # Metadata fetching
            metadata = _get_cached_erc20_metadata(chain_id, erc20_contract_address)
            decimals = metadata.get("decimals") if metadata else None
            symbol = metadata.get("symbol") if metadata else None

            if decimals is None:
                try: decimals = contract.functions.decimals().call()
                except Exception: decimals = 18
                _set_cached_erc20_metadata(chain_id, erc20_contract_address, decimals=decimals)

            if full and symbol is None:
                try: symbol = contract.functions.symbol().call()
                except Exception: symbol = "UNKNOWN"
                _set_cached_erc20_metadata(chain_id, erc20_contract_address, symbol=symbol)

            balance_raw = contract.functions.balanceOf(Web3.to_checksum_address(address)).call()
            balance_formatted = balance_raw / (10 ** decimals)

            if full:
                return {
                    "address": address, "chain_id": chain_id, "contract_address": erc20_contract_address,
                    "balance_raw": str(balance_raw), "balance_formatted": str(balance_formatted),
                    "decimals": decimals, "symbol": symbol, "rpc_url": rpc_url
                }
            return float(balance_formatted)
        except Exception as e:
            logger.warning(f"RPC failure for {rpc_url}: {e}")
            blacklist_rpc(rpc_url)
            last_error = e

    raise Exception(f"Failed to fetch ERC20 balance after trying multiple RPCs: {last_error}")


async def update_balance(endpoint: str, params: dict) -> float:
    """
    Update balance for a given endpoint and parameters
    """
    if endpoint == "btc":
        return await fetch_btc_balance(params["address"])
    elif endpoint == "evm_native":
        return await fetch_evm_native_balance(params["chain_id"], params["address"])
    elif endpoint == "evm_erc20":
        return await fetch_evm_erc20_balance(params["chain_id"], params["erc20_contract_address"], params["address"])
    else:
        raise ValueError(f"Unknown endpoint: {endpoint}")


# Export functions for use in other modules
__all__ = [
    '_generate_cache_key',
    '_get_cached_result',
    '_set_cached_result',
    '_get_cached_erc20_metadata',
    '_set_cached_erc20_metadata',
    'get_chainlist_rpc',
    'get_or_create_web3',
    'update_balance',
    '_balance_cache'
]
