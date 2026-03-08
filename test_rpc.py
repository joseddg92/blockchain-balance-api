import pytest
import time
from utils import get_next_rpc, blacklist_rpc, _rpc_blacklist, _rpc_round_robin

def test_round_robin():
    chain_id = 1
    rpcs = ["rpc1", "rpc2", "rpc3"]
    _rpc_round_robin.clear()
    _rpc_blacklist.clear()

    assert get_next_rpc(chain_id, rpcs) == "rpc1"
    assert get_next_rpc(chain_id, rpcs) == "rpc2"
    assert get_next_rpc(chain_id, rpcs) == "rpc3"
    assert get_next_rpc(chain_id, rpcs) == "rpc1"

def test_blacklist():
    chain_id = 1
    rpcs = ["rpc1", "rpc2"]
    _rpc_round_robin.clear()
    _rpc_blacklist.clear()

    blacklist_rpc("rpc1")

    # Should skip rpc1 and go to rpc2
    assert get_next_rpc(chain_id, rpcs) == "rpc2"
    # Should stay on rpc2 since rpc1 is blacklisted
    assert get_next_rpc(chain_id, rpcs) == "rpc2"

def test_blacklist_expiry():
    chain_id = 1
    rpcs = ["rpc1"]
    _rpc_round_robin.clear()
    _rpc_blacklist.clear()

    # Blacklist with immediate expiry
    _rpc_blacklist["rpc1"] = time.time() - 1

    assert get_next_rpc(chain_id, rpcs) == "rpc1"

def test_no_valid_rpcs():
    chain_id = 1
    rpcs = ["rpc1"]
    _rpc_round_robin.clear()
    _rpc_blacklist.clear()

    blacklist_rpc("rpc1")
    assert get_next_rpc(chain_id, rpcs) is None
