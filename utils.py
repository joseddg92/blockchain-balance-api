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


# Cache for Web3 clients (keyed by chain_id)
# Stores dict with 'w3' (Web3 instance) and 'rpc_url' (string)
_web3_cache: Dict[int, Dict[str, Any]] = {}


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


async def get_chainlist_rpc(chain_id: int) -> Optional[str]:
    """
    Fetch RPC URL for a given chain ID from chainlist.org/rpcs.json
    Uses cached data to avoid repeated downloads.
    """
    global _chainlist_cache, _cache_timestamp
    
    # Check if cache is valid
    current_time = time.time()
    if _chainlist_cache is None or (current_time - _cache_timestamp) > _cache_ttl:
        logger.info("Fetching chainlist JSON (cache miss or expired)")
        _chainlist_cache = await _fetch_chainlist_json()
        _cache_timestamp = current_time
        
        if _chainlist_cache is None:
            logger.error("Failed to fetch chainlist JSON")
            return None
    else:
        logger.debug("Using cached chainlist data")
    
    # Find chain by chainId
    for chain in _chainlist_cache:
        if chain.get("chainId") == chain_id:
            rpc_list = chain.get("rpc", [])
            if rpc_list and len(rpc_list) > 0:
                # Get the first RPC URL
                first_rpc = rpc_list[0]
                if isinstance(first_rpc, dict):
                    rpc_url = first_rpc.get("url")
                    if rpc_url and isinstance(rpc_url, str):
                        return rpc_url
                elif isinstance(first_rpc, str):
                    return first_rpc
    
    logger.warning(f"Chain ID {chain_id} not found in chainlist")
    return None


def get_cached_web3(chain_id: int) -> Optional[Dict[str, Any]]:
    """
    Get cached Web3 client for a chain_id if it exists and is still connected
    Returns dict with 'w3' and 'rpc_url' if cached and connected, None otherwise
    """
    if chain_id in _web3_cache:
        cache_entry = _web3_cache[chain_id]
        w3 = cache_entry.get('w3')
        try:
            # Verify connection is still active
            if w3.is_connected():
                logger.debug(f"Using cached Web3 client for chain {chain_id}")
                return cache_entry
            else:
                # Connection lost, remove from cache
                logger.warning(f"Cached Web3 client for chain {chain_id} lost connection, removing from cache")
                del _web3_cache[chain_id]
        except Exception as e:
            # Error checking connection, remove from cache
            logger.warning(f"Error checking cached Web3 client for chain {chain_id}: {e}, removing from cache")
            del _web3_cache[chain_id]
    return None


def set_cached_web3(chain_id: int, w3: Any, rpc_url: str):
    """
    Cache a Web3 client for a chain_id along with its RPC URL
    """
    _web3_cache[chain_id] = {
        'w3': w3,
        'rpc_url': rpc_url
    }
    logger.debug(f"Cached Web3 client for chain {chain_id}")


async def get_or_create_web3(chain_id: int) -> Optional[Dict[str, Any]]:
    """
    Get or create a Web3 client for a chain_id
    Returns dict with 'w3' (Web3 instance) and 'rpc_url' (string) if available and connected,
    otherwise creates and caches a new one
    """
    from web3 import Web3
    
    # Try to get cached client
    cached = get_cached_web3(chain_id)
    if cached is not None:
        return cached
    
    # Create new client
    rpc_url = await get_chainlist_rpc(chain_id)
    if not rpc_url:
        return None
    
    w3 = Web3(Web3.HTTPProvider(rpc_url, cache_allowed_requests=True))
    
    # Verify connection
    if not w3.is_connected():
        logger.error(f"Could not connect to RPC endpoint for chain {chain_id}")
        return None
    
    # Cache the client
    set_cached_web3(chain_id, w3, rpc_url)
    logger.info(f"Created and cached new Web3 client for chain {chain_id}")
    return {
        'w3': w3,
        'rpc_url': rpc_url
    }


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
    Fetch native token balance for an EVM address
    """
    from web3 import Web3
    web3_info = await get_or_create_web3(chain_id)
    if not web3_info:
        raise Exception(f"Could not connect to RPC for chain {chain_id}")

    w3, rpc_url = web3_info['w3'], web3_info['rpc_url']
    if not Web3.is_address(address):
        raise Exception("Invalid EVM address format")

    balance_wei = w3.eth.get_balance(Web3.to_checksum_address(address))
    balance_ether = Web3.from_wei(balance_wei, "ether")

    if full:
        return {
            "address": address,
            "chain_id": chain_id,
            "balance_wei": str(balance_wei),
            "balance_ether": str(balance_ether),
            "rpc_url": rpc_url
        }
    return float(balance_ether)


async def fetch_evm_erc20_balance(chain_id: int, erc20_contract_address: str, address: str, full: bool = False) -> Union[float, Dict[str, Any]]:
    """
    Fetch ERC20 token balance for an EVM address
    """
    from web3 import Web3
    web3_info = await get_or_create_web3(chain_id)
    if not web3_info:
        raise Exception(f"Could not connect to RPC for chain {chain_id}")

    w3, rpc_url = web3_info['w3'], web3_info['rpc_url']
    if not Web3.is_address(address) or not Web3.is_address(erc20_contract_address):
        raise Exception("Invalid address format")

    erc20_abi = [
        {"constant": True, "inputs": [{"name": "_owner", "type": "address"}], "name": "balanceOf", "outputs": [{"name": "balance", "type": "uint256"}], "type": "function"},
        {"constant": True, "inputs": [], "name": "decimals", "outputs": [{"name": "", "type": "uint8"}], "type": "function"},
        {"constant": True, "inputs": [], "name": "symbol", "outputs": [{"name": "", "type": "string"}], "type": "function"}
    ]

    contract = w3.eth.contract(address=Web3.to_checksum_address(erc20_contract_address), abi=erc20_abi)

    # Check metadata cache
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
            "address": address,
            "chain_id": chain_id,
            "contract_address": erc20_contract_address,
            "balance_raw": str(balance_raw),
            "balance_formatted": str(balance_formatted),
            "decimals": decimals,
            "symbol": symbol,
            "rpc_url": rpc_url
        }
    return float(balance_formatted)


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
