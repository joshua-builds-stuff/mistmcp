"""Exercise write policy without a network, credentials or live devices."""

from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from fastmcp.exceptions import NotFoundError, ToolError
from fastmcp.server.elicitation import CancelledElicitation, DeclinedElicitation

from mistmcp import server
from mistmcp.config import ServerConfig, config
from mistmcp.server import _configure_write_visibility
from mistmcp.tools import change_configuration_objects as changes
from mistmcp.tools import upgrades
from test_server import _build_fresh_mcp, _visible_names


async def call_upgrade(action, ctx):
    return await upgrades.upgrades(
        action_type=action,
        org_id=UUID(int=1),
        site_id=None,
        upgrade_id=None,
        payload=None,
        firmware_type=None,
        model=None,
        channel=None,
        mac=None,
        status=None,
        ctx=ctx,
    )


@pytest.mark.parametrize(
    "action", sorted(upgrades.MUTATING_UPGRADE_ACTIONS, key=lambda a: a.value)
)
async def test_read_only_blocks_upgrade_writes_before_confirmation(monkeypatch, action):
    monkeypatch.setattr(config, "enable_write_tools", False)
    session = AsyncMock()
    monkeypatch.setattr(upgrades, "get_apisession", session)
    ctx = AsyncMock()
    with pytest.raises(ToolError, match="enable-write-tools"):
        await call_upgrade(action, ctx)
    ctx.elicit.assert_not_awaited()
    session.assert_not_awaited()


async def test_read_only_still_lists_upgrades(monkeypatch):
    monkeypatch.setattr(config, "enable_write_tools", False)
    monkeypatch.setattr(
        upgrades, "get_apisession", AsyncMock(return_value=(object(), "json"))
    )
    monkeypatch.setattr(upgrades, "process_response", AsyncMock())
    listing = Mock(return_value=[])
    monkeypatch.setattr(
        upgrades.mistapi.api.v1.orgs.devices, "listOrgDeviceUpgrades", listing
    )
    ctx = AsyncMock()
    assert (
        await call_upgrade(upgrades.UpgradeActionType.LIST_ORG_DEVICE_UPGRADES, ctx)
        == []
    )
    listing.assert_called_once()
    ctx.elicit.assert_not_awaited()


async def test_delete_visibility_is_revoked_on_reconfiguration():
    instance = _build_fresh_mcp()
    _configure_write_visibility(
        instance,
        ServerConfig(
            enable_write_tools=True,
            enable_write_delete_tools=True,
            disable_elicitation=True,
        ),
    )
    assert await _visible_names(instance) == {"wd_tool", "read_tool", "up_tool"}
    _configure_write_visibility(instance, ServerConfig())
    assert await _visible_names(instance) == {"read_tool", "up_tool"}
    with pytest.raises(NotFoundError):
        await instance.call_tool("wd_tool", {})


@pytest.mark.parametrize("reply", [DeclinedElicitation(), CancelledElicitation()])
async def test_refusing_delete_stops_before_api_access(monkeypatch, reply):
    monkeypatch.setattr(config, "enable_write_tools", True)
    monkeypatch.setattr(config, "enable_write_delete_tools", True)
    monkeypatch.setattr(config, "disable_elicitation", False)
    monkeypatch.setattr(config, "stateless", False)
    ctx = AsyncMock()
    ctx.elicit.return_value = reply
    session = AsyncMock()
    monkeypatch.setattr(changes, "get_apisession", session)
    result = await changes.change_configuration_objects(
        action_type=changes.Action_type.DELETE,
        object_type=changes.Object_type.ORG_WLANS,
        org_id=UUID(int=1),
        object_id=UUID(int=2),
        site_id=None,
        payload=None,
        ctx=ctx,
    )
    assert result["message"] in {"Action declined by user.", "Action canceled by user."}
    ctx.elicit.assert_awaited_once()
    session.assert_not_awaited()


@pytest.mark.parametrize(
    "writes,deletes,has_context",
    [(False, True, True), (True, False, True), (True, True, False)],
)
async def test_delete_requires_server_permissions_and_context(
    monkeypatch, writes, deletes, has_context
):
    monkeypatch.setattr(config, "enable_write_tools", writes)
    monkeypatch.setattr(config, "enable_write_delete_tools", deletes)
    monkeypatch.setattr(config, "disable_elicitation", True)
    session = AsyncMock()
    monkeypatch.setattr(changes, "get_apisession", session)
    with pytest.raises(ToolError, match="require"):
        await changes.change_configuration_objects(
            action_type=changes.Action_type.DELETE,
            object_type=changes.Object_type.ORG_WLANS,
            org_id=UUID(int=1),
            object_id=UUID(int=2),
            site_id=None,
            payload=None,
            ctx=AsyncMock() if has_context else None,
        )
    session.assert_not_awaited()


def test_programmatic_read_only_config_revokes_previous_policy(monkeypatch):
    monkeypatch.setattr(server, "_load_tools", lambda cfg: [])
    monkeypatch.setattr(server, "mcp", _build_fresh_mcp())
    monkeypatch.setattr(config, "transport_mode", "http")
    monkeypatch.setattr(config, "stateless", True)
    monkeypatch.setattr(config, "enable_write_tools", True)
    monkeypatch.setattr(config, "enable_write_delete_tools", True)
    monkeypatch.setattr(config, "disable_elicitation", True)
    server.create_mcp_server(ServerConfig())
    assert config.transport_mode == "stdio"
    assert not config.stateless
    assert not config.enable_write_tools
    assert not config.enable_write_delete_tools
    assert not config.disable_elicitation
