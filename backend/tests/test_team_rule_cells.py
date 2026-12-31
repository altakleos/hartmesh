"""Exercise the deployed rule on each side of every operation."""

import json

import pytest
from test_team_operations import account_databases as account_databases
from test_team_operations import database_options as database_options
from test_team_operations import installation as installation
from test_team_operations import teams as teams

from app.gateway.teams import Denied, Deployment
from deerflow.access.team_policy import default_policy

ACTIONS = ("create", "rename", "add", "remove", "promote", "promote_self", "demote", "move", "receive")


@pytest.mark.asyncio
@pytest.mark.parametrize("action,role", [(action, role) for action in ACTIONS for role in ("member", "manager") if (action, role) != ("promote_self", "manager")])
async def test_only_the_selected_grant_changes(installation, teams, action, role):
    source = await teams.create("admin", "A")
    destination = await teams.create("admin", "B")
    for team in [source, destination]:
        await teams.add("admin", team, "bee")
        if (team == (destination if action == "receive" else source)) == (role == "manager"):
            await teams.promote("admin", team, "bee")
    await teams.add("admin", source, "cat")
    if action == "demote":
        await teams.promote("admin", source, "cat")
    calls = {
        "create": lambda: teams.create("bee", "New", source),
        "rename": lambda: teams.rename("bee", source, "New"),
        "add": lambda: teams.add("bee", source, "fox"),
        "remove": lambda: teams.remove("bee", source, "cat"),
        "promote": lambda: teams.promote("bee", source, "cat"),
        "promote_self": lambda: teams.promote("bee", source, "bee"),
        "demote": lambda: teams.demote("bee", source, "cat"),
        "move": lambda: teams.move("bee", source, destination),
        "receive": lambda: teams.move("bee", source, destination),
    }
    deploy = Deployment(installation.sf)
    data = json.loads(default_policy().text)
    if action in ("move", "receive"):
        data["actions"]["receive" if action == "move" else "move"]["member" if role == "manager" else "manager"] = True
    data["actions"][action][role] = False
    off = json.dumps(data)
    await deploy.apply(await deploy.preview(off), off)
    prior = await teams.roster(source)
    with pytest.raises(Denied):
        await calls[action]()
    data["actions"][action][role] = True
    on = json.dumps(data)
    preview = await deploy.preview(on)
    assert preview.gained == ((action, role),) and not preview.lost
    with pytest.raises(Denied):
        await calls[action]()
    assert await teams.roster(source) == prior
    await deploy.apply(preview, on)
    reverse = await deploy.preview(off)
    assert reverse.lost == ((action, role),) and not reverse.gained
    await deploy.apply(reverse, off)
    with pytest.raises(Denied):
        await calls[action]()
    await deploy.apply(await deploy.preview(on), on)
    with pytest.raises(Denied):
        await teams.rename("fox", source, "Unrelated")
    made = await calls[action]()
    after = await teams.roster(source)
    if action == "create":
        assert (await teams.roster(made)).people == {"bee": "manager"} and prior == after
    elif action in ("move", "receive"):
        assert after.parent_id == destination and after.people == prior.people
    else:
        assert after != prior
